import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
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


QUESTION = "Which SwiftUI API handles this image?\n请附 Apple 文档链接。"
ORIGINS = {
    "gemini": "https://gemini.google.com",
    "chatgpt": "https://chatgpt.com",
    "grok": "https://grok.com",
}
PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


class BrowserHandoffV2Test(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repo = self.root / "ios project"
        self.repo.mkdir()
        self.env = dict(
            os.environ,
            XDG_CONFIG_HOME=str(self.root / "config"),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            PYTHONDONTWRITEBYTECODE="1",
        )
        self.git("init", "--quiet")
        self.git("config", "user.name", "Browser fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.hooksPath", os.devnull)
        self.git("commit", "--allow-empty", "--quiet", "-m", "test baseline")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), *args],
            env=self.env,
            text=True,
        ).strip()

    def cli(self, command, *args, invalid=False):
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "browser_handoff.py"), command, "--repo", str(self.repo), *args],
            text=True,
            capture_output=True,
            env=self.env,
            timeout=15,
        )
        if invalid:
            self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
            return None
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def bind(self, target, identity):
        return self.cli("bind", "--target", target, "--identity", identity)

    def start_job(self, targets, question=QUESTION, current_accounts=False, extra=()):
        flags = [arg for target in targets for arg in ("--target", target)]
        if current_accounts:
            flags.append("--current-accounts")
        return self.cli("start", "--question", question, *flags, *extra)

    def plan(self, job_id, *targets):
        flags = [arg for target in targets for arg in ("--target", target)]
        return self.cli("plan", "--job-id", job_id, *flags)

    def claim(self, job_id, target):
        return self.cli("claim", "--job-id", job_id, "--target", target)

    def record(self, job_id, target, claim_id, outcome, receipt, invalid=False):
        return self.cli(
            "record",
            "--job-id", job_id,
            "--target", target,
            "--claim-id", claim_id,
            "--outcome", outcome,
            "--receipt", receipt,
            invalid=invalid,
        )

    def test_chrome_group_and_antigravity_targets_have_independent_identity_and_receipt(self):
        identities = {
            "chrome/1/gemini": "private-g1",
            "chrome/2/chatgpt": "private-g2",
            "chrome/7/grok": "private-g7",
            "antigravity/gemini": "private-agy-g",
            "antigravity/chatgpt": "private-agy-c",
            "antigravity/grok": "private-agy-x",
        }
        for target, identity in identities.items():
            self.bind(target, identity)

        started = self.start_job(list(identities))
        job_id = started["job_id"]
        planned = started["targets"]
        self.assertEqual(planned.keys(), identities.keys())
        for target, identity in identities.items():
            with self.subTest(target=target):
                service = target.split("/")[-1]
                self.assertEqual(planned[target]["identity"], identity)
                self.assertEqual(planned[target]["origin"].rstrip("/"), ORIGINS[service])
                self.assertEqual(planned[target]["status"], "pending")
                claimed = self.claim(job_id, target)
                self.assertTrue(claimed["claimed"])
                self.assertIn(QUESTION, claimed["prompt"])
                self.assertIn(target, claimed["prompt"])
                self.assertNotIn(identity, claimed["prompt"])
                self.record(job_id, target, claimed["claim_id"], "sent", "receipt-" + identity)

        targets = self.cli("status", "--job-id", job_id)["targets"]
        for target, identity in identities.items():
            self.assertEqual(targets[target]["status"], "sent")
            self.assertEqual(targets[target]["receipt"], "receipt-" + identity)
        # Job state lives under .git/web-handoff/jobs and leaves working tree clean
        self.assertTrue((self.repo / ".git" / "web-handoff" / "jobs" / job_id / "browser.json").is_file())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_rebinding_only_affects_new_jobs_and_missing_binding_is_atomic(self):
        self.bind("chrome/1/gemini", "account-A")
        self.bind("chrome/2/chatgpt", "account-C")
        started = self.start_job(["chrome/1/gemini"])
        job_id = started["job_id"]
        self.bind("chrome/1/gemini", "account-B")

        # Existing job retains original identity
        self.assertEqual(self.plan(job_id, "chrome/1/gemini")["targets"]["chrome/1/gemini"]["identity"], "account-A")
        # Planning an unbound target alongside a bound one fails atomically
        self.cli("plan", "--job-id", job_id, "--target", "chrome/2/chatgpt", "--target", "chrome/3/grok", invalid=True)
        self.assertEqual(set(self.cli("status", "--job-id", job_id)["targets"].keys()), {"chrome/1/gemini"})

        expanded = self.plan(job_id, "chrome/2/chatgpt")
        self.assertEqual(set(expanded["targets"].keys()), {"chrome/1/gemini", "chrome/2/chatgpt"})
        new_job = self.start_job(["chrome/1/gemini"], question="New SDK research")
        self.assertEqual(new_job["targets"]["chrome/1/gemini"]["identity"], "account-B")

    def test_copy_passes_only_the_prompt_to_pbcopy_and_keeps_target_pending(self):
        target = "chrome/2/chatgpt"
        self.bind(target, "visible account")
        started = self.start_job([target])
        job_id = started["job_id"]
        planned = started["targets"][target]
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

    def test_concurrent_claim_once_and_uncertain_vs_not_sent_state_machine(self):
        self.bind("chrome/1/gemini", "acct-1")
        self.bind("chrome/2/chatgpt", "acct-2")
        started = self.start_job(["chrome/1/gemini", "chrome/2/chatgpt"])
        job_id = started["job_id"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            claims = list(pool.map(lambda _: self.claim(job_id, "chrome/1/gemini"), range(4)))
        winners = [c["claim_id"] for c in claims if c["claimed"]]
        self.assertEqual(len(winners), 1)

        # uncertain blocks retry until reconciled
        self.record(job_id, "chrome/1/gemini", winners[0], "uncertain", "Lost confirmation")
        self.assertFalse(self.claim(job_id, "chrome/1/gemini")["claimed"])
        reconciled = self.record(job_id, "chrome/1/gemini", winners[0], "sent", "Later confirmed")
        self.assertEqual(reconciled["targets"]["chrome/1/gemini"]["status"], "sent")

        # not-sent allows fresh claim with new claim_id
        c2 = self.claim(job_id, "chrome/2/chatgpt")
        self.record(job_id, "chrome/2/chatgpt", c2["claim_id"], "not-sent", "Draft still present")
        retry = self.claim(job_id, "chrome/2/chatgpt")
        self.assertTrue(retry["claimed"])
        self.assertNotEqual(c2["claim_id"], retry["claim_id"])
        self.record(job_id, "chrome/2/chatgpt", c2["claim_id"], "sent", "stale", invalid=True)
        ok = self.record(job_id, "chrome/2/chatgpt", retry["claim_id"], "sent", "confirmed")
        self.assertEqual(ok["targets"]["chrome/2/chatgpt"]["status"], "sent")

    def test_start_resumes_same_brief_and_distinct_attachments_create_distinct_jobs(self):
        target = "chrome/2/chatgpt"
        self.bind(target, "local-account")
        shot1 = self.root / "bug1.png"
        shot2 = self.root / "bug2.png"
        shot1.write_bytes(PNG_BYTES + b"1111")
        shot2.write_bytes(PNG_BYTES + b"2222")

        first = self.start_job([target], extra=("--attach", str(shot1)))
        resumed = self.start_job([target], extra=("--attach", str(shot1)))
        other = self.start_job([target], extra=("--attach", str(shot2)))

        self.assertEqual(first["job_id"], resumed["job_id"])
        self.assertNotEqual(first["job_id"], other["job_id"])
        atts = first["targets"][target]["attachments"]
        self.assertEqual(len(atts), 1)
        self.assertEqual(atts[0]["name"], "bug1.png")
        self.assertEqual(atts[0]["mime"], "image/png")
        self.assertNotIn("base64", atts[0])
        self.assertIn("Attached Files: bug1.png", first["targets"][target]["prompt"])

    def test_large_file_over_16kb_and_binary_context_files_auto_promote_to_native_attachments(self):
        src = self.repo / "Sources"
        src.mkdir()
        small_file = src / "Small.swift"
        small_file.write_text("struct Small {\n    let x = 1\n    let y = 2\n}\n", encoding="utf-8")
        big_file = src / "HugeEngine.swift"
        big_body = "\n".join(f"let line_{i:04d} = \"payload_{i:04d}_padding_for_size\"" for i in range(600)) + "\n"
        self.assertGreater(len(big_body), browser_handoff.AUTO_ATTACH_THRESHOLD_CHARS)
        big_file.write_text(big_body, encoding="utf-8")
        shot = src / "crash.png"
        shot.write_bytes(PNG_BYTES)
        self.git("add", "Sources")
        self.git("commit", "--quiet", "-m", "add small, big, and png")

        # Path traversal guard must reject ../outside.txt even for binary or large files
        (self.root / "outside.png").write_bytes(PNG_BYTES)
        bad_spec = self.root / "bad-tasks.json"
        bad_spec.write_text(
            json.dumps({
                "question": "Escape repo",
                "subtasks": {"chrome/1/gemini": {"question": "Read outside", "context_files": ["../outside.png"]}},
            }),
            encoding="utf-8",
        )
        self.cli("start", "--tasks-file", str(bad_spec), "--current-accounts", invalid=True)

        # Good tasks: small file & line range inline; >16KB text file & PNG auto-promote without truncation!
        good_spec = self.root / "tasks.json"
        good_spec.write_text(
            json.dumps({
                "question": "审查大文件和截图",
                "subtasks": {
                    "chrome/1/gemini": {
                        "role": "完整文件分析",
                        "question": "检查 HugeEngine.swift 与 crash.png",
                        "context_files": ["Sources/Small.swift", "Sources/HugeEngine.swift", "Sources/crash.png"],
                    },
                    "chrome/2/chatgpt": {
                        "role": "行号切片分析",
                        "question": "只看 HugeEngine.swift 前 5 行",
                        "context_files": ["Sources/HugeEngine.swift:1-5"],
                    },
                },
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        planned = self.cli("start", "--tasks-file", str(good_spec), "--current-accounts")
        g1 = planned["targets"]["chrome/1/gemini"]
        g2 = planned["targets"]["chrome/2/chatgpt"]

        # Group 1: Small.swift is inlined; HugeEngine.swift (>16KB) and crash.png auto-attached!
        self.assertIn("struct Small", g1["prompt"])
        self.assertNotIn("line_0599", g1["prompt"])
        self.assertNotIn("truncated", g1["prompt"])
        att_names = [a["name"] for a in g1["attachments"]]
        self.assertEqual(att_names, ["HugeEngine.swift", "crash.png"])
        self.assertTrue(all(a.get("auto_attached") for a in g1["attachments"]))
        self.assertIn("Attached Files: HugeEngine.swift, crash.png", g1["prompt"])

        # Group 2: Explicit line range :1-5 stays inlined without creating an attachment
        self.assertIn("line_0000", g2["prompt"])
        self.assertNotIn("line_0010", g2["prompt"])
        self.assertFalse(g2.get("attachments"))

    def test_chrome_bg_send_and_followup_encode_attachments_on_wire(self):
        repo = browser_handoff.Repository(self.repo)
        pdf = self.root / "spec.pdf"
        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
        pdf.write_bytes(pdf_bytes)
        shot = self.root / "followup.png"
        shot.write_bytes(PNG_BYTES)

        seen_payloads = []

        def fake_bridge_request(payload, group=None, timeout=90.0):
            seen_payloads.append((payload, group, timeout))
            action = payload["action"]
            if action == "send":
                return {
                    "target": payload["target"],
                    "group": group,
                    "tab_id": 201,
                    "chat_url": "https://gemini.google.com/app/att-chat",
                    "outcome": "sent",
                    "identity": "u@example.invalid",
                    "receipt": "Sent with attachment",
                }
            if action == "followup":
                return {
                    "target": payload["target"],
                    "group": group,
                    "tab_id": 201,
                    "chat_url": "https://gemini.google.com/app/att-chat",
                    "outcome": "sent",
                    "identity": "u@example.invalid",
                    "receipt": "Followup sent with screenshot",
                }
            raise AssertionError(f"Unexpected action: {action}")

        with patch.object(browser_handoff.chrome_bridge, "request", side_effect=fake_bridge_request):
            sent = browser_handoff.send(
                repo,
                argparse.Namespace(
                    repo=self.repo,
                    target=["chrome/1/gemini"],
                    subtask=None,
                    tasks_file=None,
                    attach=[str(pdf)],
                    job_id=None,
                    question="Review spec.pdf",
                    brief=None,
                    current_accounts=True,
                    collect=False,
                    expand_groups=False,
                ),
            )
            self.assertTrue(sent["all_sent"])
            self.assertEqual(sent["targets"]["chrome/1/gemini"]["attachments"], ["spec.pdf"])

            fu = browser_handoff.followup(
                repo,
                argparse.Namespace(
                    job_id=sent["job_id"],
                    target="chrome/1/gemini",
                    question="Check this screenshot too",
                    brief=None,
                    attach=[str(shot)],
                    collect=False,
                    wait=0,
                ),
            )
            self.assertTrue(fu["all_sent"])
            self.assertEqual(fu["attachments"], ["followup.png"])

        send_payload, _g1, send_timeout = seen_payloads[0]
        self.assertEqual(send_timeout, 120.0)
        self.assertEqual(len(send_payload["attachments"]), 1)
        self.assertEqual(send_payload["attachments"][0]["name"], "spec.pdf")
        self.assertEqual(send_payload["attachments"][0]["mime"], "application/pdf")
        self.assertEqual(base64.b64decode(send_payload["attachments"][0]["base64"]), pdf_bytes)

        fu_payload, _g2, fu_timeout = seen_payloads[1]
        self.assertEqual(fu_timeout, 120.0)
        self.assertEqual(fu_payload["attachments"][0]["name"], "followup.png")
        self.assertEqual(base64.b64decode(fu_payload["attachments"][0]["base64"]), PNG_BYTES)

    def test_doctor_reports_chrome_bridge_readiness(self):
        with patch.object(
            browser_handoff.chrome_bridge,
            "bridge_status",
            return_value={"connected": True, "extension_dir": "/ext", "groups": {}},
        ):
            res = browser_handoff.doctor()
            self.assertTrue(res["ready"])
            self.assertEqual(res["outcome"], "ready")
        with patch.object(
            browser_handoff.chrome_bridge,
            "bridge_status",
            return_value={"connected": False, "extension_dir": "/ext", "groups": {}},
        ):
            res = browser_handoff.doctor()
            self.assertFalse(res["ready"])
            self.assertEqual(res["outcome"], "not-connected")

    def test_candidate_extraction_checks_unified_diff_without_modifying_worktree(self):
        tracked = self.repo / "cache.py"
        tracked.write_text("VALUE = 1\n", encoding="utf-8")
        self.git("add", "cache.py")
        self.git("commit", "--quiet", "-m", "add cache.py")

        self.bind("chrome/2/chatgpt", "acct")
        started = self.start_job(["chrome/2/chatgpt"], question="Patch cache.py")
        job_id = started["job_id"]
        reply_md = self.root / "reply.md"
        reply_md.write_text(
            "Clean patch, conflicting patch, unsafe hint:\n\n"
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
        imported = self.cli("import-reply", "--job-id", job_id, "--target", "chrome/2/chatgpt", "--reply-file", str(reply_md))
        cands = imported["reply"]["candidates"]
        self.assertEqual(len(cands), 3)
        self.assertTrue(cands[0]["git_apply_check"]["applicable"])
        self.assertFalse(cands[1]["git_apply_check"]["applicable"])
        self.assertIsNone(cands[2]["target_path_hint"])
        self.assertEqual(tracked.read_text(encoding="utf-8"), "VALUE = 1\n")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_end_to_end_closed_loop_split_collect_verify_fail_followup_and_pass(self):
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

        repo = browser_handoff.Repository(self.repo)

        def fake_send(slot):
            host = "gemini.google.com/app/g1" if "gemini" in slot["target"] else "chatgpt.com/c/c1"
            slot["_captured_chat_url"] = "https://" + host
            slot["_captured_tab_id"] = 101 if "gemini" in slot["target"] else 102
            slot["_captured_group"] = "1" if "gemini" in slot["target"] else "2"
            return "sent", "Sent " + slot["target"]

        def fake_collect(slot):
            if slot["target"] == "chrome/1/gemini":
                md = "竞态根因：`compute_slots` 返回了 3 而不是预期的 4。\n"
            elif slot["round"] == 1:
                md = (
                    "初版补丁：\n\n"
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
                    "修正后的补丁：\n\n"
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
                "format": "dom-markdown",
                "receipt": f"Collected round {slot['round']}",
                "chat_url": slot.get("chat_url"),
                "tab_id": slot.get("tab_id"),
                "group": slot.get("group"),
            }

        def fake_followup(slot):
            self.assertIn("AssertionError: 5 != 4", slot["prompt"])
            return "sent", f"Sent round {slot['round']}", slot.get("chat_url"), slot.get("tab_id")

        with patch.object(browser_handoff, "chrome_bg_send", side_effect=fake_send), \
             patch.object(browser_handoff, "chrome_bg_collect", side_effect=fake_collect), \
             patch.object(browser_handoff, "chrome_bg_followup", side_effect=fake_followup):
            dispatched = browser_handoff.send(
                repo,
                argparse.Namespace(
                    repo=self.repo,
                    target=None,
                    subtask=[
                        "1/gemini=分析 compute_slots 的问题",
                        "2/chatgpt=给出修复 image_cache.py 的 unified diff",
                    ],
                    tasks_file=None,
                    attach=[],
                    job_id=None,
                    question="修复 image_cache 测试失败",
                    brief=None,
                    current_accounts=True,
                    collect=True,
                    wait=10,
                    expand_groups=False,
                ),
            )
            self.assertTrue(dispatched["all_sent"])
            self.assertTrue(dispatched["all_collected"])
            job_id = dispatched["job_id"]

            patch_1 = dispatched["collected"]["chrome/2/chatgpt"]["candidates"][0]["saved_path"]
            self.git("apply", patch_1)

            failed_verify = browser_handoff.verify(
                repo,
                argparse.Namespace(
                    job_id=job_id,
                    target="chrome/2/chatgpt",
                    timeout=30,
                    auto_followup=True,
                    collect=True,
                    wait=10,
                    cmd=["--", sys.executable, "-B", "-m", "unittest", "test_image_cache"],
                ),
            )["verification"]
            self.assertFalse(failed_verify["passed"])
            self.assertEqual(failed_verify["auto_followup"]["round"], 2)
            self.assertTrue(failed_verify["auto_followup"]["all_collected"])

            patch_2 = failed_verify["auto_followup"]["collection"]["candidates"][0]["saved_path"]
            self.git("apply", patch_2)
            passed_verify = browser_handoff.verify(
                repo,
                argparse.Namespace(
                    job_id=job_id,
                    target="chrome/2/chatgpt",
                    timeout=30,
                    auto_followup=False,
                    collect=False,
                    wait=0,
                    cmd=["--", sys.executable, "-B", "-m", "unittest", "test_image_cache"],
                ),
            )["verification"]
            self.assertTrue(passed_verify["passed"])
            self.assertIsNone(passed_verify["followup_brief_path"])

    def test_end_marker_generation_custom_strict_and_disabled_modes(self):
        # 1. Default auto per-turn end marker
        auto_job = self.start_job(["chrome/1/gemini"], current_accounts=True)
        expected_auto = f"[[WH_END:{auto_job['job_id'][-8:]}-r1]]"
        self.assertEqual(auto_job["end_marker_mode"], "auto")
        self.assertFalse(auto_job["strict_end_marker"])
        self.assertEqual(auto_job["targets"]["chrome/1/gemini"]["end_marker"], expected_auto)
        self.assertIn(expected_auto, auto_job["targets"]["chrome/1/gemini"]["prompt"])

        # 2. Custom end marker + strict mode
        custom_job = self.start_job(
            ["chrome/2/chatgpt"],
            question="Explain Swift macros.",
            current_accounts=True,
            extra=("--end-marker", "【全部回答完毕】", "--strict-end-marker"),
        )
        self.assertEqual(custom_job["end_marker_mode"], "custom")
        self.assertTrue(custom_job["strict_end_marker"])
        self.assertEqual(custom_job["targets"]["chrome/2/chatgpt"]["end_marker"], "【全部回答完毕】")
        self.assertIn("【全部回答完毕】", custom_job["targets"]["chrome/2/chatgpt"]["prompt"])

        # 3. Disabled end marker
        off_job = self.start_job(
            ["chrome/3/grok"],
            question="No marker needed.",
            current_accounts=True,
            extra=("--no-end-marker",),
        )
        self.assertEqual(off_job["end_marker_mode"], "off")
        self.assertEqual(off_job["targets"]["chrome/3/grok"]["end_marker"], "")
        self.assertNotIn("WH_END", off_job["targets"]["chrome/3/grok"]["prompt"])

    def test_ingest_event_stores_reply_with_end_marker_metadata_and_blocker_alerts(self):
        started = self.start_job(["chrome/1/gemini", "chrome/2/chatgpt"], current_accounts=True)
        job_id = started["job_id"]
        c1 = self.claim(job_id, "chrome/1/gemini")
        self.record(job_id, "chrome/1/gemini", c1["claim_id"], "sent", "sent g1")
        c2 = self.claim(job_id, "chrome/2/chatgpt")
        self.record(job_id, "chrome/2/chatgpt", c2["claim_id"], "sent", "sent g2")

        ev_collected = self.root / "ev_collected.json"
        ev_collected.write_text(
            json.dumps({
                "job_id": job_id,
                "target": "chrome/1/gemini",
                "group": "1",
                "round": 1,
                "outcome": "collected",
                "completion_reason": "end-marker",
                "end_marker_matched": True,
                "reply_markdown": "已定位根因：缺少锁保护。",
                "receipt": "End marker confirmed.",
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        res1 = self.cli("ingest-event", "--event-file", str(ev_collected))
        self.assertTrue(res1["ingested"])
        self.assertTrue(res1["reply"]["end_marker_matched"])
        self.assertEqual(res1["reply"]["completion_reason"], "end-marker")

        ev_blocked = self.root / "ev_blocked.json"
        ev_blocked.write_text(
            json.dumps({
                "job_id": job_id,
                "target": "chrome/2/chatgpt",
                "group": "2",
                "round": 1,
                "outcome": "blocked",
                "block_reason": "captcha",
                "detail": "Cloudflare verification required",
            }),
            encoding="utf-8",
        )
        res2 = self.cli("ingest-event", "--event-file", str(ev_blocked))
        self.assertTrue(res2["ingested"])
        self.assertEqual(res2["status"], "blocked")

        digest = self.cli("digest", "--job-id", job_id, "--print-markdown")
        self.assertIn("collected (end-marker)", digest["markdown"])
        self.assertIn("blocked (captcha)", digest["markdown"])


if __name__ == "__main__":
    unittest.main()
