import base64
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "web-handoff" / "scripts" / "grok_webhook.py"
SPEC = importlib.util.spec_from_file_location("grok_webhook", SCRIPT)
grok_webhook = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(grok_webhook)


class GrokWebhookTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "job.json"
        self.job = {
            "job_id": "ios-regression-47",
            "issue_url": "https://github.com/example/app/issues/47",
            "base_sha": "a" * 40,
            "question": "Check SwiftUI preview regressions.",
            "brief": "Use Apple release notes and cite 中文 sources if relevant.",
        }
        self.env = {
            "IOS_HANDOFF_GROK_URL": "https://example.invalid/secret-endpoint?trigger=1234",
            "IOS_HANDOFF_GROK_SECRET": "whsec_" + base64.b64encode(b"test-secret").decode("ascii"),
        }
        self.write_job()

    def write_job(self):
        self.path.write_text(json.dumps(self.job), encoding="utf-8")

    def run_main(self, *args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.dict(os.environ, self.env, clear=True), redirect_stdout(stdout), redirect_stderr(stderr):
            status = grok_webhook.main(args)
        output = stdout.getvalue() + stderr.getvalue()
        self.assertNotIn("secret-endpoint", output)
        self.assertNotIn("test-secret", output)
        self.assertNotIn(self.env.get("IOS_HANDOFF_GROK_SECRET") or "unused-secret", output)
        return status, output

    def test_standard_webhooks_signature_matches_known_vector(self):
        headers = grok_webhook.signed_headers(b'{"key":"value"}', b"key", "msg_test", "1700000000")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(headers["webhook-id"], "msg_test")
        self.assertEqual(headers["webhook-timestamp"], "1700000000")
        self.assertEqual(headers["webhook-signature"], "v1,mRfV4uO917IG7SSI2pZGg6+G30nxnjmrKRx36WTtrHc=")

    def test_check_validates_env_and_optional_job_without_network(self):
        with patch.object(grok_webhook.http.client, "HTTPSConnection") as connect:
            self.assertEqual(self.run_main("--check")[0], 0)
            self.assertEqual(self.run_main("--check", str(self.path))[0], 0)
        connect.assert_not_called()

    def test_check_rejects_missing_or_malformed_config_without_network(self):
        invalid = (
            ("IOS_HANDOFF_GROK_URL", ""),
            ("IOS_HANDOFF_GROK_URL", "http://example.invalid/secret-endpoint"),
            ("IOS_HANDOFF_GROK_URL", "https://test-secret@example.invalid/secret-endpoint"),
            ("IOS_HANDOFF_GROK_URL", "https://example.invalid:bad/secret-endpoint"),
            ("IOS_HANDOFF_GROK_SECRET", "whsec_bad!"),
            ("IOS_HANDOFF_GROK_SECRET", "dGVzdC1zZWNyZXQ="),
        )
        with patch.object(grok_webhook.http.client, "HTTPSConnection") as connect:
            for name, value in invalid:
                with self.subTest(name=name, value=value), patch.dict(self.env, {name: value}):
                    status, output = self.run_main("--check")
                    self.assertEqual(status, 2)
                    self.assertIn(name, output)
        connect.assert_not_called()

    def test_rejects_bad_job_without_network(self):
        malformed = (
            ("job_id", None),
            ("issue_url", "file:///private/brief"),
            ("base_sha", "very-short-sha"),
            ("question", " "),
            ("brief", "x" * 1024 * 1024),
        )
        with patch.object(grok_webhook.http.client, "HTTPSConnection") as connect:
            for name, value in malformed:
                with self.subTest(field=name), patch.dict(self.job, {name: value}):
                    self.write_job()
                    self.assertEqual(self.run_main(str(self.path))[0], 2)
        connect.assert_not_called()

    def test_202_accepts_job_and_preserves_brief(self):
        with patch.object(grok_webhook.http.client, "HTTPSConnection") as connect:
            connection = connect.return_value
            connection.getresponse.return_value.__enter__.return_value.status = 202
            status, output = self.run_main(str(self.path))

        self.assertEqual(status, 0)
        self.assertIn("accepted the request (HTTP 202)", output)
        self.assertIn("See Grok Automations for the result", output)
        connect.assert_called_once_with("example.invalid", None, timeout=20)
        connection.request.assert_called_once()
        args, kwargs = connection.request.call_args
        self.assertEqual(args, ("POST", "/secret-endpoint?trigger=1234"))
        self.assertEqual(json.loads(kwargs["body"]), self.job)
        headers = kwargs["headers"]
        self.assertEqual(
            headers,
            grok_webhook.signed_headers(
                kwargs["body"], b"test-secret", headers["webhook-id"], headers["webhook-timestamp"]
            ),
        )
        connection.close.assert_called_once()

    def test_response_other_than_202_is_not_accepted_or_retried(self):
        for code in (200, 204, 307, 401, 503):
            with self.subTest(code=code), patch.object(grok_webhook.http.client, "HTTPSConnection") as connect:
                connection = connect.return_value
                connection.getresponse.return_value.__enter__.return_value.status = code
                status, output = self.run_main(str(self.path))
                self.assertEqual(status, 1)
                self.assertIn(f"returned HTTP {code}", output)
                connect.assert_called_once()
                connection.request.assert_called_once()
                connection.close.assert_called_once()

    def test_ambiguous_delivery_does_not_retry_or_leak_error(self):
        with patch.object(grok_webhook.http.client, "HTTPSConnection") as connect:
            connection = connect.return_value
            connection.getresponse.side_effect = TimeoutError(self.env["IOS_HANDOFF_GROK_URL"])
            status, output = self.run_main(str(self.path))

        self.assertEqual(status, 1)
        self.assertIn("Delivery could not be confirmed", output)
        self.assertIn("Check Grok run history before retrying", output)
        connect.assert_called_once()
        connection.request.assert_called_once()
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
