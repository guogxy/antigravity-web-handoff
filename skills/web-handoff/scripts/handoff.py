#!/usr/bin/env python3
"""Track provider handoffs in the project repository's private Git directory."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import uuid


PROVIDERS = ("gemini", "grok")
JOB_ID_PATTERN = re.compile(r"ios-[a-f0-9]{24}")
REPOSITORY_PATTERN = r"([a-zA-Z0-9-]+)/([a-zA-Z0-9_.-]+)"
ISSUE_PATTERN = re.compile(rf"/{REPOSITORY_PATTERN}/issues/([1-9][0-9]*)/?")


class HandoffError(Exception):
    """Report an invalid input or state without a traceback."""


def git(repo, *args):
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
    )
    if result.returncode:
        # Remote URLs and Git configuration errors can contain credentials.
        raise HandoffError(f"git {args[0]} failed in {repo}")
    return result.stdout.strip()


def parse_issue_url(url):
    parsed = urlsplit(url)
    match = ISSUE_PATTERN.fullmatch(parsed.path)
    if parsed.scheme != "https" or parsed.netloc.lower() != "github.com" or not match:
        raise HandoffError("Use a GitHub issue URL like https://github.com/OWNER/REPO/issues/123")
    owner, name, number = match.groups()
    repository = f"{owner.lower()}/{name.lower()}"
    return repository, f"https://github.com/{repository}/issues/{number}"


def github_repository(url):
    if url.lower().startswith("git@github.com:"):
        url = f"ssh://git@github.com/{url.split(':', 1)[1]}"
    parsed = urlsplit(url)
    if parsed.scheme == "https" and parsed.hostname == "github.com":
        if parsed.port not in (None, 443):
            return None
    elif parsed.scheme == "ssh" and parsed.hostname in ("github.com", "ssh.github.com"):
        pass
    else:
        return None
    path = parsed.path.strip("/").removesuffix(".git")
    match = re.fullmatch(REPOSITORY_PATTERN, path)
    return path.lower() if match else None


class Repository:
    def __init__(self, directory):
        self.root = Path(git(directory, "rev-parse", "--show-toplevel"))
        git_dir = git(self.root, "rev-parse", "--git-common-dir")
        self.jobs = (self.root / git_dir).resolve() / "ios-handoff" / "jobs"

    def head(self):
        return git(self.root, "rev-parse", "--verify", "HEAD^{commit}")

    def github_remotes(self):
        repositories = set()
        for remote in git(self.root, "remote").splitlines():
            for url in git(self.root, "remote", "get-url", "--all", "--", remote).splitlines():
                repository = github_repository(url)
                if repository:
                    repositories.add(repository)
        return sorted(repositories)


def atomic_write(path, content):
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_name, path)
    finally:
        Path(temp_name).unlink(missing_ok=True)


@contextmanager
def locked_job(repo, job_id, create=False):
    if not JOB_ID_PATTERN.fullmatch(job_id):
        raise HandoffError(f"Invalid job ID: {job_id}")
    directory = repo.jobs / job_id
    if create:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not directory.is_dir():
        raise HandoffError(f"Job {job_id} was not found in this repository")
    lock_fd = os.open(directory / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(lock_fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield directory / "job.json"


def read_job(path):
    if not path.is_file():
        raise HandoffError(f"Job {path.parent.name} has no saved record")
    job = json.loads(path.read_text(encoding="utf-8"))
    if job.get("schema_version") != 1 or job.get("job_id") != path.parent.name:
        raise HandoffError(f"Invalid saved record for {path.parent.name}")
    return job


def save_job(path, job):
    atomic_write(path, json.dumps(job, ensure_ascii=False, indent=2) + "\n")


def result_path(job_path, provider):
    return job_path.with_name(f"{provider}.md")


def job_status(job_path, job):
    providers = {}
    for provider, submission in job["submissions"].items():
        path = result_path(job_path, provider)
        result = {"status": "collected", "path": str(path)} if path.is_file() else {
            "status": "missing",
            "path": None,
        }
        providers[provider] = {"submission": submission, "result": result}
    return {
        "job_id": job["job_id"],
        "issue_url": job["issue_url"],
        "base_sha": job["base_sha"],
        "question": job["question"],
        "job_path": str(job_path),
        "providers": providers,
    }


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def prepare(repo, args):
    repository, issue_url = parse_issue_url(args.issue_url)
    if repository not in repo.github_remotes():
        raise HandoffError("The issue does not belong to a GitHub remote of this repository")
    question = args.question if args.brief is None else args.brief.read_text(encoding="utf-8-sig")
    question = question.replace("\r\n", "\n").strip()
    if not question:
        raise HandoffError("Provide a nonempty question or brief")

    base_sha = repo.head()
    material = json.dumps([issue_url, base_sha, question], ensure_ascii=False).encode("utf-8")
    job_id = "ios-" + hashlib.sha256(material).hexdigest()[:24]
    with locked_job(repo, job_id, create=True) as path:
        if path.exists():
            job = read_job(path)
            if (job["issue_url"], job["base_sha"], job["question"]) != (issue_url, base_sha, question):
                raise HandoffError(f"Job ID collision for {job_id}")
        else:
            job = {
                "schema_version": 1,
                "job_id": job_id,
                "issue_url": issue_url,
                "base_sha": base_sha,
                "question": question,
                "created_at": timestamp(),
                "submissions": {name: {"status": "pending"} for name in PROVIDERS},
            }
            save_job(path, job)
        return job_status(path, job)


def status(repo, args):
    with locked_job(repo, args.job_id) as path:
        return job_status(path, read_job(path))


def claim(repo, args):
    with locked_job(repo, args.job_id) as path:
        job = read_job(path)
        submission = job["submissions"][args.provider]
        response = {
            "job_id": args.job_id,
            "provider": args.provider,
            "claimed": False,
            "claim_id": None,
            "submission": submission,
        }
        if result_path(path, args.provider).is_file():
            response["reason"] = "result_already_collected"
            return response
        if submission["status"] != "pending" and not (
            submission["status"] == "rejected" and args.retry_rejected
        ):
            response["reason"] = "submission_" + submission["status"]
            return response

        claim_id = uuid.uuid4().hex
        submission = {
            "status": "claimed",
            "claim_id": claim_id,
            "attempt": submission.get("attempt", 0) + 1,
            "claimed_at": timestamp(),
        }
        job["submissions"][args.provider] = submission
        save_job(path, job)
        response.update(claimed=True, claim_id=claim_id, submission=submission)
        return response


def record(repo, args):
    receipt = args.receipt.strip() if args.receipt else None
    if args.outcome == "submitted" and not receipt:
        raise HandoffError("Record the provider receipt when confirming submission")
    with locked_job(repo, args.job_id) as path:
        job = read_job(path)
        submission = job["submissions"][args.provider]
        if submission.get("claim_id") != args.claim_id:
            raise HandoffError("The claim ID does not match this provider's active submission")
        if submission["status"] == args.outcome and submission.get("receipt") == receipt:
            return job_status(path, job)
        if submission["status"] not in ("claimed", "ambiguous"):
            raise HandoffError(f"Cannot change a {submission['status']} submission")

        submission.update(status=args.outcome, receipt=receipt, recorded_at=timestamp())
        save_job(path, job)
        return job_status(path, job)


def collect(repo, args):
    report = args.report.read_text(encoding="utf-8-sig")
    with locked_job(repo, args.job_id) as path:
        job = read_job(path)
        header = [f"Job ID: {job['job_id']}", f"Base SHA: {job['base_sha']}", ""]
        lines = report.rstrip().splitlines()
        if lines[:3] != header:
            raise HandoffError("The report must start with the matching Job ID and Base SHA, then a blank line")
        footer = f"End of report: {job['job_id']}"
        if lines[-1] != footer or not any(line.strip() for line in lines[3:-1]):
            raise HandoffError(f"The report must contain a nonempty body followed by '{footer}'")
        target = result_path(path, args.provider)
        if not target.is_file():
            atomic_write(target, report)
        elif target.read_text(encoding="utf-8") != report:
            raise HandoffError(f"A different report was already collected for {args.provider}")
        return job_status(path, job)


def doctor(repo, _args):
    return {
        "repository": str(repo.root),
        "job_directory": str(repo.jobs),
        "github_remotes": repo.github_remotes(),
        "base_sha": repo.head(),
        "python": sys.executable,
        "tools": {tool: shutil.which(tool) for tool in ("git", "gh", "agy", "codex", "xcodebuild")},
    }


def command_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    definitions = (
        ("prepare", prepare, "Prepare or resume a versioned handoff"),
        ("status", status, "Read a handoff's provider and result status"),
        ("claim", claim, "Reserve the right to send one provider request"),
        ("record", record, "Record the outcome of a claimed request"),
        ("collect", collect, "Collect a matching local Markdown report"),
        ("doctor", doctor, "Show the local Git repository and available tools"),
    )
    for name, handler, description in definitions:
        command = commands.add_parser(name, help=description)
        command.set_defaults(handler=handler)
        command.add_argument("--repo", type=Path, default=Path.cwd(), help="Git checkout or worktree")
        if name in ("status", "claim", "record", "collect"):
            command.add_argument("--job-id", required=True)
        if name in ("claim", "record", "collect"):
            command.add_argument("--provider", choices=PROVIDERS, required=True)
        if name == "prepare":
            command.add_argument("--issue-url", required=True)
            question = command.add_mutually_exclusive_group(required=True)
            question.add_argument("--question")
            question.add_argument("--brief", type=Path)
        elif name == "claim":
            command.add_argument("--retry-rejected", action="store_true", help="Retry a request known not to have been sent")
        elif name == "record":
            command.add_argument("--claim-id", required=True)
            command.add_argument("--outcome", choices=("submitted", "ambiguous", "rejected"), required=True)
            command.add_argument("--receipt", help="Provider receipt or reason for an uncertain or rejected outcome")
        elif name == "collect":
            command.add_argument("--report", type=Path, required=True)
    return parser


def main():
    args = command_parser().parse_args()
    try:
        result = args.handler(Repository(args.repo), args)
        print(json.dumps(result, ensure_ascii=False))
    except (HandoffError, OSError, ValueError) as error:
        print(f"web-handoff: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
