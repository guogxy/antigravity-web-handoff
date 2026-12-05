#!/usr/bin/env python3
"""One-click launcher that starts a dedicated persistent Chrome profile and loads the Web Handoff
extension automatically via Chrome's official CDP Extensions.loadUnpacked (--remote-debugging-pipe).

Leaves the user's daily Chrome profile untouched while persisting AI site logins inside
~/.config/web-handoff/chrome-profile across sessions.
"""

import argparse
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import chrome_bridge


LOGIN_URLS = (
    "https://gemini.google.com/app",
    "https://chatgpt.com/",
    "https://grok.com/",
)


def default_profile_dir():
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "web-handoff" / "chrome-profile"


def find_chrome_binary():
    override = os.environ.get("WEB_HANDOFF_CHROME_BIN", "").strip()
    if override and Path(override).is_file():
        return override
    if sys.platform == "darwin":
        candidates = (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        )
        for path in candidates:
            if Path(path).is_file():
                return path
        return None
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _atomic_write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _read_singleton_pid(profile_dir):
    lock = Path(profile_dir) / "SingletonLock"
    try:
        target = os.readlink(lock)
    except OSError:
        return None
    if "-" not in target:
        return None
    pid_str = target.rsplit("-", 1)[-1]
    if not pid_str.isdigit():
        return None
    pid = int(pid_str)
    try:
        os.kill(pid, 0)
        return pid
    except OSError:
        return None


def _run_daemon(chrome_bin, profile_dir, ext_dir, status_file, headless=False, urls=()):
    profile_dir = Path(profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    c_read, p_write = os.pipe()
    p_read, c_write = os.pipe()

    def setup_fds():
        t_r = os.dup(c_read)
        t_w = os.dup(c_write)
        os.dup2(t_r, 3)
        os.dup2(t_w, 4)
        os.set_inheritable(3, True)
        os.set_inheritable(4, True)
        for fd in (c_read, c_write, t_r, t_w):
            if fd not in (3, 4):
                try:
                    os.close(fd)
                except OSError:
                    pass

    cmd = [
        chrome_bin,
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--remote-debugging-pipe",
        "--enable-unsafe-extension-debugging",
    ]
    if headless:
        cmd.append("--headless=new")
    if urls:
        cmd.extend(urls)
    else:
        cmd.append("about:blank")

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=False,
            preexec_fn=setup_fds,
        )
    except OSError as exc:
        _atomic_write_json(status_file, {"ok": False, "error": f"Failed to launch Chrome: {exc}"})
        return 1
    finally:
        for fd in (c_read, c_write):
            try:
                os.close(fd)
            except OSError:
                pass

    stop_flag = False

    def _on_term(_sig, _frame):
        nonlocal stop_flag
        stop_flag = True
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    signal.signal(signal.SIGTERM, _on_term)

    try:
        # Wait briefly for Chrome's CDP pipe listener to initialize, then load our unpacked extension.
        time.sleep(0.8)
        payload = json.dumps(
            {"id": 1, "method": "Extensions.loadUnpacked", "params": {"path": str(ext_dir)}},
            ensure_ascii=False,
        ) + "\0"
        os.write(p_write, payload.encode("utf-8"))

        buf = b""
        resp = None
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline and proc.poll() is None:
            r, _, _ = select.select([p_read], [], [], 0.2)
            if r:
                chunk = os.read(p_read, 65536)
                if not chunk:
                    break
                buf += chunk
                while b"\0" in buf:
                    raw_msg, buf = buf.split(b"\0", 1)
                    try:
                        parsed = json.loads(raw_msg.decode("utf-8", errors="replace"))
                    except ValueError:
                        continue
                    if parsed.get("id") == 1:
                        resp = parsed
                        break
                if resp is not None:
                    break

        if not isinstance(resp, dict) or "error" in resp or not isinstance(resp.get("result"), dict):
            err_detail = (
                resp.get("error", {}).get("message")
                if isinstance(resp, dict) and isinstance(resp.get("error"), dict)
                else "Chrome did not return a valid Extensions.loadUnpacked response."
            )
            _atomic_write_json(status_file, {"ok": False, "error": err_detail, "chrome_pid": proc.pid})
            proc.terminate()
            return 1

        loaded_id = resp["result"].get("id") or chrome_bridge.EXTENSION_ID
        _atomic_write_json(
            status_file,
            {
                "ok": True,
                "extension_id": loaded_id,
                "chrome_pid": proc.pid,
                "daemon_pid": os.getpid(),
                "profile_dir": str(profile_dir),
                "chrome_binary": chrome_bin,
                "started_at": int(time.time()),
            },
        )

        # Hold the CDP pipe quietly open until Chrome exits (0% CPU; EOF ends the loop immediately).
        while not stop_flag and proc.poll() is None:
            r, _, _ = select.select([p_read], [], [], 2.0)
            if r:
                chunk = os.read(p_read, 4096)
                if not chunk:
                    break
        return 0
    except OSError as exc:
        _atomic_write_json(status_file, {"ok": False, "error": str(exc)})
        return 1
    finally:
        for fd in (p_write, p_read):
            try:
                os.close(fd)
            except OSError:
                pass


