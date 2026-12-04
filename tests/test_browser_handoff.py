from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "web-handoff" / "scripts"
ISSUE = "https://github.com/example/ios-app/issues/17"
QUESTION = "Which SwiftUI API handles this image?\n请附 Apple 文档链接。"
ORIGINS = {
    "gemini": "https://gemini.google.com",
    "chatgpt": "https://chatgpt.com",
    "grok": "https://grok.com",
}


class BrowserHandoffCliTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repo = self.root / "ios project"
        self.repo.mkdir()
        self.env = dict(os.environ, XDG_CONFIG_HOME=str(self.root / "config"),
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        PYTHONDONTWRITEBYTECODE="1")
        self.git("init", "--quiet")
        self.git("config", "user.name", "Browser fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.hooksPath", os.devnull)
        self.git("commit", "--allow-empty", "--quiet", "-m", "test baseline")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args],
                                       env=self.env, text=True).strip()

    def cli(self, command, *args, script="browser_handoff.py", invalid=False):
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / script), command, "--repo", str(self.repo), *args],
            text=True, capture_output=True, env=self.env, timeout=15,
        )
        if invalid:
            self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
            return
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def prepare(self, question=QUESTION):
        if "origin" not in self.git("remote").splitlines():
            self.git("remote", "add", "origin", "https://github.com/example/ios-app.git")
        return self.cli("prepare", "--issue-url", ISSUE, "--question", question, script="handoff.py")

    def bind(self, target, identity):
        return self.cli("bind", "--target", target, "--identity", identity)

    def plan(self, job_id, *targets):
        flags = [arg for target in targets for arg in ("--target", target)]
        return self.cli("plan", "--job-id", job_id, *flags)

    def claim(self, job_id, target):
        return self.cli("claim", "--job-id", job_id, "--target", target)

    def record(self, job_id, target, claim_id, outcome, receipt, invalid=False):
        return self.cli("record", "--job-id", job_id, "--target", target, "--claim-id", claim_id,
                        "--outcome", outcome, "--receipt", receipt, invalid=invalid)

    def test_nine_targets_have_independent_identity_and_receipt(self):
        job_id = self.prepare()["job_id"]
        identities = {f"{browser}/{service}": f"private-{browser}-{service}"
                      for browser in ("safari", "chrome", "antigravity") for service in ORIGINS}
        for target, identity in identities.items():
            self.bind(target, identity)

        planned = self.plan(job_id, *identities)["targets"]
        self.assertEqual(planned.keys(), identities.keys())
        for target, identity in identities.items():
            with self.subTest(target=target):
                service = target.split("/")[1]
                self.assertEqual(planned[target]["identity"], identity)
                self.assertEqual(planned[target]["origin"].rstrip("/"), ORIGINS[service])
                self.assertEqual(planned[target]["status"], "pending")
                claim = self.claim(job_id, target)
                self.assertTrue(claim["claimed"])
                self.assertIn(QUESTION, claim["prompt"])
                self.assertIn(target, claim["prompt"])
                self.assertNotIn(identity, claim["prompt"])
                self.record(job_id, target, claim["claim_id"], "sent", "receipt-" + identity)

        targets = self.cli("status", "--job-id", job_id)["targets"]
        for target, identity in identities.items():
            self.assertEqual(targets[target]["status"], "sent")
            self.assertEqual(targets[target]["receipt"], "receipt-" + identity)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_rebinding_only_affects_new_jobs_and_bound_targets_still_require_selection(self):
        target = "safari/gemini"
        job_id = self.prepare()["job_id"]
        self.bind(target, "account-A")
        self.bind("chrome/gemini", "account-C")
        self.plan(job_id, target)
        self.bind(target, "account-B")
        self.assertEqual(self.plan(job_id, target)["targets"][target]["identity"], "account-A")
        self.assertEqual(self.cli("status", "--job-id", job_id)["targets"].keys(), {target})
        self.cli("claim", "--job-id", job_id, "--target", "chrome/gemini", invalid=True)
        expanded = self.plan(job_id, "chrome/gemini")
        self.assertEqual(expanded["requested_targets"], ["chrome/gemini"])
        self.assertEqual(expanded["targets"].keys(), {target, "chrome/gemini"})
        new_job = self.prepare("Research the new SDK.")["job_id"]
        self.assertEqual(self.plan(new_job, target)["targets"][target]["identity"], "account-B")

    def test_plan_with_missing_binding_does_not_partially_select_targets(self):
        job_id = self.prepare()["job_id"]
        self.bind("safari/gemini", "account-A")
        self.cli("plan", "--job-id", job_id, "--target", "safari/gemini",
                 "--target", "chrome/grok", invalid=True)
        self.assertEqual(self.cli("status", "--job-id", job_id)["targets"], {})

    def test_copy_passes_only_the_prompt_to_pbcopy_and_keeps_target_pending(self):
        job_id = self.prepare()["job_id"]
        target = "chrome/chatgpt"
        self.bind(target, "visible account")
        planned = self.plan(job_id, target)["targets"][target]
        clipboard = self.root / "captured stdin"
        fake_pbcopy = self.root / "pbcopy"
        fake_pbcopy.write_text('#!/bin/sh\ncat > "$CLIPBOARD_FIXTURE"\n', encoding="utf-8")
        fake_pbcopy.chmod(0o700)
        self.env["PATH"] = str(self.root) + os.pathsep + self.env["PATH"]
        self.env["CLIPBOARD_FIXTURE"] = str(clipboard)
        copied = self.cli("copy", "--job-id", job_id, "--target", target)
        self.assertTrue(copied["copied"])
        self.assertEqual(clipboard.read_text(encoding="utf-8"), planned["prompt"])
        self.assertEqual(self.cli("status", "--job-id", job_id)["targets"][target], planned)

    def test_concurrent_claim_once_and_idempotent_receipt(self):
        job_id = self.prepare()["job_id"]
        target = "chrome/grok"
        other = "safari/grok"
        self.bind(target, "chrome-grok")
        self.bind(other, "safari-grok")
        self.plan(job_id, target, other)
        with ThreadPoolExecutor(max_workers=4) as pool:
            claims = list(pool.map(lambda _: self.claim(job_id, target), range(4)))
        winners = [claim["claim_id"] for claim in claims if claim["claimed"]]
        self.assertEqual(len(winners), 1)
        self.assertTrue(all(claim["claim_id"] is None for claim in claims if not claim["claimed"]))

        other_claim = self.claim(job_id, other)
        self.assertTrue(other_claim["claimed"])
        self.record(job_id, other, winners[0], "sent", "wrong target", invalid=True)
        args = (job_id, target, winners[0], "sent", "confirmed thread")
        saved = self.record(*args)
        self.assertEqual(saved["targets"], self.record(*args)["targets"])
        self.assertEqual(saved["targets"][other]["status"], "claimed")
        self.assertFalse(self.claim(job_id, target)["claimed"])

    def test_uncertain_delivery_stays_blocked_and_not_sent_can_retry(self):
        job_id = self.prepare()["job_id"]
        unknown, failed = "safari/chatgpt", "antigravity/chatgpt"
        self.bind(unknown, "account-A")
        self.bind(failed, "account-B")
        self.plan(job_id, unknown, failed)
        before = self.claim(job_id, unknown)
        self.record(job_id, unknown, before["claim_id"], "uncertain", "No confirmation")
        self.assertFalse(self.claim(job_id, unknown)["claimed"])
        rejected = self.claim(job_id, failed)
        self.record(job_id, failed, rejected["claim_id"], "not-sent", "Prompt still in draft")
        retry = self.claim(job_id, failed)
        self.assertTrue(retry["claimed"])
        self.assertNotEqual(rejected["claim_id"], retry["claim_id"])
        self.record(job_id, failed, rejected["claim_id"], "sent", "obsolete", invalid=True)
        status = self.record(job_id, failed, retry["claim_id"], "sent", "new thread")["targets"]
        self.assertEqual(status[failed]["status"], "sent")
        self.assertEqual(status[unknown]["status"], "uncertain")
        reconciled = self.record(job_id, unknown, before["claim_id"], "sent", "thread later confirmed")
        self.assertEqual(reconciled["targets"][unknown]["status"], "sent")
        self.assertFalse(self.claim(job_id, unknown)["claimed"])

    def test_existing_v1_email_claim_survives_browser_delivery(self):
        job_id = self.prepare()["job_id"]
        self.cli("claim", "--job-id", job_id, "--provider", "gemini", script="handoff.py")
        previous = self.cli("status", "--job-id", job_id, script="handoff.py")
        target = "antigravity/gemini"
        self.bind(target, "research-account")
        self.plan(job_id, target)
        browser_claim = self.claim(job_id, target)
        self.record(job_id, target, browser_claim["claim_id"], "sent", "browser confirmation")
        current = self.cli("status", "--job-id", job_id, script="handoff.py")
        self.assertEqual(previous["providers"], current["providers"])
        self.assertEqual(current["providers"]["gemini"]["submission"]["status"], "claimed")
        self.assertEqual(current["providers"]["grok"]["submission"]["status"], "pending")

    def test_start_resumes_same_web_only_question_without_a_remote(self):
        self.assertEqual(self.git("remote"), "")
        target = "chrome/chatgpt"
        self.bind(target, "local-account")
        start = self.cli("start", "--question", QUESTION, "--target", target)
        job_id = start["job_id"]
        sent = self.claim(job_id, target)
        self.record(job_id, target, sent["claim_id"], "sent", "user confirmed")
        brief = self.root / "prompt.md"
        brief.write_text(QUESTION + "\n", encoding="utf-8")
        resumed = self.cli("start", "--brief", str(brief), "--target", target)
        self.assertEqual(resumed["job_id"], job_id)
        self.assertEqual(resumed["targets"][target]["status"], "sent")
        self.assertFalse(self.claim(job_id, target)["claimed"])


if __name__ == "__main__":
    unittest.main()
