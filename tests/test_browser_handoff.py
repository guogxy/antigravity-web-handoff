import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "web-handoff" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import browser_handoff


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


    def send(self, targets, transport, current=True, job_id=None):
        args = argparse.Namespace(repo=self.repo, target=targets, job_id=job_id, question=QUESTION,
                                  brief=None, current_accounts=current)
        repo = browser_handoff.handoff.Repository(self.repo)
        with patch.object(browser_handoff, "NATIVE_CACHE", self.root / "cache"), \
             patch.object(browser_handoff, "native_send", side_effect=transport):
            return browser_handoff.send(repo, args)

    def test_send_routes_only_selected_current_accounts_and_resumes_partial_delivery(self):
        delivered = []

        def transport(slot, lock_fd):
            self.assertIsNone(slot["identity"])
            self.assertGreaterEqual(lock_fd, 0)
            self.assertIn("Target: " + slot["target"], slot["prompt"])
            delivered.append(slot["target"])
            if slot["target"] == "safari/gemini":
                return "uncertain", "Lost sight of outgoing turn"
            if slot["target"] == "safari/chatgpt" and delivered.count(slot["target"]) == 1:
                return "not-sent", "Sign in to the selected account"
            return "sent", "Visible outgoing turn matched"

        targets = ["chrome/chatgpt", "safari/gemini", "safari/chatgpt", "chrome/chatgpt"]
        result = self.send(targets, transport)
        self.assertFalse(result["all_sent"])
        self.assertEqual(delivered, targets[:3])
        resumed = self.send(targets, transport, job_id=result["job_id"])
        self.assertFalse(resumed["all_sent"])
        self.assertEqual(delivered, targets[:3] + ["safari/chatgpt"])
        self.assertEqual(resumed["targets"]["safari/chatgpt"]["attempt"], 2)
        replay = self.send(["chrome/chatgpt"], transport)
        self.assertTrue(replay["all_sent"])
        self.assertEqual(len(delivered), 4)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_send_preserves_explicit_binding_and_requires_opt_in_for_current_account(self):
        target = "chrome/chatgpt"
        self.bind(target, "previously selected account")
        planned = self.cli("start", "--question", QUESTION, "--target", target)
        observed = []

        def transport(slot, _lock_fd):
            observed.append(slot["identity"])
            return "not-sent", "Selected account is unavailable"

        self.send([target], transport, job_id=planned["job_id"])
        self.assertEqual(observed, ["previously selected account"])
        implicit = self.send(["safari/chatgpt"], transport)
        with self.assertRaisesRegex(browser_handoff.handoff.HandoffError, "--current-accounts"):
            self.send(["safari/chatgpt"], transport, current=False, job_id=implicit["job_id"])
        self.assertEqual(observed, ["previously selected account", None])
        self.cli("send", "--question", QUESTION, "--target", "chrome/grok", invalid=True)

    def test_user_defaults_are_opt_in_and_explicit_targets_replace_them(self):
        calls = []
        def transport(slot, _lock):
            calls.append(slot["target"])
            return "sent", "Verified outgoing turn"
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config")}):
            with self.assertRaises(browser_handoff.handoff.HandoffError):
                self.send(None, transport)
            expected = ["safari/chatgpt", "chrome/gemini"]
            self.assertEqual(browser_handoff.default_targets(expected), expected)
            first = self.send(["safari/gemini"], transport)
            self.assertEqual(calls, ["safari/gemini"])
            self.assertTrue(self.send(None, transport)["all_sent"])
            self.assertEqual(calls[1:], expected)
            with self.assertRaises(browser_handoff.handoff.HandoffError):
                self.send(None, transport, job_id=first["job_id"])
            self.assertEqual(browser_handoff.default_targets(clear=True), [])
            self.assertEqual(browser_handoff.default_targets(), [])

    def test_native_receipt_must_match_target_and_bound_account(self):
        slot = {"target": "chrome/chatgpt", "job_id": "web-" + "a" * 24, "identity": "bound account",
                "prompt": QUESTION}
        receipt = {"target": slot["target"], "outcome": "sent", "receipt": "Found outgoing marker",
                   "identity": "bound account"}
        for response, expected in [(receipt, "sent"), (dict(receipt, identity="wrong"), "uncertain"),
                                   (dict(receipt, target="safari/chatgpt"), "uncertain"),
                                   (dict(receipt, receipt=""), "uncertain")]:
            with self.subTest(response=response), patch.object(sys, "platform", "darwin"), \
                 patch.object(Path, "is_file", return_value=True), \
                 patch.object(browser_handoff.subprocess, "run") as run:
                run.return_value = subprocess.CompletedProcess([], 0, stdout=json.dumps(response))
                outcome, explanation = browser_handoff.native_send(slot, 9)
                self.assertEqual(outcome, expected)
                self.assertTrue(explanation)
                self.assertNotIn(QUESTION, run.call_args.args[0])
                self.assertEqual(json.loads(run.call_args.kwargs["input"])["expected_identity"], "bound account")
                self.assertEqual(run.call_args.kwargs["pass_fds"], (9,))

    def test_doctor_works_outside_git_and_only_performs_read_only_probe(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "browser_handoff.py"), "doctor", "--help"],
                                cwd=self.root, text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0)
        response = {"outcome": "ready", "detail": "macOS accessibility permission is available"}
        with patch.object(browser_handoff, "invoke_native",
                          return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(response))) as bridge:
            self.assertTrue(browser_handoff.doctor()["ready"])
            bridge.assert_called_once_with({"action": "doctor"})
        with patch.object(sys, "platform", "linux"):
            probe = browser_handoff.doctor()
            self.assertFalse(probe["ready"])
            self.assertIn("macOS", probe["detail"])

    def test_subtask_splitting_from_tasks_file_and_path_traversal_guard(self):
        src = self.repo / "Sources"
        src.mkdir()
        cache_file = src / "ImageCache.swift"
        cache_file.write_text("actor ImageCache {\n    func load() async {}\n}\n", encoding="utf-8")
        self.git("add", "Sources/ImageCache.swift")
        self.git("commit", "--quiet", "-m", "add ImageCache")

        bad_spec = self.root / "bad-tasks.json"
        bad_spec.write_text(
            json.dumps({
                "question": "Audit concurrency",
                "subtasks": {
                    "safari/gemini": {
                        "question": "Read outside repo",
                        "context_files": ["../outside.txt"],
                    }
                },
            }),
            encoding="utf-8",
        )
        (self.root / "outside.txt").write_text("secret", encoding="utf-8")
        self.cli("start", "--tasks-file", str(bad_spec), "--current-accounts", invalid=True)

        good_spec = self.root / "tasks.json"
        good_spec.write_text(
            json.dumps({
                "question": "审查图片缓存并发问题",
                "subtasks": {
                    "safari/gemini": {
                        "role": "并发契约审查",
                        "question": "找出 await 前后的 actor 重入竞态",
                        "context_files": ["Sources/ImageCache.swift"],
                        "inline_files": True,
                        "acceptance": "给出重入时序与修复约束",
                    },
                    "chrome/chatgpt": {
                        "role": "复现测试设计",
                        "question": "设计能复现该竞态的测试",
                        "acceptance": "提供可编译的测试代码",
                    },
                },
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        self.bind("safari/gemini", "gemini-a@example.invalid")
        self.bind("chrome/chatgpt", "chatgpt-a")
        planned = self.cli("start", "--tasks-file", str(good_spec))
        gemini_prompt = planned["targets"]["safari/gemini"]["prompt"]
        gpt_prompt = planned["targets"]["chrome/chatgpt"]["prompt"]
        self.assertTrue(gemini_prompt.startswith(f"Job ID: {planned['job_id']}\nTarget: safari/gemini\n\n"))
        self.assertIn("Role: 并发契约审查", gemini_prompt)
        self.assertIn("actor ImageCache", gemini_prompt)
        self.assertIn("Acceptance Criteria:\n给出重入时序与修复约束", gemini_prompt)
        self.assertNotIn("设计能复现该竞态的测试", gemini_prompt)
        self.assertIn("设计能复现该竞态的测试", gpt_prompt)

        claimed = self.claim(planned["job_id"], "safari/gemini")
        self.assertEqual(claimed["prompt"], gemini_prompt)
        recorded = self.record(planned["job_id"], "safari/gemini", claimed["claim_id"], "sent", "sent ok")
        self.assertEqual(recorded["targets"]["safari/gemini"]["prompt"], gemini_prompt)

    def test_collect_never_marks_generating_as_complete_and_polls_until_ready(self):
        repo = browser_handoff.handoff.Repository(self.repo)
        send_args = argparse.Namespace(
            repo=self.repo,
            target=["safari/gemini"],
            job_id=None,
            question="Explain Swift actor reentrancy.",
            brief=None,
            current_accounts=True,
        )

        def fake_send(slot, _lock_fd):
            slot["_captured_chat_url"] = "https://gemini.google.com/app/chat12345"
            return "sent", "Verified outgoing turn"

        with patch.object(browser_handoff, "NATIVE_CACHE", self.root / "cache"), \
             patch.object(browser_handoff, "native_send", side_effect=fake_send):
            dispatched = browser_handoff.send(repo, send_args)
        job_id = dispatched["job_id"]

        attempts = []

        def fake_collect(slot, _lock_fd):
            attempts.append(slot["chat_url"])
            if len(attempts) == 1:
                return {"outcome": "generating", "detail": "Stop button is active."}
            return {
                "outcome": "collected",
                "markdown": "## 结论\n\n`await` 挂起期间状态可能变化。\n\n```swift\n// File: Sources/Fix.swift\nactor SafeCache {}\n```\n",
                "format": "markdown-clipboard",
                "receipt": "Copied full Markdown.",
                "chat_url": "https://gemini.google.com/app/chat12345",
            }

        with patch.object(browser_handoff, "NATIVE_CACHE", self.root / "cache"), \
             patch.object(browser_handoff, "native_collect", side_effect=fake_collect):
            first_try = browser_handoff.collect(
                repo, argparse.Namespace(job_id=job_id, target=None, round=None, wait=0)
            )
            self.assertFalse(first_try["all_collected"])
            self.assertEqual(first_try["targets"]["safari/gemini"]["status"], "generating")
            state_after_first = browser_handoff.status(repo, argparse.Namespace(job_id=job_id))
            self.assertNotIn("latest_reply", state_after_first["targets"]["safari/gemini"])

            with patch.object(browser_handoff.time, "sleep"):
                second_try = browser_handoff.collect(
                    repo, argparse.Namespace(job_id=job_id, target=None, round=None, wait=5)
                )
            self.assertTrue(second_try["all_collected"])
            reply_info = second_try["targets"]["safari/gemini"]
            self.assertEqual(reply_info["status"], "collected")
            self.assertEqual(reply_info["candidate_count"], 1)
            self.assertEqual(reply_info["candidates"][0]["target_path_hint"], "Sources/Fix.swift")
            self.assertTrue(Path(reply_info["path"]).is_file())
        self.assertEqual(attempts, ["https://gemini.google.com/app/chat12345"] * 2)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_candidate_extraction_checks_unified_diff_without_modifying_worktree(self):
        tracked = self.repo / "cache.py"
        tracked.write_text("VALUE = 1\n", encoding="utf-8")
        self.git("add", "cache.py")
        self.git("commit", "--quiet", "-m", "add cache.py")

        self.bind("chrome/chatgpt", "acct")
        started = self.cli("start", "--question", "Patch cache.py", "--target", "chrome/chatgpt")
        job_id = started["job_id"]
        reply_md = self.root / "reply.md"
        reply_md.write_text(
            "Here is a clean patch, a conflicting patch, and an unsafe hint:\n\n"
            "```diff\n"
            "--- a/cache.py\n"
            "+++ b/cache.py\n"
            "@@ -1 +1 @@\n"
            "-VALUE = 1\n"
            "+VALUE = 2\n"
            "```\n\n"
            "```diff\n"
            "--- a/cache.py\n"
            "+++ b/cache.py\n"
            "@@ -1 +1 @@\n"
            "-VALUE = 999\n"
            "+VALUE = 2\n"
            "```\n\n"
            "```python\n"
            "# File: ../../etc/passwd\n"
            "print('isolated')\n"
            "```\n",
            encoding="utf-8",
        )
        imported = self.cli("import-reply", "--job-id", job_id, "--target", "chrome/chatgpt", "--reply-file", str(reply_md))
        cands = imported["reply"]["candidates"]
        self.assertEqual(len(cands), 3)
        self.assertEqual(cands[0]["kind"], "unified-diff")
        self.assertEqual(cands[0]["target_path_hint"], "cache.py")
        self.assertTrue(cands[0]["git_apply_check"]["applicable"])
        self.assertFalse(cands[1]["git_apply_check"]["applicable"])
        self.assertIsNone(cands[2]["target_path_hint"])
        self.assertEqual(tracked.read_text(encoding="utf-8"), "VALUE = 1\n")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_followup_and_reconcile_guard_against_duplicate_execution(self):
        repo = browser_handoff.handoff.Repository(self.repo)
        with patch.object(browser_handoff, "NATIVE_CACHE", self.root / "cache"), \
             patch.object(browser_handoff, "native_send", return_value=("sent", "Round 1 sent")):
            sent = browser_handoff.send(
                repo,
                argparse.Namespace(
                    repo=self.repo,
                    target=["chrome/chatgpt"],
                    job_id=None,
                    question="Initial question",
                    brief=None,
                    current_accounts=True,
                ),
            )
        job_id = sent["job_id"]

        with patch.object(browser_handoff, "NATIVE_CACHE", self.root / "cache"), \
             patch.object(browser_handoff, "native_followup", return_value=("uncertain", "Timed out after click", "https://chatgpt.com/c/abc-123")):
            fu1 = browser_handoff.followup(
                repo,
                argparse.Namespace(
                    job_id=job_id,
                    target="chrome/chatgpt",
                    question="Follow-up 1",
                    brief=None,
                    collect=False,
                    wait=0,
                ),
            )
        self.assertEqual(fu1["round"], 2)
        self.assertEqual(fu1["status"], "uncertain")

        # Must block a new follow-up while Round 2 is uncertain.
        with self.assertRaisesRegex(browser_handoff.handoff.HandoffError, "reconcile"):
            browser_handoff.followup(
                repo,
                argparse.Namespace(
                    job_id=job_id,
                    target="chrome/chatgpt",
                    question="Should be blocked",
                    brief=None,
                    collect=False,
                    wait=0,
                ),
            )

        # Reconcile confirms Round 2 actually landed in the browser conversation.
        with patch.object(browser_handoff, "NATIVE_CACHE", self.root / "cache"), \
             patch.object(
                 browser_handoff,
                 "native_reconcile",
                 return_value={"target": "chrome/chatgpt", "outcome": "sent", "receipt": "Visible Round 2 turn"},
             ):
            rec = browser_handoff.reconcile(
                repo, argparse.Namespace(job_id=job_id, target="chrome/chatgpt", mark_not_sent=False)
            )
        self.assertEqual(rec["reconcile_outcome"], "sent")

        # Now Round 3 can proceed cleanly in the same chat!
        captured_prompts = []

        def ok_followup(slot, _lock_fd):
            captured_prompts.append((slot["round"], slot["chat_url"], slot["prompt"]))
            return "sent", "Round 3 verified", slot["chat_url"]

        with patch.object(browser_handoff, "NATIVE_CACHE", self.root / "cache"), \
             patch.object(browser_handoff, "native_followup", side_effect=ok_followup):
            fu3 = browser_handoff.followup(
                repo,
                argparse.Namespace(
                    job_id=job_id,
                    target="chrome/chatgpt",
                    question="Follow-up after reconcile",
                    brief=None,
                    collect=False,
                    wait=0,
                ),
            )
        self.assertEqual(fu3["round"], 3)
        self.assertTrue(fu3["all_sent"])
        self.assertEqual(captured_prompts[0][0], 3)
        self.assertEqual(captured_prompts[0][1], "https://chatgpt.com/c/abc-123")
        self.assertTrue(captured_prompts[0][2].startswith(f"Job ID: {job_id}\nTarget: chrome/chatgpt\nRound: 3\n\n"))

    def test_end_to_end_closed_loop_split_collect_verify_fail_followup_and_pass(self):
        # Set up a tiny Python module in the repo with a bug to verify locally.
        mod = self.repo / "image_cache.py"
        mod.write_text("def compute_slots():\n    return 3\n", encoding="utf-8")
        test_mod = self.repo / "test_image_cache.py"
        test_mod.write_text(
            "import unittest, image_cache\n"
            "class CacheTest(unittest.TestCase):\n"
            "    def test_slots(self):\n"
            "        self.assertEqual(image_cache.compute_slots(), 4)\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n",
            encoding="utf-8",
        )
        self.git("add", "image_cache.py", "test_image_cache.py")
        self.git("commit", "--quiet", "-m", "initial buggy cache")

        repo = browser_handoff.handoff.Repository(self.repo)

        def fake_send(slot, _lock_fd):
            host = "gemini.google.com/app/g1" if "gemini" in slot["target"] else "chatgpt.com/c/c1"
            slot["_captured_chat_url"] = "https://" + host
            return "sent", "Sent " + slot["target"]

        def fake_collect(slot, _lock_fd):
            if slot["target"] == "safari/gemini":
                md = "竞态根因：`compute_slots` 返回了 3 而不是预期的 4。\n"
            elif slot["round"] == 1:
                md = (
                    "初版补丁（故意仍带错值以验证追问闭环）：\n\n"
                    "```diff\n"
                    "--- a/image_cache.py\n"
                    "+++ b/image_cache.py\n"
                    "@@ -1,2 +1,2 @@\n"
                    " def compute_slots():\n"
                    "-    return 3\n"
                    "+    return 5\n"
                    "```\n"
                )
            else:
                md = (
                    "根据报错修正后的补丁：\n\n"
                    "```diff\n"
                    "--- a/image_cache.py\n"
                    "+++ b/image_cache.py\n"
                    "@@ -1,2 +1,2 @@\n"
                    " def compute_slots():\n"
                    "-    return 5\n"
                    "+    return 4\n"
                    "```\n"
                )
            return {
                "outcome": "collected",
                "markdown": md,
                "format": "markdown-clipboard",
                "receipt": f"Collected round {slot['round']}",
                "chat_url": slot.get("chat_url"),
            }

        def fake_followup(slot, _lock_fd):
            self.assertIn("AssertionError: 5 != 4", slot["prompt"])
            return "sent", f"Sent round {slot['round']}", slot.get("chat_url")

        with patch.object(browser_handoff, "NATIVE_CACHE", self.root / "cache"), \
             patch.object(browser_handoff, "native_send", side_effect=fake_send), \
             patch.object(browser_handoff, "native_collect", side_effect=fake_collect), \
             patch.object(browser_handoff, "native_followup", side_effect=fake_followup):
            dispatched = browser_handoff.send(
                repo,
                argparse.Namespace(
                    repo=self.repo,
                    target=None,
                    subtask=[
                        "safari/gemini=分析 compute_slots 的问题",
                        "chrome/chatgpt=给出修复 image_cache.py 的 unified diff",
                    ],
                    tasks_file=None,
                    job_id=None,
                    question="修复 image_cache 测试失败",
                    brief=None,
                    current_accounts=True,
                    collect=True,
                    wait=10,
                ),
            )
            self.assertTrue(dispatched["all_sent"])
            self.assertTrue(dispatched["all_collected"])
            job_id = dispatched["job_id"]

            # Apply candidate 1 from chrome/chatgpt Round 1 (sets return 5)
            patch_1 = dispatched["collected"]["chrome/chatgpt"]["candidates"][0]["saved_path"]
            self.git("apply", patch_1)

            # Run local verification -> fails with AssertionError: 5 != 4, auto-followups Round 2 & collects fix!
            failed_verify = browser_handoff.verify(
                repo,
                argparse.Namespace(
                    job_id=job_id,
                    target="chrome/chatgpt",
                    timeout=30,
                    auto_followup=True,
                    collect=True,
                    wait=10,
                    cmd=["--", sys.executable, "-B", "-m", "unittest", "test_image_cache"],
                ),
            )["verification"]
            self.assertFalse(failed_verify["passed"])
            self.assertTrue(Path(failed_verify["followup_brief_path"]).is_file())
            self.assertEqual(failed_verify["auto_followup"]["round"], 2)
            self.assertTrue(failed_verify["auto_followup"]["all_collected"])

            # Apply candidate from Round 2 (sets return 4) and verify passes!
            patch_2 = failed_verify["auto_followup"]["collection"]["candidates"][0]["saved_path"]
            self.git("apply", patch_2)
            passed_verify = browser_handoff.verify(
                repo,
                argparse.Namespace(
                    job_id=job_id,
                    target="chrome/chatgpt",
                    timeout=30,
                    auto_followup=False,
                    collect=False,
                    wait=0,
                    cmd=["--", sys.executable, "-B", "-m", "unittest", "test_image_cache"],
                ),
            )["verification"]
            self.assertTrue(passed_verify["passed"])
            self.assertIsNone(passed_verify["followup_brief_path"])


if __name__ == "__main__":
    unittest.main()
