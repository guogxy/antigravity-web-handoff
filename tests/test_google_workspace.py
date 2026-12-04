import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/web-handoff/scripts"))
import google_workspace as google


class GoogleSetupTests(unittest.TestCase):
    def test_desktop_consent_and_token_storage_using_loopback(self):
        # Exercise the local callback. The provider and browser are test doubles.
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
            path = Path(tmp) / "oauth.json"
            path.write_text(json.dumps({"installed": {"client_id": "test-client", "client_secret": "test-secret"}}))
            redirects = []

            def browser(url):
                query = parse_qs(urlsplit(url).query)
                self.assertEqual(query["code_challenge_method"], ["S256"])
                self.assertEqual(set(query["scope"][0].split()), set(google.SCOPES))
                callback = query["redirect_uri"][0]
                self.assertEqual(urlsplit(callback).hostname, "127.0.0.1")

                def complete():
                    with urlopen(callback + "?" + urlencode({"state": query["state"][0], "code": "test-code"}), timeout=5) as reply:
                        redirects.append(reply.status)

                thread = threading.Thread(target=complete)
                thread.start()
                self.addCleanup(thread.join)

            def provider(url, **kwargs):
                if url == google.TOKEN_URL:
                    self.assertIn("code_verifier", kwargs["data"])
                    return {"refresh_token": "test-refresh", "access_token": "test-access", "scope": " ".join(google.SCOPES)}
                self.assertEqual(kwargs["token"], "test-access")
                if "/files/" in url:
                    return {"mimeType": "application/vnd.google-apps.folder"}
                return {"user": {"emailAddress": "sender@example.invalid"}}

            with patch.object(google.webbrowser, "open", side_effect=browser), patch.object(google, "request", side_effect=provider), contextlib.redirect_stdout(io.StringIO()):
                result = google.setup(path, "receiver@example.invalid", "https://drive.google.com/drive/folders/fixture", "email")
            self.assertEqual(result["folder_id"], "fixture")
            self.assertNotIn("refresh_token", result)
            self.assertEqual(google.load_config()["refresh_token"], "test-refresh")
            self.assertEqual(google.config_path(), Path(tmp) / "web-handoff" / "google.json")
            self.assertEqual(google.config_path().stat().st_mode & 0o777, 0o600)
            self.assertEqual(redirects, [200])


if __name__ == "__main__":
    unittest.main()
