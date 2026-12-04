import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
RUN_SERVER = REPO_ROOT / "mcp" / "run-server.sh"


class McpAppServerTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.data_dir = Path(td.name) / "data"
        self.env = dict(os.environ, XDG_CONFIG_HOME=str(Path(td.name) / "xdg"))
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

    def test_mcp_app_handshake_resources_entrypoints_and_empty_launch(self):
        init = self.rpc(
            1,
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0.0"},
            },
        )
        self.assertIn("tools", init["capabilities"])
        self.assertIn("resources", init["capabilities"])
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.proc.stdin.flush()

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

        for app_tool in ("app_get_dashboard", "app_groups_action", "app_dispatch", "app_collect", "app_followup", "app_verify"):
            self.assertEqual(tools[app_tool]["_meta"]["ui"]["visibility"], ["app"])

        # Entrypoint launches call the tool with empty {}
        opened = self.rpc(5, "tools/call", {"name": "open_workbench", "arguments": {}})
        self.assertTrue(opened["content"][0]["text"])
        sc = opened["structuredContent"]
        self.assertIn("chrome", sc)
        self.assertIn("defaults", sc)
        self.assertIn("jobs", sc)
        self.assertTrue(sc["extension_dir"].endswith("chrome-extension"))


if __name__ == "__main__":
    unittest.main()
