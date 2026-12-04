"""Google user OAuth and the three Workspace operations used by Web Handoff."""
import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
import time
import webbrowser
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

SCOPES = ["https://www.googleapis.com/auth/gmail.send", "https://www.googleapis.com/auth/drive.readonly"]
TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE = "https://www.googleapis.com/drive/v3"


class WorkspaceError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class GoogleRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A redirect must never replay a token or a signed-in POST at another origin.
        if urlparse(newurl).netloc != urlparse(req.full_url).netloc or urlparse(newurl).scheme != "https":
            raise WorkspaceError("Unexpected Google API redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request(url, *, token=None, data=None, form=False, plain=False):
    headers = {"Accept": "text/plain" if plain else "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = None
    if data is not None:
        body = (urlencode(data) if form else json.dumps(data)).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    try:
        with build_opener(GoogleRedirects()).open(Request(url, data=body, headers=headers), timeout=30) as response:
            raw = response.read()
    except HTTPError as exc:
        raise WorkspaceError(f"Google returned HTTP {exc.code}. Check the account, APIs and permissions.", exc.code) from None
    except (URLError, OSError) as exc:
        raise WorkspaceError("Google request interrupted. Check network and provider history before retrying.") from exc
    return raw.decode("utf-8") if plain else json.loads(raw)


def config_path():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "web-handoff" / "google.json"


def load_config():
    try:
        return json.loads(config_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise WorkspaceError("Run setup first to connect Gmail and the results folder.") from None


def save_config(config):
    path = config_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as handle:
        json.dump(config, handle)
        name = handle.name
    os.replace(name, path)


def access_token(config):
    result = request(TOKEN_URL, data={
        "client_id": config["client_id"], "client_secret": config["client_secret"],
        "refresh_token": config["refresh_token"], "grant_type": "refresh_token",
    }, form=True)
    return result["access_token"]


def read_folder_id(value):
    match = re.fullmatch(r"(?:https://drive\.google\.com/drive/(?:u/\d+/)?folders/)?([A-Za-z0-9_-]+)(?:\?[^\s]*)?", value.strip())
    if not match:
        raise ValueError("Provide a Google Drive folder link or folder ID.")
    return match[1]


def setup(client_file, inbox, folder, mode):
    if not re.fullmatch(r"[^\s@<>;,]+@[^\s@<>;,]+\.[^\s@<>;,]+", inbox):
        raise ValueError("Provide one recipient email address.")
    folder_id = read_folder_id(folder)
    client = json.loads(Path(client_file).expanduser().read_text()).get("installed", {})
    if not client.get("client_id") or not client.get("client_secret"):
        raise ValueError("Choose a Google OAuth Desktop app client JSON file.")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    response = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            valid = (parsed.path == "/" and params.get("state") == [state]
                     and ("code" in params or "error" in params))
            if valid:
                response.update(params)
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Return to Web Handoff." if valid else b"Unexpected request.")

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        redirect_uri = f"http://127.0.0.1:{server.server_port}/"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        link = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": client["client_id"], "redirect_uri": redirect_uri, "response_type": "code",
            "scope": " ".join(SCOPES), "state": state, "code_challenge": challenge,
            "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent select_account",
        })
        print("Open this Google sign-in on this Mac and select your dispatch account:\n" + link, flush=True)
        webbrowser.open(link)
        deadline = time.monotonic() + 300
        while not response and time.monotonic() < deadline:
            server.timeout = min(5, max(0.1, deadline - time.monotonic()))
            server.handle_request()
    if "code" not in response:
        raise WorkspaceError("Sign-in was cancelled or timed out.")
    tokens = request(TOKEN_URL, data={
        "grant_type": "authorization_code", "code": response["code"][0], "client_id": client["client_id"],
        "client_secret": client["client_secret"], "code_verifier": verifier, "redirect_uri": redirect_uri,
    }, form=True)
    if not tokens.get("refresh_token") or not set(SCOPES).issubset(tokens.get("scope", "").split()):
        raise WorkspaceError("Google did not grant offline access with both required scopes.")
    token = tokens["access_token"]
    info = request(f"{DRIVE}/files/{folder_id}?fields=mimeType,trashed&supportsAllDrives=true", token=token)
    if info["mimeType"] != "application/vnd.google-apps.folder" or info.get("trashed"):
        raise WorkspaceError("Choose an accessible, active Drive folder.")
    sender = request(DRIVE + "/about?fields=user(emailAddress)", token=token)["user"]["emailAddress"]
    save_config(dict(client_id=client["client_id"], client_secret=client["client_secret"],
                     refresh_token=tokens["refresh_token"], sender=sender, inbox=inbox,
                     folder_id=folder_id, grok_mode=mode))
    return {"sender": sender, "inbox": inbox, "folder_id": folder_id, "grok_mode": mode}


def report_name(job, provider):
    return job["job_id"] + "-" + provider


def report_instructions(job, provider, folder_id):
    return (f"Create a new Google Doc named {report_name(job, provider)} in "
            f"https://drive.google.com/drive/folders/{folder_id}. Start the document body exactly with:\n"
            f"Job ID: {job['job_id']}\nBase SHA: {job['base_sha']}\n\n"
            "Then provide findings, sources, and a local verification step. When finished, end with this final line:\n"
            f"End of report: {job['job_id']}")


def compose_brief(config, job, providers):
    message = EmailMessage()
    message["To"] = config["inbox"]
    message["Subject"] = " ".join(["IOS-AI-REQUEST", *["WF" + p.upper() for p in providers], job["job_id"]])
    sections = [f"Issue: {job['issue_url']}\nBase SHA: {job['base_sha']}", job["question"]]
    sections.extend(p.upper() + "\n" + report_instructions(job, p, config["folder_id"]) for p in providers)
    message.set_content("\n\n".join(sections))
    return message


def send_brief(token, config, job, providers):
    message = compose_brief(config, job, providers)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    return request("https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                   token=token, data={"raw": raw})["id"]


def read_report(token, folder_id, name):
    # Names originate from the local job, never a user-supplied Drive query.
    def literal(value):
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
    query = (f"{literal(folder_id)} in parents and name = {literal(name)} and trashed = false "
             "and mimeType = 'application/vnd.google-apps.document'")
    params = {"q": query, "fields": "nextPageToken,files(id)", "pageSize": 2,
              "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
    result = request(DRIVE + "/files?" + urlencode(params), token=token)
    ids = result.get("files", [])
    if len(ids) > 1 or result.get("nextPageToken"):
        raise WorkspaceError(f"Duplicate documents named {name}. Resolve the duplicates and sync again.")
    if not ids:
        return None
    url = DRIVE + "/files/" + quote(ids[0]["id"], safe="") + "/export?mimeType=text%2Fplain"
    return request(url, token=token, plain=True).lstrip("\ufeff").replace("\r\n", "\n")
