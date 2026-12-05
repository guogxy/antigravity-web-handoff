#!/usr/bin/python3
"""Chrome Native Messaging host bridging Antigravity Web Handoff to the background Chrome extension.

Features:
- Auto-chunks outbound host->extension messages > 700 KB to bypass Chrome's 1 MiB Native Messaging cap.
- Receives event-driven 'watch_event' pushes from page-side MutationObservers, automatically ingests
  completed replies & blocker alerts into the repository's .git/web-handoff/jobs/ state, and wakes up
  any local 'wait_events' subscribers instantaneously without polling Chrome.
"""

import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid


MAX_DIRECT_BYTES = 700_000
CHUNK_CHARS = 500_000
HANDOFF_SCRIPT = Path(__file__).resolve().with_name("browser_handoff.py")


def bridge_dir():
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    directory = base / "web-handoff" / "bridges"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory


class NativeMessagingHost:
    def __init__(self, stdin_buf=None, stdout_buf=None, sock_path=None, on_watch_event=None):
        self.stdin_buf = stdin_buf if stdin_buf is not None else sys.stdin.buffer
        self.stdout_buf = stdout_buf if stdout_buf is not None else sys.stdout.buffer
        self.sock_path = Path(sock_path) if sock_path else (bridge_dir() / f"host-{os.getpid()}.sock")
        self.write_lock = threading.Lock()
        self.pending_lock = threading.Lock()
        self.pending = {}
        self.events_cond = threading.Condition()
        self.event_seq = 0
        self.recent_events = []
        self.on_watch_event = on_watch_event if on_watch_event is not None else self._ingest_watch_event
        self.stop_event = threading.Event()
        self.extension_info = {"pid": os.getpid(), "sock": str(self.sock_path), "started_at": int(time.time())}
        self.server_sock = None

    def _write_frame_unlocked(self, obj):
        encoded = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        frame = struct.pack("<I", len(encoded)) + encoded
        self.stdout_buf.write(frame)
        self.stdout_buf.flush()

    def send_to_chrome(self, message):
        raw_text = json.dumps(message, ensure_ascii=False)
        raw_bytes = raw_text.encode("utf-8")
        with self.write_lock:
            if len(raw_bytes) <= MAX_DIRECT_BYTES:
                frame = struct.pack("<I", len(raw_bytes)) + raw_bytes
                self.stdout_buf.write(frame)
                self.stdout_buf.flush()
                return
            transfer_id = uuid.uuid4().hex
            pieces = [raw_text[i : i + CHUNK_CHARS] for i in range(0, len(raw_text), CHUNK_CHARS)]
            total = len(pieces)
            for idx, piece in enumerate(pieces):
                self._write_frame_unlocked({
                    "__chunked": True,
                    "transfer_id": transfer_id,
                    "index": idx,
                    "total": total,
                    "data": piece,
                })

    def read_from_chrome(self):
        raw_len = self.stdin_buf.read(4)
        if not raw_len or len(raw_len) < 4:
            return None
        msg_len = struct.unpack("<I", raw_len)[0]
        if msg_len == 0 or msg_len > 64 * 1024 * 1024:
            return None
        chunks = []
        remaining = msg_len
        while remaining > 0:
            chunk = self.stdin_buf.read(remaining)
            if not chunk:
                return None
            chunks.append(chunk)
            remaining -= len(chunk)
        return json.loads(b"".join(chunks).decode("utf-8"))

    def _ingest_watch_event(self, event_msg):
        repo_root = str(event_msg.get("repo_root") or "").strip()
        if not repo_root or not HANDOFF_SCRIPT.is_file():
            return False
        try:
            proc = subprocess.run(
                [sys.executable, "-B", str(HANDOFF_SCRIPT), "ingest-event", "--repo", repo_root],
                input=json.dumps(event_msg, ensure_ascii=False),
                text=True,
                capture_output=True,
                timeout=30,
                check=False,
            )
            return proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def _process_watch_event(self, event_msg):
        ingested = False
        try:
            ingested = bool(self.on_watch_event(event_msg))
        except Exception:
            ingested = False
        summary_evt = {
            "job_id": event_msg.get("job_id"),
            "target": event_msg.get("target"),
            "group": event_msg.get("group"),
            "round": event_msg.get("round", 1),
            "outcome": event_msg.get("outcome"),
            "block_reason": event_msg.get("block_reason"),
            "completion_reason": event_msg.get("completion_reason"),
            "end_marker_matched": bool(event_msg.get("end_marker_matched")),
            "detail": event_msg.get("detail") or "",
            "ingested": ingested,
            "timestamp": int(time.time()),
        }
        with self.events_cond:
            self.event_seq += 1
            summary_evt["seq"] = self.event_seq
            self.recent_events.append((self.event_seq, summary_evt))
            if len(self.recent_events) > 100:
                self.recent_events = self.recent_events[-100:]
            self.events_cond.notify_all()

    def handle_wait_events(self, req):
        job_id = req.get("job_id")
        since_seq = int(req.get("since_seq") or 0)
        wait_sec = max(0.0, min(300.0, float(req.get("timeout", 25.0))))
        deadline = time.monotonic() + wait_sec

        def collect_matching():
            out = []
            for seq, evt in self.recent_events:
                if seq <= since_seq:
                    continue
                if job_id and evt.get("job_id") != job_id:
                    continue
                out.append(evt)
            return out

        with self.events_cond:
            matched = collect_matching()
            while not matched and not self.stop_event.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.events_cond.wait(timeout=remaining)
                matched = collect_matching()
            return {
                "ok": True,
                "payload": {
                    "seq": self.event_seq,
                    "events": matched,
                    "timed_out": not bool(matched),
                },
            }

    def forward_request(self, payload, timeout=140.0):
        req_id = uuid.uuid4().hex
        event = threading.Event()
        holder = {}
        with self.pending_lock:
            self.pending[req_id] = (event, holder)
        try:
            outbound = dict(payload)
            outbound["request_id"] = req_id
            self.send_to_chrome(outbound)
            if not event.wait(timeout):
                return {"ok": False, "payload": {"outcome": "error", "detail": "Timed out waiting for Chrome extension."}}
            return holder.get("response") or {"ok": False, "payload": {"outcome": "error", "detail": "Chrome host closed."}}
        except OSError as exc:
            return {"ok": False, "payload": {"outcome": "error", "detail": f"Native pipe error: {exc}"}}
        finally:
            with self.pending_lock:
                self.pending.pop(req_id, None)

    def handle_client(self, conn):
        try:
            conn.settimeout(360.0)
            data = bytearray()
            # Support up to 48 MiB over local Unix socket for base64-encoded screenshot/PDF/large-file payloads.
            while len(data) < 48 * 1024 * 1024:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data.extend(chunk)
                if b"\n" in chunk:
                    break
            raw = bytes(data).split(b"\n", 1)[0].strip()
            if not raw:
                return
            req = json.loads(raw.decode("utf-8"))
            timeout = float(req.pop("_timeout", 140.0)) if isinstance(req, dict) else 140.0
            if isinstance(req, dict) and req.get("action") == "wait_events":
                resp = self.handle_wait_events(req)
            else:
                resp = self.forward_request(req, timeout=timeout)
            wire = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
            conn.sendall(wire)
        except Exception as exc:
            try:
                err = {"ok": False, "payload": {"outcome": "error", "detail": str(exc)}}
                conn.sendall((json.dumps(err, ensure_ascii=False) + "\n").encode("utf-8"))
            except OSError:
                pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def serve_unix_socket(self):
        self.sock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.sock_path.unlink(missing_ok=True)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self.sock_path))
        os.chmod(self.sock_path, 0o600)
        srv.listen(32)
        srv.settimeout(0.5)
        self.server_sock = srv
        while not self.stop_event.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            worker = threading.Thread(target=self.handle_client, args=(conn,), daemon=True)
            worker.start()

    def run(self):
        sock_thread = threading.Thread(target=self.serve_unix_socket, daemon=True)
        sock_thread.start()
        try:
            while not self.stop_event.is_set():
                msg = self.read_from_chrome()
                if msg is None:
                    break
                if not isinstance(msg, dict):
                    continue
                if msg.get("event") == "hello":
                    self.extension_info["extension_id"] = msg.get("extension_id")
                    self.extension_info["version"] = msg.get("version")
                    continue
                if msg.get("event") == "watch_event":
                    threading.Thread(target=self._process_watch_event, args=(msg,), daemon=True).start()
                    continue
                req_id = msg.get("request_id")
                if not req_id:
                    continue
                with self.pending_lock:
                    entry = self.pending.get(req_id)
                if entry is not None:
                    event, holder = entry
                    holder["response"] = msg
                    event.set()
        finally:
            self.shutdown()

    def shutdown(self):
        self.stop_event.set()
        if self.server_sock is not None:
            try:
                self.server_sock.close()
            except OSError:
                pass
        with self.pending_lock:
            for event, holder in self.pending.values():
                holder.setdefault("response", {"ok": False, "payload": {"outcome": "error", "detail": "Chrome extension disconnected."}})
                event.set()
        with self.events_cond:
            self.events_cond.notify_all()
        try:
            self.sock_path.unlink(missing_ok=True)
        except OSError:
            pass


def main():
    host = NativeMessagingHost()
    host.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