def launch_chrome(
    profile_dir=None,
    extension_dir=None,
    headless=False,
    open_login_tabs=None,
    restart=False,
    wait_timeout=18.0,
):
    ext_dir = Path(extension_dir or chrome_bridge.EXTENSION_DIR).resolve()
    if not (ext_dir / "manifest.json").is_file():
        raise OSError(f"Chrome extension manifest missing at {ext_dir}")

    prof_dir = Path(profile_dir or default_profile_dir()).expanduser().resolve()
    prof_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    # Always ensure Native Messaging manifests are installed for BOTH standard Chrome and dedicated profile!
    manifest_dirs = list(dict.fromkeys([*chrome_bridge.native_host_manifest_dirs(), prof_dir / "NativeMessagingHosts"]))
    chrome_bridge.install_native_host(manifest_dirs=manifest_dirs)

    # Already connected? Return immediately unless --restart was requested.
    existing = chrome_bridge.bridge_status()
    if existing["connected"] and not restart:
        return {
            "ok": True,
            "connected": True,
            "already_connected": True,
            "first_run": False,
            "extension_id": chrome_bridge.EXTENSION_ID,
            "profile_dir": str(prof_dir),
            "bridge_count": existing["bridge_count"],
            "groups": existing["groups"],
        }

    # Check if dedicated profile is already locked by an existing Chrome without our extension.
    existing_pid = _read_singleton_pid(prof_dir)
    if existing_pid is not None:
        if restart:
            try:
                os.kill(existing_pid, signal.SIGTERM)
                for _ in range(30):
                    if _read_singleton_pid(prof_dir) is None:
                        break
                    time.sleep(0.15)
            except OSError:
                pass
        else:
            raise OSError(
                f"Dedicated Chrome profile ({prof_dir}) is already open (PID {existing_pid}) without the extension connected. "
                "Close that window or re-run with --restart."
            )

    chrome_bin = find_chrome_binary()
    if not chrome_bin:
        raise OSError("Google Chrome / Chromium binary was not found on this machine.")

    first_run = not (prof_dir / "Default" / "Preferences").is_file()
    use_login_tabs = first_run if open_login_tabs is None else bool(open_login_tabs)
    status_file = prof_dir / ".launcher-status.json"
    status_file.unlink(missing_ok=True)

    daemon_cmd = [
        sys.executable,
        "-B",
        str(Path(__file__).resolve()),
        "--daemon",
        "--chrome-bin",
        chrome_bin,
        "--profile-dir",
        str(prof_dir),
        "--extension-dir",
        str(ext_dir),
        "--status-file",
        str(status_file),
    ]
    if headless:
        daemon_cmd.append("--headless")
    if use_login_tabs and not headless:
        for url in LOGIN_URLS:
            daemon_cmd.extend(["--url", url])

    subprocess.Popen(
        daemon_cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
    )

    deadline = time.monotonic() + max(5.0, float(wait_timeout))
    cdp_info = None
    while time.monotonic() < deadline:
        if status_file.is_file():
            try:
                cdp_info = json.loads(status_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cdp_info = None
            if isinstance(cdp_info, dict) and not cdp_info.get("ok"):
                raise OSError(cdp_info.get("error") or "Chrome failed to load the unpacked extension.")
            if isinstance(cdp_info, dict) and cdp_info.get("ok"):
                st = chrome_bridge.bridge_status()
                if st["connected"]:
                    return {
                        "ok": True,
                        "connected": True,
                        "already_connected": False,
                        "first_run": first_run,
                        "extension_id": cdp_info.get("extension_id") or chrome_bridge.EXTENSION_ID,
                        "chrome_pid": cdp_info.get("chrome_pid"),
                        "daemon_pid": cdp_info.get("daemon_pid"),
                        "profile_dir": str(prof_dir),
                        "chrome_binary": chrome_bin,
                        "bridge_count": st["bridge_count"],
                        "groups": st["groups"],
                    }
        time.sleep(0.25)

    raise OSError(
        "Chrome launched and loaded the extension, but the Native Messaging bridge did not connect within "
        f"{int(wait_timeout)}s. Check chrome://extensions in the launched Chrome window."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daemon", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--chrome-bin")
    parser.add_argument("--profile-dir", type=Path)
    parser.add_argument("--extension-dir", type=Path)
    parser.add_argument("--status-file", type=Path)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--open-login-tabs", action="store_true")
    parser.add_argument("--restart", action="store_true")
    parser.add_argument("--url", action="append", default=[])
    args = parser.parse_args()

    if args.daemon:
        return _run_daemon(
            args.chrome_bin,
            args.profile_dir,
            args.extension_dir,
            args.status_file,
            headless=args.headless,
            urls=args.url,
        )

    res = launch_chrome(
        profile_dir=args.profile_dir,
        extension_dir=args.extension_dir,
        headless=args.headless,
        open_login_tabs=True if args.open_login_tabs else None,
        restart=args.restart,
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
