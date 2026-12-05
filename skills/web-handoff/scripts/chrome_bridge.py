#!/usr/bin/env python3
"""Local Unix-socket client and Native Messaging installer for the Chrome 1-8 Tab Group extension."""

import json
import os
from pathlib import Path
import socket
import stat
import sys


HOST_NAME = "com.guogxy.web_handoff"
EXTENSION_ID = "genidmiddabpgloobhfdnkgdjegobkgc"
GROUP_NUMBERS = ("1", "2", "3", "4", "5", "6", "7", "8")
EXTENSION_DIR = Path(__file__).resolve().parent.parent / "chrome-extension"
NATIVE_HOST_SCRIPT = Path(__file__).resolve().with_name("chrome_native_host.py")


def bridges_dir():
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "web-handoff" / "bridges"


def native_host_manifest_dirs():
    home = Path.home()
    if sys.platform == "darwin":
        candidates = [
            home / "Library" / "Application Support" / "Google" / "Chrome" / "NativeMessagingHosts",
            home / "Library" / "Application Support" / "Google" / "Chrome Canary" / "NativeMessagingHosts",
            home / "Library" / "Application Support" / "Chromium" / "NativeMessagingHosts",
            home / "Library" / "Application Support" / "BraveSoftware" / "Brave-Browser" / "NativeMessagingHosts",
            home / "Library" / "Application Support" / "Arc" / "User Data" / "NativeMessagingHosts",
        ]
        # Always include standard Google Chrome; include other browsers only if their parent profile dir exists.
        selected = [candidates[0]]
        for d in candidates[1:]:
            if d.parent.is_dir():
                selected.append(d)
        return selected
    return [
        home / ".config" / "google-chrome" / "NativeMessagingHosts",
        home / ".config" / "chromium" / "NativeMessagingHosts",
    ]


def install_native_host(extension_ids=None, manifest_dirs=None, host_script=None):
    script_path = Path(host_script or NATIVE_HOST_SCRIPT).resolve()
    if not script_path.is_file():
        raise OSError(f"Chrome native host script missing: {script_path}")
    current_mode = script_path.stat().st_mode
    os.chmod(script_path, current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    ids = list(dict.fromkeys([EXTENSION_ID, *(extension_ids or [])]))
    manifest = {
        "name": HOST_NAME,
        "description": "Web Handoff background Chrome Tab Group (1-8) bridge for Antigravity",
        "path": str(script_path),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{eid}/" for eid in ids],
    }

    written = []
    for target_dir in (manifest_dirs if manifest_dirs is not None else native_host_manifest_dirs()):
        target_dir = Path(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = target_dir / f"{HOST_NAME}.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(str(manifest_path))

    return {
        "host_name": HOST_NAME,
        "extension_id": EXTENSION_ID,
        "extension_dir": str(EXTENSION_DIR),
        "host_script": str(script_path),
        "manifests": written,
    }


def _send_on_socket(sock_path, payload, timeout=90.0):
    wire_payload = dict(payload)
    wire_payload["_timeout"] = timeout
    raw = (json.dumps(wire_payload, ensure_ascii=False) + "\n").encode("utf-8")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout + 10.0)
        client.connect(str(sock_path))
        client.sendall(raw)
        chunks = []
        while True:
            chunk = client.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
            if b"\n" in chunk:
                break
    text = b"".join(chunks).split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
    if not text:
        raise OSError("Empty response from Chrome background bridge.")
    data = json.loads(text)
    if isinstance(data, dict) and "payload" in data:
        return data["payload"]
    return data


def discover_sockets(directory=None):
    d = Path(directory) if directory is not None else bridges_dir()
    if not d.is_dir():
        return []
    live = []
    for path in sorted(d.glob("host-*.sock")):
        try:
            res = _send_on_socket(path, {"action": "ping"}, timeout=4.0)
            if isinstance(res, dict) and "groups" in res:
                live.append((path, res))
                continue
        except (OSError, ValueError):
            # Prune stale socket files left by exited Chrome processes.
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
    return live


def bridge_status(directory=None):
    manifests = [str(d / f"{HOST_NAME}.json") for d in native_host_manifest_dirs() if (d / f"{HOST_NAME}.json").is_file()]
    live = discover_sockets(directory=directory)
    bridges = []
    merged_groups = {}
    for sock_path, snap in live:
        bridges.append({
            "socket": str(sock_path),
            "extension_id": snap.get("extension_id"),
            "extension_version": snap.get("extension_version"),
            "window_count": snap.get("window_count", 0),
        })
        for num, info in (snap.get("groups") or {}).items():
            if num not in merged_groups or (info.get("exists") and not merged_groups[num].get("exists")):
                merged_groups[num] = info
    return {
        "connected": bool(live),
        "bridge_count": len(live),
        "bridges": bridges,
        "groups": merged_groups,
        "host_name": HOST_NAME,
        "extension_id": EXTENSION_ID,
        "extension_dir": str(EXTENSION_DIR),
        "manifest_installed": bool(manifests),
        "manifests": manifests,
    }


def request(payload, group=None, timeout=90.0, directory=None):
    live = discover_sockets(directory=directory)
    if not live:
        raise OSError(
            "Chrome background extension is not connected. Load unpacked extension from "
            f"{EXTENSION_DIR} in chrome://extensions after running 'chrome-setup'."
        )
    chosen_sock = live[0][0]
    if group is not None and len(live) > 1:
        g = str(group)
        for sock_path, snap in live:
            if (snap.get("groups") or {}).get(g, {}).get("exists"):
                chosen_sock = sock_path
                break
    return _send_on_socket(chosen_sock, payload, timeout=timeout)


def wait_events(job_id=None, since_seq=0, timeout=25.0, directory=None):
    return request(
        {
            "action": "wait_events",
            "job_id": job_id,
            "since_seq": int(since_seq or 0),
            "timeout": float(timeout),
        },
        timeout=float(timeout) + 5.0,
        directory=directory,
    )
