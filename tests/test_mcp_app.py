import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
RUN_SERVER = REPO_ROOT / "mcp" / "run-server.sh"


class McpAppServerTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.data_dir = self.root / "data"
        self.env = dict(
            os.environ,
            XDG_CONFIG_HOME=str(self.root / "xdg"),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
        )
        self.proc = subprocess.Popen(
            ["bash", str(RUN_SERVER), "--plugin-root", str(REPO_ROOT), "--data-dir", str(self.data_dir)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self.env,
        )
        self.addCleanup(self._stop_proc)

    def _stop_proc(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                pipe.close()
            except OSError:
                pass

    def rpc(self, req_id, method, params=None):
        msg = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            self.fail(f"Server exited early: {self.proc.stderr.read()}")
        resp = json.loads(line)
        self.assertEqual(resp.get("id"), req_id, resp)
        self.assertNotIn("error", resp, resp)
        return resp["result"]

    def _init_session(self):
        init = self.rpc(
            1,
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "2.0.0"},
            },
        )
        self.assertIn("tools", init["capabilities"])
        self.assertIn("resources", init["capabilities"])
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.proc.stdin.flush()

    def test_mcp_app_handshake_resources_entrypoints_and_empty_launch(self):
        self._init_session()

        res_list = self.rpc(2, "resources/list")
        uris = {r["uri"]: r for r in res_list["resources"]}
        self.assertIn("ui://web-handoff/workbench.html", uris)
        self.assertEqual(uris["ui://web-handoff/workbench.html"]["mimeType"], "text/html;profile=mcp-app")

        res_read = self.rpc(3, "resources/read", {"uri": "ui://web-handoff/workbench.html"})
        content = res_read["contents"][0]
        self.assertEqual(content["mimeType"], "text/html;profile=mcp-app")
        self.assertIn("<title>Web Handoff Workbench</title>", content["text"])
        self.assertLess(len(content["text"].encode("utf-8")), 10 * 1024 * 1024)

        tools_res = self.rpc(4, "tools/list")
        tools = {t["name"]: t for t in tools_res["tools"]}
        self.assertIn("open_workbench", tools)
        meta = tools["open_workbench"]["_meta"]
        self.assertEqual(meta["ui"]["resourceUri"], "ui://web-handoff/workbench.html")
        ep_types = {ep["type"]: ep["title"] for ep in meta["com.google.antigravity/ui"]["entrypoints"]}
        self.assertEqual(ep_types, {"aux_pane": "Web Handoff", "global": "Web Handoff"})

        for app_tool in (
            "app_get_dashboard",
            "app_wait_update",
            "app_launch_chrome",
            "app_stage_attachment",
            "app_open_chrome_installer",
            "app_apply_patch",
            "app_groups_action",
            "app_dispatch",
            "app_collect",
            "app_followup",
            "app_verify",
        ):
            self.assertEqual(tools[app_tool]["_meta"]["ui"]["visibility"], ["app"])

        # Entrypoint launches call the tool with empty {}
        opened = self.rpc(5, "tools/call", {"name": "open_workbench", "arguments": {}})
        self.assertTrue(opened["content"][0]["text"])
        sc = opened["structuredContent"]
        self.assertIn("chrome", sc)
        self.assertIn("defaults", sc)
        self.assertIn("jobs", sc)
        self.assertTrue(sc["extension_dir"].endswith("chrome-extension"))

    def test_stage_attachment_and_apply_revert_patch(self):
        self._init_session()

        # 1. Stage a screenshot attachment via app_stage_attachment
        raw_png = b"\x89PNG\r\n\x1a\nfake-screenshot-bytes"
        staged = self.rpc(
            10,
            "tools/call",
            {
                "name": "app_stage_attachment",
                "arguments": {
                    "name": "../nested/bug shot.png",
                    "mime": "image/png",
                    "base64": base64.b64encode(raw_png).decode("ascii"),
                },
            },
        )["structuredContent"]
        self.assertTrue(staged["ok"], staged)
        self.assertEqual(staged["name"], "bug shot.png")
        staged_path = Path(staged["path"])
        self.assertTrue(staged_path.is_file())
        self.assertEqual(staged_path.read_bytes(), raw_png)
        self.assertTrue(str(staged_path).startswith(str(self.data_dir / "uploads")))

        # 2. Apply & revert a verified candidate patch inside .git/web-handoff
        repo = self.root / "sample-repo"
        repo.mkdir()
        subprocess.check_call(["git", "-C", str(repo), "init", "--quiet"], env=self.env)
        subprocess.check_call(["git", "-C", str(repo), "config", "user.name", "Test"], env=self.env)
        subprocess.check_call(["git", "-C", str(repo), "config", "user.email", "t@example.invalid"], env=self.env)
        target_file = repo / "app.py"
        target_file.write_text("VAL = 1\n", encoding="utf-8")
        subprocess.check_call(["git", "-C", str(repo), "add", "app.py"], env=self.env)
        subprocess.check_call(["git", "-C", str(repo), "commit", "--quiet", "-m", "init"], env=self.env)

        patch_file = repo / ".git" / "web-handoff" / "jobs" / ("web-" + "a" * 24) / "candidates" / "candidate-01.patch"
        patch_file.parent.mkdir(parents=True, exist_ok=True)
        patch_file.write_text("--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-VAL = 1\n+VAL = 42\n", encoding="utf-8")

        applied = self.rpc(
            11,
            "tools/call",
            {"name": "app_apply_patch", "arguments": {"repo_path": str(repo), "patch_path": str(patch_file), "reverse": False}},
        )["structuredContent"]
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(target_file.read_text(encoding="utf-8"), "VAL = 42\n")

        reverted = self.rpc(
            12,
            "tools/call",
            {"name": "app_apply_patch", "arguments": {"repo_path": str(repo), "patch_path": str(patch_file), "reverse": True}},
        )["structuredContent"]
        self.assertTrue(reverted["ok"], reverted)
        self.assertEqual(target_file.read_text(encoding="utf-8"), "VAL = 1\n")

        # 3. app_wait_update wakes immediately when background ingest updates browser.json
        job_id = "web-" + "a" * 24
        state_file = repo / ".git" / "web-handoff" / "jobs" / job_id / "browser.json"
        state_file.write_text(
            json.dumps({"schema_version": 1, "job_id": job_id, "base_sha": "abc", "question": "q", "targets": {}}),
            encoding="utf-8",
        )
        initial_ms = state_file.stat().st_mtime * 1000

        def touch_later():
            time.sleep(0.25)
            state_file.write_text(
                json.dumps({"schema_version": 1, "job_id": job_id, "base_sha": "abc", "question": "updated", "targets": {}}),
                encoding="utf-8",
            )

        t0 = time.monotonic()
        bg = threading.Thread(target=touch_later)
        bg.start()
        wait_res = self.rpc(
            13,
            "tools/call",
            {
                "name": "app_wait_update",
                "arguments": {"repo_path": str(repo), "job_id": job_id, "since_ms": initial_ms, "timeout_ms": 8000},
            },
        )["structuredContent"]
        bg.join(timeout=3)
        self.assertTrue(wait_res["changed"], wait_res)
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertEqual(wait_res["dashboard"]["jobs"][0]["question"], "updated")


if __name__ == "__main__":
    unittest.main()
