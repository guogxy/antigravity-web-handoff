import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "web-handoff" / "scripts" / "handoff.py"
ISSUE_URL = "https://github.com/example/ios-app/issues/17"
QUESTION = "Inspect Swift concurrency in the image importer."


class HandoffCliTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()
        self.repo = self.directory / "repository"
        self.repo.mkdir()
        self.git("init", "--quiet")
        self.git("config", "user.name", "Handoff fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("commit", "--allow-empty", "--quiet", "-m", "fixture")
        self.git("remote", "add", "origin", "git@github.com:Example/iOS-App.git")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True).strip()

    def run_cli(self, command, *args, repo=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), command, "--repo", str(repo or self.repo), *args],
            capture_output=True,
            text=True,
        )

    def cli(self, command, *args, repo=None):
        result = self.run_cli(command, *args, repo=repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def prepare(self, question=QUESTION, issue_url=ISSUE_URL, repo=None):
        return self.cli("prepare", "--issue-url", issue_url, "--question", question, repo=repo)

    def job_args(self, job, provider="gemini"):
        return "--job-id", job["job_id"], "--provider", provider

    def report(self, job, body="## Findings\n\nThe importer crosses the actor boundary.", complete=True):
        file = self.directory / "input.md"
        content = f"Job ID: {job['job_id']}\nBase SHA: {job['base_sha']}\n\n{body}\n"
        if complete:
            content += f"\nEnd of report: {job['job_id']}\n"
        file.write_text(content, encoding="utf-8")
        return file

    def test_prepare_pins_head_and_reuses_same_job_across_linked_worktrees(self):
        job = self.prepare()
        self.assertEqual(job["base_sha"], self.git("rev-parse", "HEAD"))
        expected_parent = self.repo / ".git" / "ios-handoff" / "jobs"
        self.assertEqual(Path(job["job_path"]).parent.parent, expected_parent)
        self.assertEqual(self.git("status", "--porcelain"), "")

        worktree = self.directory / "worktree"
        self.git("worktree", "add", "--quiet", "--detach", str(worktree))
        repeated = self.prepare(issue_url=ISSUE_URL.replace("example", "Example") + "#top", repo=worktree)
        self.assertEqual(job, repeated)
        self.assertNotEqual(self.prepare(QUESTION + " Focus on cancellation.")["job_id"], job["job_id"])

        self.git("commit", "--allow-empty", "--quiet", "-m", "new baseline")
        self.assertNotEqual(self.prepare()["job_id"], job["job_id"])
        status = self.cli("status", "--job-id", job["job_id"])
        self.assertEqual(status["base_sha"], job["base_sha"])

    def test_prepare_from_brief_and_refuse_unrelated_issue_url(self):
        for url in ("https://github.com/other/ios-app/issues/17", ISSUE_URL.replace("issues", "pull")):
            with self.subTest(url=url):
                result = self.run_cli("prepare", "--issue-url", url, "--question", QUESTION)
                self.assertEqual(result.returncode, 2)
        self.assertFalse((self.repo / ".git" / "ios-handoff").exists())

        brief = self.directory / "brief.md"
        brief.write_text(QUESTION + "\n", encoding="utf-8")
        job = self.cli("prepare", "--issue-url", ISSUE_URL, "--brief", str(brief))
        self.assertEqual(job, self.prepare())

    def test_concurrent_claim_grants_exactly_one_dispatch(self):
        job = self.prepare()
        args = self.job_args(job)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda _: self.cli("claim", *args), range(8)))
        winners = [result for result in outcomes if result["claimed"]]
        self.assertEqual(len(winners), 1)
        winner = winners[0]
        self.assertTrue(all(result["claim_id"] is None for result in outcomes if not result["claimed"]))
        self.assertTrue(self.cli("claim", *self.job_args(job, "grok"))["claimed"])

        record_args = (*args, "--claim-id", winner["claim_id"])
        self.cli("record", *record_args, "--outcome", "ambiguous", "--receipt", "Request timed out")
        self.assertFalse(self.cli("claim", *args, "--retry-rejected")["claimed"])
        recorded = self.cli("record", *record_args, "--outcome", "submitted", "--receipt", "receipt-1")
        self.assertEqual(recorded["providers"]["gemini"]["submission"]["status"], "submitted")
        self.assertEqual(recorded["providers"]["grok"]["submission"]["status"], "claimed")

    def test_rejected_claim_requires_explicit_retry_and_old_holder_cannot_record(self):
        job = self.prepare()
        args = self.job_args(job)
        first = self.cli("claim", *args)
        original = (*args, "--claim-id", first["claim_id"])
        self.cli("record", *original, "--outcome", "rejected", "--receipt", "Provider denied delivery")
        self.assertFalse(self.cli("claim", *args)["claimed"])

        second = self.cli("claim", *args, "--retry-rejected")
        self.assertTrue(second["claimed"])
        self.assertNotEqual(first["claim_id"], second["claim_id"])
        self.assertEqual(second["submission"]["attempt"], 2)
        stale = self.run_cli("record", *original, "--outcome", "submitted", "--receipt", "stale")
        self.assertEqual(stale.returncode, 2)

    def test_collect_checks_id_and_sha_and_tracks_result_independently(self):
        job = self.prepare()
        args = self.job_args(job)
        wrong_job = {**job, "job_id": "ios-" + "0" * 24}
        wrong_sha = {**job, "base_sha": "0" * len(job["base_sha"])}
        for mismatched in (wrong_job, wrong_sha):
            with self.subTest(mismatched=mismatched):
                report = self.report(mismatched)
                self.assertEqual(self.run_cli("collect", *args, "--report", str(report)).returncode, 2)
        missing = self.cli("status", "--job-id", job["job_id"])
        self.assertEqual(missing["providers"]["gemini"]["result"]["status"], "missing")

        report = self.report(job)
        collected = self.cli("collect", *args, "--report", str(report))
        gemini = collected["providers"]["gemini"]
        self.assertEqual(gemini["submission"]["status"], "pending")
        self.assertEqual(gemini["result"]["status"], "collected")
        self.assertEqual(collected["providers"]["grok"]["result"]["status"], "missing")
        self.assertEqual(Path(gemini["result"]["path"]).read_text(encoding="utf-8"), report.read_text(encoding="utf-8"))
        self.assertEqual(collected, self.cli("collect", *args, "--report", str(report)))
        self.assertFalse(self.cli("claim", *args)["claimed"])

        changed = self.report(job, body="## A different report")
        self.assertEqual(self.run_cli("collect", *args, "--report", str(changed)).returncode, 2)

    def test_collect_rejects_incomplete_or_empty_reports(self):
        job = self.prepare()
        args = self.job_args(job)
        for body, complete in (("Still being written", False), (" \n  ", True)):
            with self.subTest(body=body, complete=complete):
                report = self.report(job, body=body, complete=complete)
                rejected = self.run_cli("collect", *args, "--report", str(report))
                self.assertEqual(rejected.returncode, 2)
                self.assertIn("End of report:", rejected.stderr)
        status = self.cli("status", "--job-id", job["job_id"])
        self.assertEqual(status["providers"]["gemini"]["result"]["status"], "missing")


if __name__ == "__main__":
    unittest.main()
