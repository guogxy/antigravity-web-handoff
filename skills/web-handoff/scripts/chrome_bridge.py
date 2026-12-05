#!/usr/bin/env python3
"""Local Unix-socket client, Native Messaging installer, Chrome Web Store External Extensions
pre-installer, and CWS zip packager for the Chrome 1-8 Tab Group extension.
"""

import json
import os
from pathlib import Path
import re
import socket
import stat
import sys
import zipfile


HOST_NAME = "com.guogxy.web_handoff"
EXTENSION_ID = "genidmiddabpgloobhfdnkgdjegobkgc"
# Official 32-char Chrome Web Store ID (can still be overridden via WEB_HANDOFF_STORE_EXTENSION_ID).
STORE_EXTENSION_ID = "bappkkfpnipliadlfgegnfkpbllpedgg"
CWS_UPDATE_URL = "https://clients2.google.com/service/update2/crx"
EXTENSION_ID_RE = re.compile(r"^[a-p]{32}$")
GROUP_NUMBERS = ("1", "2", "3", "4", "5", "6", "7", "8")
EXTENSION_DIR = Path(__file__).resolve().parent.parent / "chrome-extension"
NATIVE_HOST_SCRIPT = Path(__file__).resolve().with_name("chrome_native_host.py")


def bridges_dir():
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "web-handoff" / "bridges"


def configured_store_extension_id(explicit=None):
    raw = str(explicit if explicit is not None else (os.environ.get("WEB_HANDOFF_STORE_EXTENSION_ID") or STORE_EXTENSION_ID)).strip().lower()
    if not raw:
        return ""
    if not EXTENSION_ID_RE.fullmatch(raw):
        raise ValueError(f"Invalid Chrome Web Store extension ID (expected 32 lowercase a-p chars): {raw}")
    return raw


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
        selected = [candidates[0]]
        for d in candidates[1:]:
            if d.parent.is_dir():
                selected.append(d)
        return selected
    return [
        home / ".config" / "google-chrome" / "NativeMessagingHosts",
        home / ".config" / "chromium" / "NativeMessagingHosts",
    ]


def external_extension_dirs():
    """Documented per-user External Extensions directories for Chrome Web Store pre-install."""
    home = Path.home()
    if sys.platform == "darwin":
        candidates = [
            home / "Library" / "Application Support" / "Google" / "Chrome" / "External Extensions",
            home / "Library" / "Application Support" / "Google" / "Chrome Canary" / "External Extensions",
            home / "Library" / "Application Support" / "Chromium" / "External Extensions",
            home / "Library" / "Application Support" / "BraveSoftware" / "Brave-Browser" / "External Extensions",
        ]
        selected = [candidates[0]]
        for d in candidates[1:]:
            if d.parent.is_dir():
                selected.append(d)
        return selected
    return [
        home / ".config" / "google-chrome" / "External Extensions",
        home / ".config" / "chromium" / "External Extensions",
    ]


def install_native_host(extension_ids=None, manifest_dirs=None, host_script=None, store_extension_id=None):
    script_path = Path(host_script or NATIVE_HOST_SCRIPT).resolve()
    if not script_path.is_file():
        raise OSError(f"Chrome native host script missing: {script_path}")
    current_mode = script_path.stat().st_mode
    os.chmod(script_path, current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    store_id = configured_store_extension_id(store_extension_id)
    raw_ids = [EXTENSION_ID]
    if store_id:
        raw_ids.append(store_id)
    if extension_ids:
        raw_ids.extend(extension_ids)
    ids = list(dict.fromkeys(str(eid).strip().lower() for eid in raw_ids if str(eid).strip()))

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
        "store_extension_id": store_id,
        "store_url": f"https://chromewebstore.google.com/detail/{store_id}" if store_id else "",
        "allowed_extension_ids": ids,
        "extension_dir": str(EXTENSION_DIR),
        "host_script": str(script_path),
        "manifests": written,
    }


def install_external_extension(store_extension_id=None, external_dirs=None, manifest_dirs=None, host_script=None):
    """Write Chrome's official External Extensions JSON (external_update_url -> Chrome Web Store)
    and authorize the Store ID in NativeMessagingHosts simultaneously.
    """
    store_id = configured_store_extension_id(store_extension_id)
    if not store_id:
        raise ValueError(
            "No Chrome Web Store extension ID configured yet. Publish the zip from 'chrome-cws-pack' to "
            "Chrome Web Store and pass --store-extension-id <32-char-id> (or set STORE_EXTENSION_ID)."
        )

    native_info = install_native_host(
        manifest_dirs=manifest_dirs,
        host_script=host_script,
        store_extension_id=store_id,
    )
    ext_payload = {"external_update_url": CWS_UPDATE_URL}
    written_ext = []
    for target_dir in (external_dirs if external_dirs is not None else external_extension_dirs()):
        target_dir = Path(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        ext_json = target_dir / f"{store_id}.json"
        ext_json.write_text(json.dumps(ext_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written_ext.append(str(ext_json))

    return {
        **native_info,
        "external_update_url": CWS_UPDATE_URL,
        "external_manifests": written_ext,
    }


def build_cws_package(out_path, extension_dir=None):
    """Build a Chrome Web Store compliant .zip package (strips 'key', verifies MV3 & 128px PNG icon)."""
    src = Path(extension_dir or EXTENSION_DIR).resolve()
    manifest_file = src / "manifest.json"
    if not manifest_file.is_file():
        raise OSError(f"manifest.json not found in {src}")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    if manifest.get("manifest_version") != 3:
        raise ValueError("Chrome Web Store requires Manifest V3.")
    if len(str(manifest.get("name") or "")) > 75:
        raise ValueError("Chrome Web Store requires manifest.json['name'] to be <= 75 characters.")
    if len(str(manifest.get("description") or "")) > 132:
        raise ValueError("Chrome Web Store requires manifest.json['description'] to be <= 132 characters.")

    icons = manifest.get("icons") or {}
    icon128 = icons.get("128")
    if not icon128 or not (src / icon128).is_file():
        raise ValueError("Chrome Web Store requires a 128x128 PNG icon referenced in manifest.json['icons']['128'].")
    if not (src / icon128).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"Icon {icon128} is not a valid PNG file.")

    # Chrome Web Store rejects uploads that include a developer public 'key' field.
    cws_manifest = {k: v for k, v in manifest.items() if k != "key"}
    cws_manifest_bytes = (json.dumps(cws_manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    out = Path(out_path).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    included = []
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file_path in sorted(src.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(src)
            if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
                continue
            arcname = rel.as_posix()
            if arcname == "manifest.json":
                zf.writestr(arcname, cws_manifest_bytes)
            else:
                zf.write(file_path, arcname)
            included.append(arcname)

    return {
        "ok": True,
        "zip_path": str(out),
        "version": cws_manifest.get("version"),
        "stripped_key": "key" in manifest,
        "file_count": len(included),
        "files": included,
        "size": out.stat().st_size,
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
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
    return live


def bridge_status(directory=None):
    manifests = [str(d / f"{HOST_NAME}.json") for d in native_host_manifest_dirs() if (d / f"{HOST_NAME}.json").is_file()]
    store_id = configured_store_extension_id()
    ext_manifests = (
        [str(d / f"{store_id}.json") for d in external_extension_dirs() if (d / f"{store_id}.json").is_file()]
        if store_id
        else []
    )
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
        "store_extension_id": store_id,
        "store_url": f"https://chromewebstore.google.com/detail/{store_id}" if store_id else "",
        "external_extension_installed": bool(ext_manifests),
        "external_manifests": ext_manifests,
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
