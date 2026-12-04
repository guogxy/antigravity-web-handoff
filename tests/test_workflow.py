import base64
from contextlib import redirect_stdout
from email import policy
from email.parser import BytesParser
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "web-handoff" / "scripts"
SPEC = importlib.util.spec_from_file_location("ios_handoff_workflow", SCRIPTS / "workflow.py")
workflow = importlib.util.module_from_spec(SPEC)
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
    SPEC.loader.exec_module(workflow)


ISSUE_URL = "https://github.com/example/ios-app/issues/17"
QUESTION = "Check Apple's documented Actor isolation rules for SwiftUI image loading."


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.repo = root / "repository"
        self.repo.mkdir()
        self.git("init", "--quiet")
        self.git("config", "user.name", "Handoff fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", "/dev/null")
        self.git("commit", "--allow-empty", "--quiet", "-m", "fixture")
        self.git("remote", "add", "origin", "https://github.com/example/ios-app.git")
        self.job = workflow.local("prepare", self.repo, "--issue-url", ISSUE_URL, "--question", QUESTION)

        config_env = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(root / "config")})
        config_env.start()
        self.addCleanup(config_env.stop)
        self.config = {
            "client_id": "offline-client-id",
            "client_secret": "offline-client-secret",
            "refresh_token": "offline-refresh-token",
            "sender": "sender@example.invalid",
            "inbox": "results@example.invalid",
            "folder_id": "folder-fixture",
            "grok_mode": "email",
        }
        workflow.google.save_config(self.config)

        self.gmail_messages = []
        self.drive_queries = []
        self.drive_exports = []
        self.documents = {}
        self.auth_error = None
        self.send_error = None
        google_request = patch.object(workflow.google, "request", side_effect=self.fake_google)
        self.google_request = google_request.start()
        self.addCleanup(google_request.stop)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True).strip()

    def fake_google(self, url, **kwargs):
        endpoint = urlsplit(url)
        if url == workflow.google.TOKEN_URL:
            if self.auth_error:
                raise self.auth_error
            self.assertEqual(kwargs["data"]["grant_type"], "refresh_token")
            return {"access_token": "offline-access-token"}

        self.assertEqual(kwargs["token"], "offline-access-token")
        if endpoint.hostname == "gmail.googleapis.com" and endpoint.path == "/gmail/v1/users/me/messages/send":
            raw = base64.urlsafe_b64decode(kwargs["data"]["raw"])
            self.gmail_messages.append(BytesParser(policy=policy.default).parsebytes(raw))
            if self.send_error:
                raise self.send_error
            return {"id": "receipt-1"}

        self.assertEqual(endpoint.hostname, "www.googleapis.com")
        params = parse_qs(endpoint.query)
        if endpoint.path == "/drive/v3/files":
            query = params["q"][0]
            self.assertIn("'folder-fixture' in parents", query)
            self.assertIn("trashed = false", query)
            self.assertIn("mimeType = 'application/vnd.google-apps.document'", query)
            title = re.search(r" and name = '([^']+)' and ", query).group(1)
            self.drive_queries.append(title)
            return {"files": [{"id": item[0]} for item in self.documents.get(title, [])]}

        self.assertTrue(endpoint.path.endswith("/export"), url)
        self.assertEqual(params["mimeType"], ["text/plain"])
        self.assertTrue(kwargs["plain"])
        doc_id = endpoint.path.split("/")[-2]
        self.drive_exports.append(doc_id)
        for documents in self.documents.values():
            for candidate_id, report in documents:
                if candidate_id == doc_id:
                    return report
        self.fail(f"Unexpected Drive document export: {doc_id}")

    def args(self, **overrides):
        return SimpleNamespace(**{
            "repo": self.repo,
            "job_id": self.job["job_id"],
            "providers": ["gemini", "grok"],
            "dry_run": False,
            "retry_rejected": False,
            **overrides,
        })

    def failure(self, operation, error, **overrides):
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaisesRegex(ValueError, error):
            operation(self.args(**overrides))
        return json.loads(output.getvalue())

    def report(self, body, complete=True, **overrides):
        fields = {**self.job, **overrides}
        content = f"Job ID: {fields['job_id']}\nBase SHA: {fields['base_sha']}\n\n{body}\n"
        if complete:
            content += f"\nEnd of report: {fields['job_id']}\n"
        return content

    def add_report(self, provider, doc_id, content):
        title = workflow.google.report_name(self.job, provider)
        self.documents.setdefault(title, []).append((doc_id, content))

    def test_dual_email_dispatch_sends_one_minimal_message_and_is_idempotent(self):
        result = workflow.dispatch(self.args())
        for provider in ("gemini", "grok"):
            submission = result["providers"][provider]["submission"]
            self.assertEqual(submission["status"], "submitted")
            self.assertEqual(submission["receipt"], "receipt-1")

        self.assertEqual(len(self.gmail_messages), 1)
        message = self.gmail_messages[0]
        self.assertEqual(message["To"], self.config["inbox"])
        self.assertEqual(message["Subject"], f"IOS-AI-REQUEST WFGEMINI WFGROK {self.job['job_id']}")
        body = message.get_content()
        for expected in (ISSUE_URL, QUESTION, f"Job ID: {self.job['job_id']}", f"Base SHA: {self.job['base_sha']}",
                         workflow.google.report_name(self.job, "gemini"), workflow.google.report_name(self.job, "grok")):
            self.assertIn(expected, body)
        for private in (str(self.repo), "receipt-1", "offline-refresh-token", "offline-client-secret"):
            self.assertNotIn(private, body)

        self.google_request.reset_mock()
        self.assertEqual(workflow.dispatch(self.args()), result)
        self.google_request.assert_not_called()

    def test_rejected_email_requires_explicit_retry(self):
        self.send_error = workflow.google.WorkspaceError("Rate limited", 429)
        rejected = self.failure(workflow.dispatch, "email: rejected", providers=["gemini"])
        self.assertEqual(rejected["providers"]["gemini"]["submission"]["status"], "rejected")
        self.assertEqual(rejected["providers"]["grok"]["submission"]["status"], "pending")

        self.send_error = None
        self.google_request.reset_mock()
        self.assertEqual(workflow.dispatch(self.args(providers=["gemini"])), rejected)
        self.google_request.assert_not_called()
        retried = workflow.dispatch(self.args(providers=["gemini"], retry_rejected=True))
        self.assertEqual(retried["providers"]["gemini"]["submission"]["status"], "submitted")
        self.assertEqual(len(self.gmail_messages), 2)

    def test_uncertain_email_delivery_blocks_retry(self):
        self.send_error = workflow.google.WorkspaceError("Response timed out")
        result = self.failure(workflow.dispatch, "email: ambiguous")
        for provider in ("gemini", "grok"):
            self.assertEqual(result["providers"][provider]["submission"]["status"], "ambiguous")

        self.google_request.reset_mock()
        self.assertEqual(workflow.dispatch(self.args(retry_rejected=True)), result)
        self.google_request.assert_not_called()

    def test_webhook_dispatch_succeeds_even_when_gemini_auth_fails(self):
        self.config["grok_mode"] = "webhook"
        workflow.google.save_config(self.config)
        self.auth_error = workflow.google.WorkspaceError("Google authorization failed", 401)
        payloads = []

        def fake_webhook(argument):
            if argument == "--check":
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            payloads.append(json.loads(Path(argument).read_text(encoding="utf-8")))
            return SimpleNamespace(returncode=0, stdout="Accepted (HTTP 202)\n", stderr="")

        with patch.object(workflow, "webhook", side_effect=fake_webhook) as webhook:
            result = self.failure(workflow.dispatch, "Google authorization failed")
            self.assertEqual(webhook.call_count, 2)
        self.assertEqual(result["providers"]["gemini"]["submission"]["status"], "pending")
        self.assertEqual(result["providers"]["grok"]["submission"]["status"], "submitted")
        self.assertEqual(self.gmail_messages, [])
        self.assertEqual(len(payloads), 1)
        payload = payloads[0]
        self.assertEqual(set(payload), {"job_id", "issue_url", "base_sha", "question", "deliverable"})
        for field in ("job_id", "issue_url", "base_sha", "question"):
            self.assertEqual(payload[field], self.job[field])
        self.assertIn(workflow.google.report_name(self.job, "grok"), payload["deliverable"])
        self.assertNotIn(workflow.google.report_name(self.job, "gemini"), payload["deliverable"])

        self.auth_error = None
        with patch.object(workflow, "webhook") as webhook:
            recovered = workflow.dispatch(self.args())
            webhook.assert_not_called()
        self.assertEqual(recovered["providers"]["gemini"]["submission"]["status"], "submitted")
        self.assertEqual(recovered["providers"]["grok"]["submission"], result["providers"]["grok"]["submission"])

    def test_sync_uses_exact_report_titles_and_collects_both_once(self):
        for provider in ("gemini", "grok"):
            report = "\ufeff" + self.report(provider + " reviewed Apple docs.").replace("\n", "\r\n")
            self.add_report(provider, f"{provider}-doc", report)
        titled_copy = workflow.google.report_name(self.job, "gemini") + " (copy)"
        self.documents[titled_copy] = [("irrelevant-copy", self.report("Unrequested"))]

        result = workflow.sync(self.args())
        self.assertEqual(self.drive_queries, [workflow.google.report_name(self.job, p) for p in ("gemini", "grok")])
        self.assertEqual(self.drive_exports, ["gemini-doc", "grok-doc"])
        for provider in ("gemini", "grok"):
            provider_state = result["providers"][provider]
            self.assertEqual(provider_state["submission"]["status"], "pending")
            self.assertEqual(provider_state["result"]["status"], "collected")
            self.assertEqual(
                Path(provider_state["result"]["path"]).read_text(encoding="utf-8"),
                self.report(provider + " reviewed Apple docs."),
            )

        self.google_request.reset_mock()
        self.assertEqual(workflow.sync(self.args()), result)
        self.google_request.assert_not_called()

    def test_sync_isolates_duplicate_or_stale_report_from_other_provider(self):
        self.add_report("gemini", "g1", self.report("First"))
        self.add_report("gemini", "g2", self.report("Second"))
        self.add_report("grok", "r1", self.report("Wrong commit", base_sha="0" * len(self.job["base_sha"])))
        failed = self.failure(workflow.sync, "Duplicate documents.*Base SHA")
        self.assertEqual(self.drive_exports, ["r1"])
        self.assertEqual(failed["providers"]["gemini"]["result"]["status"], "missing")
        self.assertEqual(failed["providers"]["grok"]["result"]["status"], "missing")

        self.documents[workflow.google.report_name(self.job, "gemini")].pop()
        partially_collected = self.failure(workflow.sync, "Base SHA")
        self.assertEqual(partially_collected["providers"]["gemini"]["result"]["status"], "collected")
        self.assertEqual(partially_collected["providers"]["grok"]["result"]["status"], "missing")

    def test_sync_collects_report_after_provider_finishes_writing(self):
        self.add_report("gemini", "g1", self.report("Still being written", complete=False))
        self.add_report("grok", "r1", self.report("Finished"))
        in_progress = self.failure(workflow.sync, "End of report:")
        self.assertEqual(in_progress["providers"]["gemini"]["result"]["status"], "missing")
        self.assertEqual(in_progress["providers"]["grok"]["result"]["status"], "collected")

        title = workflow.google.report_name(self.job, "gemini")
        self.documents[title] = [("g1", self.report(" \n  "))]
        empty = self.failure(workflow.sync, "nonempty body")
        self.assertEqual(empty["providers"]["gemini"]["result"]["status"], "missing")

        self.documents[title] = [("g1", self.report("Now finished") + "\n  \n")]
        completed = workflow.sync(self.args())
        self.assertEqual(completed["providers"]["gemini"]["result"]["status"], "collected")
        self.assertEqual(self.drive_exports, ["g1", "r1", "g1", "g1"])

    def test_dry_run_checks_plan_without_dispatching_or_claiming(self):
        self.config["grok_mode"] = "webhook"
        workflow.google.save_config(self.config)
        with patch.object(workflow, "webhook") as webhook:
            result = workflow.dispatch(self.args(dry_run=True))
            webhook.assert_not_called()
        self.google_request.assert_not_called()
        self.assertEqual(result["routes"], {"gemini": "email", "grok": "webhook"})
        self.assertEqual(result["eligible"], ["gemini", "grok"])
        self.assertEqual(result["report_titles"], [workflow.google.report_name(self.job, p) for p in ("gemini", "grok")])
        self.assertEqual(workflow.local("status", self.repo, "--job-id", self.job["job_id"]), self.job)


if __name__ == "__main__":
    unittest.main()
