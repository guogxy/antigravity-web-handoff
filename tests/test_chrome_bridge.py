import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "skills" / "web-handoff" / "scripts"
EXT_DIR = REPO_ROOT / "skills" / "web-handoff" / "chrome-extension"
sys.path.insert(0, str(SCRIPTS))
import browser_handoff
import chrome_bridge
import chrome_native_host


def find_node():
    found = shutil.which("node")
    if found:
        return found
    for candidate in (Path.home() / ".local" / "bin" / "node", Path("/opt/homebrew/bin/node"), Path("/usr/local/bin/node")):
        if candidate.is_file():
            return str(candidate)
    return "node"


def write_native_frame(fd, obj):
    encoded = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    os.write(fd, struct.pack("<I", len(encoded)) + encoded)


def read_native_frame(fd):
    header = b""
    while len(header) < 4:
        chunk = os.read(fd, 4 - len(header))
        if not chunk:
            return None
        header += chunk
    length = struct.unpack("<I", header)[0]
    body = b""
    while len(body) < length:
        chunk = os.read(fd, length - len(body))
        if not chunk:
            return None
        body += chunk
    return json.loads(body.decode("utf-8"))


class ChromeBackgroundBridgeTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.env = dict(
            os.environ,
            XDG_CONFIG_HOME=str(self.root / "xdg"),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            PYTHONDONTWRITEBYTECODE="1",
        )
        subprocess.check_call(["git", "-C", str(self.repo), "init", "--quiet"], env=self.env)
        subprocess.check_call(["git", "-C", str(self.repo), "config", "user.name", "Test"], env=self.env)
        subprocess.check_call(["git", "-C", str(self.repo), "config", "user.email", "t@example.invalid"], env=self.env)
        (self.repo / "cache.swift").write_text("let count = 2\n", encoding="utf-8")
        subprocess.check_call(["git", "-C", str(self.repo), "add", "cache.swift"], env=self.env)
        subprocess.check_call(["git", "-C", str(self.repo), "commit", "--quiet", "-m", "init"], env=self.env)

    def cli(self, *args, check_code=0):
        res = subprocess.run(
            [sys.executable, str(SCRIPTS / "browser_handoff.py"), *args],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=25,
        )
        self.assertEqual(res.returncode, check_code, (res.stdout, res.stderr))
        return json.loads(res.stdout) if res.stdout.strip() else None

    def test_manifest_key_matches_deterministic_extension_id(self):
        manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))
        der = base64.b64decode(manifest["key"])
        digest = hashlib.sha256(der).hexdigest()[:32]
        computed_id = "".join(chr(ord("a") + int(c, 16)) for c in digest)
        self.assertEqual(computed_id, chrome_bridge.EXTENSION_ID)
        for perm in ("tabs", "tabGroups", "scripting", "nativeMessaging"):
            self.assertIn(perm, manifest["permissions"])

    def test_install_native_host_writes_authorized_manifest(self):
        manifest_dir = self.root / "NativeMessagingHosts"
        info = chrome_bridge.install_native_host(manifest_dirs=[manifest_dir])
        manifest_path = manifest_dir / f"{chrome_bridge.HOST_NAME}.json"
        self.assertTrue(manifest_path.is_file())
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(data["name"], chrome_bridge.HOST_NAME)
        self.assertEqual(data["type"], "stdio")
        expected_origins = [f"chrome-extension://{chrome_bridge.EXTENSION_ID}/"]
        if chrome_bridge.STORE_EXTENSION_ID:
            expected_origins.append(f"chrome-extension://{chrome_bridge.STORE_EXTENSION_ID}/")
        self.assertEqual(data["allowed_origins"], expected_origins)
        self.assertTrue(os.access(data["path"], os.X_OK))
        self.assertEqual(info["extension_id"], chrome_bridge.EXTENSION_ID)

    def test_shorthand_group_targets_and_defaults_normalization(self):
        self.assertEqual(browser_handoff.normalize_target("1/gemini"), "chrome/1/gemini")
        self.assertEqual(browser_handoff.normalize_target("group8/chatgpt"), "chrome/8/chatgpt")
        self.assertEqual(browser_handoff.normalize_target("g3/grok"), "chrome/3/grok")
        saved = self.cli("defaults", "--target", "1/gemini", "--target", "2/chatgpt", "--target", "7/grok")
        self.assertEqual(saved["targets"], ["chrome/1/gemini", "chrome/2/chatgpt", "chrome/7/grok"])

    def test_end_to_end_native_messaging_host_and_1_to_8_tab_groups(self):
        # Set up OS pipes simulating Chrome <-> NativeMessagingHost stdio framing.
        ext_to_host_r, ext_to_host_w = os.pipe()
        host_to_ext_r, host_to_ext_w = os.pipe()
        sock_path = self.root / "xdg" / "web-handoff" / "bridges" / "host-99999.sock"

        host = chrome_native_host.NativeMessagingHost(
            stdin_buf=os.fdopen(ext_to_host_r, "rb", buffering=0),
            stdout_buf=os.fdopen(host_to_ext_w, "wb", buffering=0),
            sock_path=sock_path,
        )
        host_thread = threading.Thread(target=host.run, daemon=True)
        host_thread.start()

        groups_state = {
            str(i): {"group": str(i), "color": "blue", "exists": False, "collapsed": False, "tab_count": 0, "tabs": []}
            for i in range(1, 9)
        }
        collect_calls = {}

        def fake_chrome_extension():
            write_native_frame(ext_to_host_w, {"event": "hello", "extension_id": chrome_bridge.EXTENSION_ID, "version": "1.3.0"})
            while True:
                msg = read_native_frame(host_to_ext_r)
                if msg is None:
                    break
                req_id = msg.get("request_id")
                action = msg.get("action")
                if action in ("ping", "status"):
                    payload = {"connected": True, "extension_id": chrome_bridge.EXTENSION_ID, "extension_version": "1.3.0", "window_count": 1, "groups": groups_state}
                elif action == "groups":
                    op = msg.get("op")
                    if op == "init":
                        for g in msg.get("groups", []):
                            groups_state[g].update(exists=True, collapsed=bool(msg.get("collapse", True)), tab_count=1)
                    elif op == "focus":
                        groups_state[msg["group"]]["collapsed"] = False
                    elif op == "collapse":
                        for g in (list(groups_state) if msg.get("all") else msg.get("groups", [])):
                            if groups_state[g]["exists"]:
                                groups_state[g]["collapsed"] = True
                    elif op == "close":
                        groups_state[msg["group"]].update(exists=False, tab_count=0, tabs=[])
                    payload = {"connected": True, "groups": groups_state}
                elif action == "send":
                    g = msg["group"]
                    tab_id = 100 + int(g)
                    groups_state[g].update(exists=True, collapsed=bool(msg.get("collapse_group", True)), tab_count=1)
                    payload = {
                        "target": msg["target"],
                        "group": g,
                        "tab_id": tab_id,
                        "chat_url": f"https://chatgpt.com/c/group-{g}" if msg["service"] == "chatgpt" else f"https://gemini.google.com/app/group-{g}",
                        "round": 1,
                        "outcome": "sent",
                        "identity": "user@example.invalid",
                        "receipt": f"Background Group {g} verified outgoing turn.",
                    }
                elif action == "collect":
                    key = (msg["target"], msg.get("round", 1))
                    collect_calls[key] = collect_calls.get(key, 0) + 1
                    if collect_calls[key] == 1 and msg["group"] == "1":
                        payload = {"target": msg["target"], "group": msg["group"], "outcome": "generating", "detail": "Still streaming"}
                    else:
                        md = (
                            "修复补丁：\n\n```diff\n--- a/cache.swift\n+++ b/cache.swift\n@@ -1 +1 @@\n-let count = 2\n+let count = 1\n```\n"
                            if msg["service"] == "chatgpt"
                            else "竞态说明：await 前后需去重 in-flight Task。\n"
                        )
                        payload = {
                            "target": msg["target"],
                            "group": msg["group"],
                            "tab_id": msg.get("tab_id"),
                            "chat_url": msg.get("chat_url"),
                            "round": msg.get("round", 1),
                            "outcome": "collected",
                            "identity": "user@example.invalid",
                            "reply_markdown": md,
                            "reply_format": "dom-markdown",
                            "receipt": f"Collected Group {msg['group']} Round {msg.get('round', 1)}.",
                        }
                elif action == "followup":
                    payload = {
                        "target": msg["target"],
                        "group": msg["group"],
                        "tab_id": msg.get("tab_id"),
                        "chat_url": msg.get("chat_url"),
                        "round": msg["round"],
                        "outcome": "sent",
                        "identity": "user@example.invalid",
                        "receipt": f"Follow-up Round {msg['round']} verified in background Group {msg['group']}.",
                    }
                else:
                    payload = {"outcome": "error", "detail": "unknown"}
                write_native_frame(ext_to_host_w, {"request_id": req_id, "ok": True, "payload": payload})

        ext_thread = threading.Thread(target=fake_chrome_extension, daemon=True)
        ext_thread.start()

        try:
            # Wait for Unix socket to come up
            for _ in range(40):
                if sock_path.exists():
                    break
                time.sleep(0.05)
            self.assertTrue(sock_path.exists())

            st = self.cli("chrome-status")
            self.assertTrue(st["connected"])
            self.assertEqual(set(st["groups"].keys()), set(str(i) for i in range(1, 9)))

            init_res = self.cli("chrome-groups", "--init", "1-4")
            self.assertTrue(init_res["groups"]["1"]["exists"])
            self.assertTrue(init_res["groups"]["4"]["collapsed"])
            self.assertFalse(init_res["groups"]["5"]["exists"])

            focused = self.cli("chrome-groups", "--focus", "2")
            self.assertFalse(focused["groups"]["2"]["collapsed"])
            collapsed = self.cli("chrome-groups", "--collapse-all")
            self.assertTrue(collapsed["groups"]["2"]["collapsed"])

            dispatched = self.cli(
                "send",
                "--repo", str(self.repo),
                "--subtask", "1/gemini=检查并发竞态",
                "--subtask", "2/chatgpt=输出 cache.swift 修复 diff",
                "--current-accounts",
                "--collect",
                "--wait", "6",
            )
            self.assertTrue(dispatched["all_sent"])
            self.assertTrue(dispatched["all_collected"])
            job_id = dispatched["job_id"]
            cands = dispatched["collected"]["chrome/2/chatgpt"]["candidates"]
            self.assertEqual(len(cands), 1)
            self.assertTrue(cands[0]["git_apply_check"]["applicable"])

            job_state = self.cli("status", "--repo", str(self.repo), "--job-id", job_id)
            self.assertEqual(job_state["targets"]["chrome/1/gemini"]["transport"], "chrome-bg")
            self.assertEqual(job_state["targets"]["chrome/2/chatgpt"]["tab_id"], 102)
            self.assertEqual(job_state["targets"]["chrome/2/chatgpt"]["group"], "2")

            fu = self.cli(
                "followup",
                "--repo", str(self.repo),
                "--job-id", job_id,
                "--target", "2/chatgpt",
                "--question", "请补充失败清理说明",
                "--collect",
                "--wait", "5",
            )
            self.assertTrue(fu["all_sent"])
            self.assertTrue(fu["all_collected"])
            self.assertEqual(fu["round"], 2)

            # Verify --compact mode & summary.md digest save context tokens!
            compact_send = self.cli(
                "send",
                "--repo", str(self.repo),
                "--subtask", "3/gemini=并发检查三",
                "--subtask", "4/chatgpt=并发检查四",
                "--current-accounts",
                "--collect",
                "--wait", "6",
                "--compact",
            )
            self.assertTrue(compact_send["all_sent"])
            self.assertTrue(compact_send["all_collected"])
            self.assertTrue(Path(compact_send["summary_path"]).is_file())
            self.assertNotIn("prompt", json.dumps(compact_send))
            digest_res = self.cli("digest", "--repo", str(self.repo), "--job-id", compact_send["job_id"], "--print-markdown")
            self.assertIn("Web Handoff Digest", digest_res["markdown"])
            self.assertIn("chrome/4/chatgpt", digest_res["markdown"])
        finally:
            try:
                os.close(ext_to_host_w)
            except OSError:
                pass
            host.shutdown()
            try:
                os.close(host_to_ext_r)
            except OSError:
                pass
            host_thread.join(timeout=3)
            ext_thread.join(timeout=3)
            for stream in (host.stdin_buf, host.stdout_buf):
                try:
                    stream.close()
                except OSError:
                    pass

    def test_dom_driver_markdown_and_turn_matching_in_node(self):
        script = r"""
const assert = require('assert');
const d = require(process.argv[1]);

assert.strictEqual(d.turnMatches('Job ID: web-1 Target: chrome/1/gemini hello', 'web-1', 'chrome/1/gemini', 1), true);
assert.strictEqual(d.turnMatches('Job ID: web-1 Target: chrome/1/gemini Round: 2 fix', 'web-1', 'chrome/1/gemini', 1), false);
assert.strictEqual(d.turnMatches('Job ID: web-1 Target: chrome/1/gemini Round: 2 fix', 'web-1', 'chrome/1/gemini', 2), true);
assert.strictEqual(d.turnMatches('Job ID: web-1 Target: chrome/1/gemini Round: 20 fix', 'web-1', 'chrome/1/gemini', 2), false);
assert.strictEqual(d.isConversationUrl('gemini', 'https://gemini.google.com/app/abc123'), true);
assert.strictEqual(d.isConversationUrl('gemini', 'https://gemini.google.com/app'), false);
assert.strictEqual(d.isConversationUrl('chatgpt', 'https://chatgpt.com/c/6b12b10a-a200'), true);

function textNode(v) { return { nodeType: 3, nodeValue: v, textContent: v }; }
function el(tag, attrs, children) {
  const node = {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    className: (attrs && attrs.class) || '',
    _attrs: attrs || {},
    childNodes: children || [],
    children: (children || []).filter(c => c.nodeType === 1),
    getAttribute(k) { return this._attrs[k] || null; },
    get textContent() { return this.childNodes.map(c => c.textContent).join(''); },
    querySelector(sel) {
      const parts = sel.split(',').map(s => s.trim());
      for (const p of parts) {
        const found = find(this, p);
        if (found) return found;
      }
      return null;
    },
    querySelectorAll(sel) {
      const out = [];
      const tags = sel.split(',').map(s => s.trim().toLowerCase());
      (function rec(n) {
        for (const c of n.children || []) {
          if (tags.includes(c.tagName.toLowerCase())) out.push(c);
          rec(c);
        }
      })(this);
      return out;
    }
  };
  function find(root, sel) {
    for (const c of root.children || []) {
      if (sel === 'code' && c.tagName === 'CODE') return c;
      if (sel === 'pre code' && c.tagName === 'CODE') return c;
      if (sel === '.code-block-decoration' && c.className.includes('code-block-decoration')) return c;
      const r = find(c, sel);
      if (r) return r;
    }
    return null;
  }
  return node;
}

const root = el('div', {}, [
  el('model-thoughts', {}, [el('p', {}, [textNode('internal hidden thought')])]),
  el('h2', {}, [textNode('根因分析')]),
  el('p', {}, [textNode('在 '), el('code', {}, [textNode('await')]), textNode(' 期间发生重入。')]),
  el('pre', {}, [el('code', { class: 'language-diff' }, [textNode('--- a/a.swift\n+++ b/a.swift\n@@ -1 +1 @@\n-old\n+new\n')])]),
]);
const md = d.domToMarkdown(root);
assert.ok(!md.includes('internal hidden thought'), md);
assert.ok(md.includes('## 根因分析'), md);
assert.ok(md.includes('在 `await` 期间发生重入。'), md);
assert.ok(md.includes('```diff\n--- a/a.swift'), md);
console.log('NODE_DOM_DRIVER_OK');
"""
        res = subprocess.run([find_node(), "-e", script, str(EXT_DIR / "dom_driver.js")], text=True, capture_output=True, timeout=15)
        self.assertEqual(res.returncode, 0, (res.stdout, res.stderr))
        self.assertIn("NODE_DOM_DRIVER_OK", res.stdout)

    def test_line_range_slicing_auto_subtasks_and_concise_contract(self):
        big = self.repo / "service.swift"
        big.write_text("\n".join(f"line_{i} = {i}" for i in range(1, 51)) + "\n", encoding="utf-8")
        subprocess.check_call(["git", "-C", str(self.repo), "add", "service.swift"], env=self.env)
        subprocess.check_call(["git", "-C", str(self.repo), "commit", "--quiet", "-m", "add service"], env=self.env)
        # Uncommitted edit to test include_git_diff
        (self.repo / "cache.swift").write_text("let count = 99\n", encoding="utf-8")

        tasks = self.root / "auto-tasks.json"
        tasks.write_text(
            json.dumps({
                "question": "并行审查 service.swift 与未提交改动",
                "shared_context_files": ["service.swift:10-15"],
                "auto_subtasks": [
                    {"service": "gemini", "role": "切片审查", "question": "检查第 10-15 行"},
                    {"service": "chatgpt", "role": "Diff 审查", "question": "检查未提交改动", "include_git_diff": True},
                ],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        planned = self.cli("start", "--repo", str(self.repo), "--tasks-file", str(tasks), "--current-accounts")
        self.assertIn("chrome/1/gemini", planned["targets"])
        self.assertIn("chrome/2/chatgpt", planned["targets"])
        p1 = planned["targets"]["chrome/1/gemini"]["prompt"]
        self.assertIn("line_10 = 10", p1)
        self.assertIn("line_15 = 15", p1)
        self.assertNotIn("line_1 = 1", p1)
        self.assertNotIn("line_20 = 20", p1)
        self.assertIn("Output format: skip greetings", p1)
        p2 = planned["targets"]["chrome/2/chatgpt"]["prompt"]
        self.assertIn("+let count = 99", p2)

    def test_chunked_native_messaging_transfers_over_1mib_attachment_without_hitting_chrome_limit(self):
        # Create a ~1.57 MiB binary screenshot (~2.1 MiB base64) exceeding Chrome's 1 MiB host->extension limit.
        big_png = self.root / "big-screenshot.png"
        raw_bytes = b"\x89PNG\r\n\x1a\n" + (b"ABCDEFGH01234567" * 98304)
        big_png.write_bytes(raw_bytes)
        expected_sha = hashlib.sha256(raw_bytes).hexdigest()

        ext_to_host_r, ext_to_host_w = os.pipe()
        host_to_ext_r, host_to_ext_w = os.pipe()
        sock_path = self.root / "xdg" / "web-handoff" / "bridges" / "host-88888.sock"

        host = chrome_native_host.NativeMessagingHost(
            stdin_buf=os.fdopen(ext_to_host_r, "rb", buffering=0),
            stdout_buf=os.fdopen(host_to_ext_w, "wb", buffering=0),
            sock_path=sock_path,
        )
        host_thread = threading.Thread(target=host.run, daemon=True)
        host_thread.start()

        observed = {"chunk_frames": 0, "max_frame_bytes": 0, "received_sha": None, "received_name": None}
        chunk_buffers = {}

        def read_raw_frame(fd):
            header = b""
            while len(header) < 4:
                c = os.read(fd, 4 - len(header))
                if not c:
                    return None, 0
                header += c
            length = struct.unpack("<I", header)[0]
            body = b""
            while len(body) < length:
                c = os.read(fd, length - len(body))
                if not c:
                    return None, 0
                body += c
            return json.loads(body.decode("utf-8")), length

        def fake_ext():
            write_native_frame(ext_to_host_w, {"event": "hello", "extension_id": chrome_bridge.EXTENSION_ID, "version": "2.0.0"})
            while True:
                msg, frame_len = read_raw_frame(host_to_ext_r)
                if msg is None:
                    break
                observed["max_frame_bytes"] = max(observed["max_frame_bytes"], frame_len)
                if msg.get("__chunked"):
                    observed["chunk_frames"] += 1
                    tid = msg["transfer_id"]
                    buf = chunk_buffers.setdefault(tid, [None] * msg["total"])
                    buf[msg["index"]] = msg["data"]
                    if not all(part is not None for part in buf):
                        continue
                    del chunk_buffers[tid]
                    msg = json.loads("".join(buf))
                req_id = msg.get("request_id")
                action = msg.get("action")
                if action in ("ping", "status"):
                    payload = {"connected": True, "extension_id": chrome_bridge.EXTENSION_ID, "extension_version": "2.0.0", "window_count": 1, "groups": {}}
                elif action == "send":
                    atts = msg.get("attachments") or []
                    if atts:
                        observed["received_name"] = atts[0]["name"]
                        decoded = base64.b64decode(atts[0]["base64"])
                        observed["received_sha"] = hashlib.sha256(decoded).hexdigest()
                    payload = {
                        "target": msg["target"],
                        "group": msg["group"],
                        "tab_id": 501,
                        "chat_url": "https://gemini.google.com/app/chunked-ok",
                        "outcome": "sent",
                        "identity": "u@example.invalid",
                        "receipt": "Uploaded 1.5MB screenshot via chunked bridge.",
                    }
                else:
                    payload = {"outcome": "error"}
                write_native_frame(ext_to_host_w, {"request_id": req_id, "ok": True, "payload": payload})

        ext_thread = threading.Thread(target=fake_ext, daemon=True)
        ext_thread.start()
        try:
            for _ in range(40):
                if sock_path.exists():
                    break
                time.sleep(0.05)
            self.assertTrue(sock_path.exists())
            sent = self.cli(
                "send",
                "--repo", str(self.repo),
                "--target", "1/gemini",
                "--question", "Inspect this big screenshot",
                "--attach", str(big_png),
                "--current-accounts",
            )
            self.assertTrue(sent["all_sent"])
            self.assertGreaterEqual(observed["chunk_frames"], 4)
            self.assertLess(observed["max_frame_bytes"], 1024 * 1024)
            self.assertEqual(observed["received_name"], "big-screenshot.png")
            self.assertEqual(observed["received_sha"], expected_sha)
        finally:
            try:
                os.close(ext_to_host_w)
            except OSError:
                pass
            host.shutdown()
            try:
                os.close(host_to_ext_r)
            except OSError:
                pass
            host_thread.join(timeout=3)
            ext_thread.join(timeout=3)
            for stream in (host.stdin_buf, host.stdout_buf):
                try:
                    stream.close()
                except OSError:
                    pass

    def test_dom_driver_attach_files_and_ready_check_in_node(self):
        script = r"""
const assert = require('assert');
global.File = class File {
  constructor(parts, name, opts) { this.parts = parts; this.name = name; this.type = (opts && opts.type) || ''; }
};
global.DataTransfer = class DataTransfer {
  constructor() { this._files = []; this.items = { add: (f) => this._files.push(f) }; }
  get files() { return this._files; }
};
global.Event = class Event { constructor(type, opts) { this.type = type; this.opts = opts; } };
global.DragEvent = class DragEvent extends global.Event {
  constructor(type, opts) { super(type, opts); this.dataTransfer = opts && opts.dataTransfer; }
};
global.ClipboardEvent = class ClipboardEvent extends global.Event {
  constructor(type, opts) { super(type, opts); this.clipboardData = opts && opts.clipboardData; }
};

const d = require(process.argv[1]);
const events = [];
const fileInput = {
  disabled: false, multiple: true, accept: '', files: null,
  dispatchEvent(e) { events.push(['input', e.type]); }
};
const composer = {
  nodeType: 1,
  tagName: 'TEXTAREA',
  offsetWidth: 400, offsetHeight: 60,
  getBoundingClientRect() { return { width: 400, height: 60 }; },
  getAttribute() { return null; },
  focus() {},
  closest() { return form; },
  dispatchEvent(e) { events.push(['composer', e.type, e.clipboardData ? e.clipboardData.files.length : 0]); }
};
const form = {
  innerText: 'bug.png uploaded',
  querySelectorAll(sel) {
    if (sel.includes('input[type="file"]')) return [fileInput];
    if (sel.includes('progressbar')) return [];
    if (sel === 'button') return [];
    if (sel.includes('img')) return [];
    return [];
  },
  dispatchEvent(e) { events.push(['form', e.type, e.dataTransfer ? e.dataTransfer.files.length : 0]); }
};
const doc = {
  body: form,
  querySelector(sel) { return sel === '#prompt-textarea' ? composer : null; },
  querySelectorAll(sel) {
    if (sel.includes('input[type="file"]')) return [fileInput];
    return [composer];
  }
};

const sample = [{ name: 'bug.png', mime: 'image/png', base64: Buffer.from('PNGDATA').toString('base64') }];

// 1. Native <input type="file">
const r1 = d.attachFiles('chatgpt', sample, doc);
assert.strictEqual(r1.ok, true);
assert.strictEqual(r1.method, 'file-input');
assert.strictEqual(fileInput.files.length, 1);
assert.strictEqual(fileInput.files[0].name, 'bug.png');

// 2. Synthetic DragEvent drop fallback
const r2 = d.attachFiles('chatgpt', sample, doc, { skipFileInput: true });
assert.strictEqual(r2.ok, true);
assert.strictEqual(r2.method, 'synthetic-drop');
assert.ok(events.some((e) => e[0] === 'form' && e[1] === 'drop' && e[2] === 1));

// 3. Synthetic ClipboardEvent paste fallback
const r3 = d.attachFiles('chatgpt', sample, doc, { skipFileInput: true, skipDrop: true });
assert.strictEqual(r3.ok, true);
assert.strictEqual(r3.method, 'synthetic-paste');
assert.ok(events.some((e) => e[0] === 'composer' && e[1] === 'paste' && e[2] === 1));

// 4. checkAttachmentsReady detects matched filename and zero active progressbar
const ready = d.checkAttachmentsReady('chatgpt', ['bug.png'], doc);
assert.strictEqual(ready.ready, true);
assert.strictEqual(ready.matched, 1);
console.log('NODE_ATTACH_OK');
"""
        res = subprocess.run([find_node(), "-e", script, str(EXT_DIR / "dom_driver.js")], text=True, capture_output=True, timeout=15)
        self.assertEqual(res.returncode, 0, (res.stdout, res.stderr))
        self.assertIn("NODE_ATTACH_OK", res.stdout)

    def test_event_driven_push_auto_ingests_and_wakes_wait_immediately_without_dom_polling(self):
        ext_to_host_r, ext_to_host_w = os.pipe()
        host_to_ext_r, host_to_ext_w = os.pipe()
        sock_path = self.root / "xdg" / "web-handoff" / "bridges" / "host-77777.sock"

        host = chrome_native_host.NativeMessagingHost(
            stdin_buf=os.fdopen(ext_to_host_r, "rb", buffering=0),
            stdout_buf=os.fdopen(host_to_ext_w, "wb", buffering=0),
            sock_path=sock_path,
        )
        host_thread = threading.Thread(target=host.run, daemon=True)
        host_thread.start()

        observed = {"collect_calls": 0, "sent_end_marker": None, "sent_repo_root": None}

        def fake_ext():
            write_native_frame(ext_to_host_w, {"event": "hello", "extension_id": chrome_bridge.EXTENSION_ID, "version": "2.1.0"})
            while True:
                msg = read_native_frame(host_to_ext_r)
                if msg is None:
                    break
                req_id = msg.get("request_id")
                action = msg.get("action")
                if action in ("ping", "status"):
                    payload = {"connected": True, "extension_id": chrome_bridge.EXTENSION_ID, "extension_version": "2.1.0", "window_count": 1, "groups": {}}
                elif action == "send":
                    observed["sent_end_marker"] = msg.get("end_marker")
                    observed["sent_repo_root"] = msg.get("repo_root")
                    payload = {
                        "target": msg["target"],
                        "group": msg["group"],
                        "tab_id": 601,
                        "chat_url": "https://gemini.google.com/app/push-test",
                        "round": 1,
                        "watching": True,
                        "outcome": "sent",
                        "identity": "u@example.invalid",
                        "receipt": "Sent and watching for end marker.",
                    }
                elif action == "collect":
                    observed["collect_calls"] += 1
                    payload = {"target": msg["target"], "group": msg["group"], "outcome": "generating", "detail": "Still generating"}
                else:
                    payload = {"outcome": "error"}
                write_native_frame(ext_to_host_w, {"request_id": req_id, "ok": True, "payload": payload})

        ext_thread = threading.Thread(target=fake_ext, daemon=True)
        ext_thread.start()
        try:
            for _ in range(40):
                if sock_path.exists():
                    break
                time.sleep(0.05)
            self.assertTrue(sock_path.exists())

            # 1. Non-blocking async send (no --collect!) returns immediately with watching=True
            sent = self.cli(
                "send",
                "--repo", str(self.repo),
                "--target", "1/gemini",
                "--question", "Check cache concurrency",
                "--end-marker", "【全部完成】",
                "--strict-end-marker",
                "--current-accounts",
                "--compact",
            )
            self.assertTrue(sent["all_sent"])
            self.assertTrue(sent["watching"])
            self.assertEqual(observed["sent_end_marker"], "【全部完成】")
            job_id = sent["job_id"]

            # 2. Launch event-driven `wait` in parallel, then push watch_event 350ms later!
            wait_holder = {}
            def run_wait():
                t0 = time.monotonic()
                wait_holder["res"] = self.cli("wait", "--repo", str(self.repo), "--job-id", job_id, "--timeout", "15", "--compact")
                wait_holder["elapsed"] = time.monotonic() - t0

            wt = threading.Thread(target=run_wait)
            wt.start()
            time.sleep(0.35)
            write_native_frame(
                ext_to_host_w,
                {
                    "event": "watch_event",
                    "repo_root": observed["sent_repo_root"],
                    "job_id": job_id,
                    "target": "chrome/1/gemini",
                    "group": "1",
                    "round": 1,
                    "tab_id": 601,
                    "chat_url": "https://gemini.google.com/app/push-test",
                    "outcome": "collected",
                    "completion_reason": "end-marker",
                    "end_marker_matched": True,
                    "identity": "u@example.invalid",
                    "reply_markdown": "已完成修复：\n\n```diff\n--- a/cache.swift\n+++ b/cache.swift\n@@ -1 +1 @@\n-let count = 2\n+let count = 1\n```\n",
                    "reply_format": "dom-markdown",
                    "receipt": "End marker 【全部完成】 matched!",
                },
            )
            wt.join(timeout=8)
            self.assertFalse(wt.is_alive())
            self.assertTrue(wait_holder["res"]["all_collected"])
            self.assertTrue(wait_holder["res"]["targets"]["chrome/1/gemini"]["end_marker_matched"])
            self.assertLess(wait_holder["elapsed"], 5.0)
            self.assertEqual(len(wait_holder["res"]["applicable_patches"]), 1)
        finally:
            try:
                os.close(ext_to_host_w)
            except OSError:
                pass
            host.shutdown()
            try:
                os.close(host_to_ext_r)
            except OSError:
                pass
            host_thread.join(timeout=3)
            ext_thread.join(timeout=3)
            for stream in (host.stdin_buf, host.stdout_buf):
                try:
                    stream.close()
                except OSError:
                    pass

    def test_dom_driver_end_marker_stripping_blocker_and_watcher_in_node(self):
        script = r"""
const assert = require('assert');
const d = require(process.argv[1]);

const marker = '[[WH_END:1234abcd-r1]]';

// 1. End marker matching handles plain, bold, backtick, inline tail, and Chinese custom markers
assert.strictEqual(d.hasTrailingEndMarker('正文结束\n\n[[WH_END:1234abcd-r1]]', marker), true);
assert.strictEqual(d.hasTrailingEndMarker('正文结束\n**[[WH_END:1234abcd-r1]]**', marker), true);
assert.strictEqual(d.hasTrailingEndMarker('正文结束\n`[[WH_END:1234abcd-r1]]`', marker), true);
assert.strictEqual(d.hasTrailingEndMarker('正文结束 [[WH_END:1234abcd-r1]]', marker), true);
assert.strictEqual(d.hasTrailingEndMarker('正文结束\n【回答完毕】。', '【回答完毕】'), true);
// Must NOT trigger when marker was only quoted early in the message while still writing later paragraphs!
assert.strictEqual(
  d.hasTrailingEndMarker('我会在最后输出 [[WH_END:1234abcd-r1]]\n第一段\n第二段\n第三段还在继续写', marker),
  false
);

// 2. Clean stripping removes only the trailing marker without damaging body
assert.strictEqual(d.stripEndMarker('修复完成。\n\n**[[WH_END:1234abcd-r1]]**', marker), '修复完成。');
assert.strictEqual(d.stripEndMarker('修复完成。\n【回答完毕】', '【回答完毕】'), '修复完成。');

// 3. detectPageBlocker detects CAPTCHA iframe and rate-limit alert banners
const captchaDoc = {
  querySelector(sel) {
    if (sel.includes('turnstile')) return { nodeType: 1, hidden: false };
    return null;
  },
  querySelectorAll() { return []; }
};
const blk1 = d.detectPageBlocker('chatgpt', captchaDoc);
assert.ok(blk1 && blk1.blocked && blk1.reason === 'captcha');

const rateDoc = {
  querySelector() { return null; },
  querySelectorAll(sel) {
    if (sel.includes('alert')) return [{ nodeType: 1, hidden: false, innerText: 'Too many requests, please try later' }];
    return [];
  }
};
const blk2 = d.detectPageBlocker('chatgpt', rateDoc);
assert.ok(blk2 && blk2.blocked && blk2.reason === 'rate-limit');

// 4. startTurnWatcher fires asynchronously once end marker appears & stops cleanly
let assistantText = '正在输出第一段...';
let streaming = true;
const userEl = {
  nodeType: 1,
  getAttribute(k) { return k === 'data-message-author-role' ? 'user' : null; },
  get innerText() { return 'Job ID: web-1 Target: chrome/1/chatgpt\n\nHi'; },
  closest() { return { querySelectorAll() { return []; } }; },
  querySelector() { return null; }
};
const asstEl = {
  nodeType: 1,
  getAttribute(k) { return k === 'data-message-author-role' ? 'assistant' : null; },
  get innerText() { return assistantText; },
  get textContent() { return assistantText; },
  childNodes: [],
  closest() { return { querySelectorAll() { return []; } }; },
  querySelector() { return null; }
};
const mockDoc = {
  body: { nodeType: 1 },
  querySelector(sel) {
    if (sel === '[data-testid="profile-button"]') return { nodeType: 1, innerText: 'Me', getAttribute() { return null; } };
    if (sel.includes('stop-button')) return streaming ? { nodeType: 1, hidden: false } : null;
    return null;
  },
  querySelectorAll(sel) {
    if (sel === '[data-message-author-role]') return [userEl, asstEl];
    return [];
  }
};

const emitted = [];
d.startTurnWatcher(
  {
    watchKey: 'w1',
    service: 'chatgpt',
    jobId: 'web-1',
    target: 'chrome/1/chatgpt',
    group: '1',
    round: 1,
    endMarker: marker,
    strictEndMarker: true,
    markerSettleMs: 80,
    doc: mockDoc
  },
  (evt) => emitted.push(evt)
);

assert.strictEqual(emitted.length, 0);
// Simulate finishing with end marker
setTimeout(() => {
  assistantText = '最终结论如下。\n\n' + marker;
  streaming = false;
}, 100);

setTimeout(() => {
  // Wait for heartbeat/settle to fire in mock without real DOM MutationObserver
  assert.strictEqual(emitted.length, 1, 'Expected 1 emitted event, got ' + emitted.length);
  assert.strictEqual(emitted[0].outcome, 'collected');
  assert.strictEqual(emitted[0].end_marker_matched, true);
  assert.strictEqual(emitted[0].completion_reason, 'end-marker');
  assert.strictEqual(emitted[0].reply_markdown, '最终结论如下。');
  console.log('NODE_END_MARKER_WATCHER_OK');
  process.exit(0);
}, 3200);
"""
        res = subprocess.run([find_node(), "-e", script, str(EXT_DIR / "dom_driver.js")], text=True, capture_output=True, timeout=15)
        self.assertEqual(res.returncode, 0, (res.stdout, res.stderr))
        self.assertIn("NODE_END_MARKER_WATCHER_OK", res.stdout)

    def test_chrome_launch_one_click_cdp_pipe_and_native_manifest(self):
        import signal
        # Fake Chrome executable that speaks official CDP NUL-delimited JSON on FD 3/4
        # and brings up a mock Unix bridge socket once Extensions.loadUnpacked succeeds.
        fake_chrome = self.root / "fake-chrome"
        fake_chrome.write_text(
            f"#!{sys.executable}\n"
            "import json, os, socket, sys, time\n"
            "from pathlib import Path\n"
            "buf = b''\n"
            "while b'\\0' not in buf:\n"
            "    chunk = os.read(3, 65536)\n"
            "    if not chunk: sys.exit(2)\n"
            "    buf += chunk\n"
            "req = json.loads(buf.split(b'\\0', 1)[0].decode())\n"
            "assert req['method'] == 'Extensions.loadUnpacked', req\n"
            "assert (Path(req['params']['path']) / 'manifest.json').is_file()\n"
            "os.write(4, (json.dumps({'id': req['id'], 'result': {'id': 'genidmiddabpgloobhfdnkgdjegobkgc'}}) + '\\0').encode())\n"
            "bdir = Path(os.environ['XDG_CONFIG_HOME']) / 'web-handoff' / 'bridges'\n"
            "bdir.mkdir(parents=True, exist_ok=True)\n"
            "sock_path = bdir / f'host-{os.getpid()}.sock'\n"
            "srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
            "srv.bind(str(sock_path))\n"
            "srv.listen(8)\n"
            "srv.settimeout(0.2)\n"
            "deadline = time.monotonic() + 10.0\n"
            "while time.monotonic() < deadline:\n"
            "    try:\n"
            "        c, _ = srv.accept()\n"
            "    except socket.timeout:\n"
            "        continue\n"
            "    c.recv(4096)\n"
            "    resp = {'ok': True, 'payload': {'connected': True, 'extension_id': 'genidmiddabpgloobhfdnkgdjegobkgc', 'extension_version': '2.2.0', 'window_count': 1, 'groups': {}}}\n"
            "    c.sendall((json.dumps(resp) + '\\n').encode())\n"
            "    c.close()\n"
            "srv.close()\n"
            "sock_path.unlink(missing_ok=True)\n",
            encoding="utf-8",
        )
        fake_chrome.chmod(0o700)

        profile_dir = self.root / "dedicated-profile"
        env = dict(self.env, WEB_HANDOFF_CHROME_BIN=str(fake_chrome))
        res = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "browser_handoff.py"), "chrome-launch", "--profile-dir", str(profile_dir)],
            env=env,
            text=True,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, (res.stdout, res.stderr))
        data = json.loads(res.stdout)
        try:
            self.assertTrue(data["ok"])
            self.assertTrue(data["connected"])
            self.assertEqual(data["extension_id"], chrome_bridge.EXTENSION_ID)
            self.assertTrue((profile_dir / "NativeMessagingHosts" / f"{chrome_bridge.HOST_NAME}.json").is_file())
        finally:
            for pid_key in ("daemon_pid", "chrome_pid"):
                pid = data.get(pid_key)
                if pid:
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except OSError:
                        pass

    def test_cws_package_strips_key_and_external_extension_preinstall_authorizes_store_id(self):
        import zipfile
        out_zip = self.root / "Web-Handoff-Chrome-Web-Store.zip"
        res = chrome_bridge.build_cws_package(out_zip)
        self.assertTrue(res["ok"])
        self.assertTrue(res["stripped_key"])
        self.assertTrue(out_zip.is_file())
        with zipfile.ZipFile(out_zip, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("manifest.json", names)
            self.assertIn("icons/icon-128.png", names)
            self.assertIn("background.js", names)
            self.assertIn("dom_driver.js", names)
            cws_manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            self.assertNotIn("key", cws_manifest)
            self.assertEqual(cws_manifest["manifest_version"], 3)
            self.assertEqual(cws_manifest["icons"]["128"], "icons/icon-128.png")

        fake_store_id = "abcdefghijklmnopabcdefghijklmnop"
        ext_dir = self.root / "External Extensions"
        nmh_dir = self.root / "NativeMessagingHosts"
        installed = chrome_bridge.install_external_extension(
            store_extension_id=fake_store_id,
            external_dirs=[ext_dir],
            manifest_dirs=[nmh_dir],
        )
        self.assertEqual(installed["store_extension_id"], fake_store_id)
        ext_json = json.loads((ext_dir / f"{fake_store_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(ext_json["external_update_url"], chrome_bridge.CWS_UPDATE_URL)
        nmh_json = json.loads((nmh_dir / f"{chrome_bridge.HOST_NAME}.json").read_text(encoding="utf-8"))
        self.assertIn(f"chrome-extension://{chrome_bridge.EXTENSION_ID}/", nmh_json["allowed_origins"])
        self.assertIn(f"chrome-extension://{fake_store_id}/", nmh_json["allowed_origins"])

    def test_multi_account_gemini_target_normalization_and_wire_payload(self):
        self.assertEqual(browser_handoff.normalize_target("1/gemini"), "chrome/1/gemini")
        self.assertEqual(browser_handoff.normalize_target("2/gemini@u1"), "chrome/2/gemini@u1")
        self.assertEqual(browser_handoff.normalize_target("3/gemini:2"), "chrome/3/gemini@u2")
        self.assertEqual(browser_handoff.parse_target_account_index("chrome/2/gemini@u1"), 1)
        self.assertEqual(browser_handoff.parse_target_account_index("chrome/3/gemini@u2"), 2)
        self.assertEqual(browser_handoff.target_slug("chrome/2/gemini@u1"), "chrome-2-gemini-u1")

        planned = self.cli(
            "start",
            "--repo", str(self.repo),
            "--target", "1/gemini",
            "--target", "2/gemini@u1",
            "--target", "3/gemini@u2",
            "--question", "Check 3 Gemini accounts in parallel",
            "--current-accounts",
        )
        self.assertIsNone(planned["targets"]["chrome/1/gemini"].get("account_index"))
        self.assertEqual(planned["targets"]["chrome/2/gemini@u1"]["account_index"], 1)
        self.assertEqual(planned["targets"]["chrome/3/gemini@u2"]["account_index"], 2)


if __name__ == "__main__":
    unittest.main()
