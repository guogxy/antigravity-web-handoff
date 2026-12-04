from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "web-handoff" / "scripts"
INBOX = "research@example.invalid"
FOLDER_ID = "fixture_reporting_folder"
ISSUE = "https://github.com/example/ios-app/issues/17"
QUESTION = "Compare SwiftUI preview regressions against the current release notes."


class ConnectedAppsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.repo = self.directory / "repo"
        self.repo.mkdir()
        self.env = {**os.environ, "XDG_CONFIG_HOME": str(self.directory / "config")}
        self.settings_path = self.directory / "config" / "web-handoff" / "tools.json"

        self.git("init", "--quiet")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "--allow-empty", "--quiet", "-m", "fixture")
        self.git("remote", "add", "origin", "https://github.com/example/ios-app.git")
        self.job = self.handoff("prepare", "--issue-url", ISSUE, "--question", QUESTION)
        self.configure()

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def run_script(self, script, *args):
        return subprocess.run([sys.executable, "-B", str(SCRIPTS / script), *args], env=self.env,
                              capture_output=True, text=True)

    def json_result(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def handoff(self, action, *args):
        return self.json_result(self.run_script("handoff.py", action, "--repo", str(self.repo), *args))

    def connected(self, action, *args):
        return self.run_script("connected_apps.py", action, "--repo", str(self.repo),
                               "--job-id", self.job["job_id"], *args)

    def configure(self):
        return self.json_result(self.run_script("connected_apps.py", "setup", "--inbox", INBOX,
                                               "--folder", f"https://drive.google.com/drive/folders/{FOLDER_ID}"))

    def finish(self, reservation, outcome, receipt=None):
        claim_file = self.directory / "reservation.json"
        claim_file.write_text(json.dumps(reservation), encoding="utf-8")
        extra_args = ("--receipt", receipt) if receipt else ()
        return self.connected("finish", "--claim-file", str(claim_file), "--outcome", outcome, *extra_args)

    def submissions(self):
        status = self.handoff("status", "--job-id", self.job["job_id"])
        return {provider: entry["submission"]["status"] for provider, entry in status["providers"].items()}

    def test_setting_file_is_private_and_separate_from_oauth_config(self):
        oauth = self.settings_path.with_name("google.json")
        original = '{"refresh_token":"fixture-only"}'
        oauth.write_text(original, encoding="utf-8")
        legacy = self.settings_path.parents[1] / "ios-ai-handoff" / "tools.json"
        legacy.parent.mkdir()
        legacy_config = '{"inbox":"legacy@example.invalid"}'
        legacy.write_text(legacy_config, encoding="utf-8")
        expected = {"mode": "connected_apps", "inbox": INBOX, "folder_id": FOLDER_ID}
        self.assertEqual(self.configure(), expected)
        self.assertEqual(oauth.read_text(encoding="utf-8"), original)
        self.assertEqual(legacy.read_text(encoding="utf-8"), legacy_config)
        self.assertEqual(stat.S_IMODE(self.settings_path.stat().st_mode), 0o600)

        self.settings_path.write_text(json.dumps({**expected, "other": "private"}), encoding="utf-8")
        settings = self.json_result(self.run_script("connected_apps.py", "settings"))
        self.assertEqual(settings, expected)

    def test_invalid_configuration_does_not_replace_settings(self):
        result = self.run_script("connected_apps.py", "setup", "--inbox", f"{INBOX},elsewhere@example.invalid",
                                 "--folder", FOLDER_ID)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(self.settings_path.read_text())["inbox"], INBOX)

    def test_preview_does_not_claim_or_change_job(self):
        email = self.json_result(self.connected("plan"))
        self.assertEqual(email["claims"], {})
        self.assertEqual(email["to"], INBOX)
        self.assertEqual(email["subject"], f"IOS-AI-REQUEST WFGEMINI WFGROK {self.job['job_id']}")
        self.assertEqual(email["report_titles"], [f"{self.job['job_id']}-{p}" for p in ("gemini", "grok")])
        for fragment in (QUESTION, ISSUE, self.job["base_sha"], FOLDER_ID):
            self.assertIn(fragment, email["body"])
        self.assertEqual(self.submissions(), {"gemini": "pending", "grok": "pending"})

    def test_concurrent_reservations_claim_each_provider_once(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            reservations = list(pool.map(lambda _: self.json_result(self.connected("reserve")), range(6)))
        claims = [provider for reservation in reservations for provider in reservation["claims"]]
        self.assertCountEqual(claims, ["gemini", "grok"])
        for reservation in reservations:
            if not reservation["claims"]:
                self.assertIsNone(reservation["subject"])
                self.assertIsNone(reservation["body"])
                continue
            self.assertEqual(reservation["report_titles"],
                             [f"{self.job['job_id']}-{provider}" for provider in reservation["claims"]])
            for provider in ("gemini", "grok"):
                self.assertEqual(f"WF{provider.upper()}" in reservation["subject"],
                                 provider in reservation["claims"])

    def test_finish_validates_all_claims_and_is_repeatable(self):
        reservation = self.json_result(self.connected("reserve"))
        tampered = {**reservation, "claims": {**reservation["claims"], "grok": "0" * 32}}
        self.assertEqual(self.finish(tampered, "submitted", "fixture-id").returncode, 2)
        self.assertEqual(self.finish(reservation, "submitted").returncode, 2)
        self.assertEqual(self.submissions(), {"gemini": "claimed", "grok": "claimed"})

        first = self.json_result(self.finish(reservation, "submitted", "fixture-id"))
        self.assertEqual(first, self.json_result(self.finish(reservation, "submitted", "fixture-id")))
        self.assertEqual(self.submissions(), {"gemini": "submitted", "grok": "submitted"})
        self.assertIsNone(self.json_result(self.connected("reserve"))["subject"])

    def test_reserving_rejected_requires_explicit_retry_and_ambiguous_cannot_reclaim(self):
        gemini = self.json_result(self.connected("reserve", "--providers", "gemini"))
        self.json_result(self.finish(gemini, "rejected", "No message was sent"))
        self.assertIsNone(self.json_result(self.connected("plan", "--providers", "gemini"))["subject"])
        retry = self.json_result(self.connected("reserve", "--providers", "gemini", "--retry-rejected"))
        self.assertNotEqual(retry["claims"]["gemini"], gemini["claims"]["gemini"])
        self.json_result(self.finish(retry, "ambiguous", "Delivery timed out"))
        self.assertEqual(self.submissions(), {"gemini": "ambiguous", "grok": "pending"})
        no_retry = self.json_result(self.connected("reserve", "--providers", "gemini", "--retry-rejected"))
        self.assertEqual(no_retry["claims"], {})


if __name__ == "__main__":
    unittest.main()
