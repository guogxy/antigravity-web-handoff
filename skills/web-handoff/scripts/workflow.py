#!/usr/bin/env python3
"""Dispatch and collect scoped iOS research jobs using the authenticated user's accounts."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import google_workspace as google

HERE = Path(__file__).resolve().parent
PROVIDERS = ("gemini", "grok")


def local(action, repo, *args):
    result = subprocess.run([sys.executable, str(HERE / "handoff.py"), action,
                             "--repo", str(repo), *args], capture_output=True, text=True)
    if result.returncode:
        raise ValueError((result.stderr or result.stdout).strip() or "Local job command failed.")
    return json.loads(result.stdout)


def webhook(*args):
    return subprocess.run([sys.executable, str(HERE / "grok_webhook.py"), *args],
                          capture_output=True, text=True)


def record(repo, job_id, provider, claim, outcome, receipt):
    local("record", repo, "--job-id", job_id, "--provider", provider,
          "--claim-id", claim, "--outcome", outcome, "--receipt", receipt)


def dispatch(args):
    job = local("status", args.repo, "--job-id", args.job_id)
    cfg = google.load_config()
    routes = {p: (cfg["grok_mode"] if p == "grok" else "email") for p in args.providers}
    eligible = [p for p in routes if job["providers"][p]["result"]["status"] == "missing"
                and (job["providers"][p]["submission"]["status"] == "pending" or
                     (args.retry_rejected and job["providers"][p]["submission"]["status"] == "rejected"))]
    if args.dry_run:
        return {"dry_run": True, "job_id": args.job_id, "inbox": cfg["inbox"], "routes": routes,
                "eligible": eligible, "report_titles": [google.report_name(job, p) for p in routes]}
    if not eligible:
        return job
    errors = []
    for route in ("email", "webhook"):
        batch = [p for p in eligible if routes[p] == route]
        if not batch:
            continue
        # Authenticate and validate the transport before claiming a remote delivery.
        token = None
        if route == "email":
            try:
                token = google.access_token(cfg)
            except google.WorkspaceError as exc:
                errors.append(str(exc))
                continue
        elif webhook("--check").returncode:
            errors.append("Grok webhook is not configured. Set IOS_HANDOFF_GROK_URL and IOS_HANDOFF_GROK_SECRET.")
            continue
        claims = {}
        for provider in batch:
            flags = ["--retry-rejected"] if args.retry_rejected else []
            c = local("claim", args.repo, "--job-id", args.job_id, "--provider", provider, *flags)
            if c["claimed"]:
                claims[provider] = c["claim_id"]
        if not claims:
            continue
        outcome = "submitted"
        if route == "email":
            try:
                receipt = google.send_brief(token, cfg, job, claims)
            except (google.WorkspaceError, ValueError, KeyError, OSError) as exc:
                outcome = "rejected" if getattr(exc, "status", None) in (400, 401, 403, 404, 413, 429) else "ambiguous"
                receipt = str(exc) if isinstance(exc, google.WorkspaceError) else "Google response lacked a usable send receipt. Check Gmail Sent."
        else:
            payload = {key: job[key] for key in ("job_id", "issue_url", "base_sha", "question")}
            payload["deliverable"] = google.report_instructions(job, "grok", cfg["folder_id"])
            with tempfile.NamedTemporaryFile(mode="w", suffix=".json") as handle:
                json.dump(payload, handle)
                handle.flush()
                result = webhook(handle.name)
            if result.returncode:
                outcome = "rejected" if result.returncode == 2 else "ambiguous"
                receipt = result.stderr.strip() or "Check Grok run history."
            else:
                receipt = result.stdout.strip() or "HTTP 202 accepted"
        for provider, claim in claims.items():
            record(args.repo, args.job_id, provider, claim, outcome, receipt)
        if outcome != "submitted":
            errors.append(f"{route}: {outcome}: {receipt}")
    status = local("status", args.repo, "--job-id", args.job_id)
    if errors:
        print(json.dumps(status, ensure_ascii=False))
        raise ValueError(" / ".join(errors))
    return status


def sync(args):
    job = local("status", args.repo, "--job-id", args.job_id)
    missing = [p for p in PROVIDERS if job["providers"][p]["result"]["status"] == "missing"]
    if not missing:
        return job
    cfg = google.load_config()
    token = google.access_token(cfg)
    errors = []
    for p in missing:
        try:
            report = google.read_report(token, cfg["folder_id"], google.report_name(job, p))
            if report is None:
                continue
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as handle:
                handle.write(report)
                handle.flush()
                job = local("collect", args.repo, "--job-id", args.job_id, "--provider", p, "--report", handle.name)
        except (google.WorkspaceError, ValueError) as exc:
            errors.append(f"{p}: {exc}")
    if errors:
        print(json.dumps(job, ensure_ascii=False))
        raise ValueError(" / ".join(errors))
    return job


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    setup = commands.add_parser("setup")
    setup.add_argument("--client-file", required=True)
    setup.add_argument("--inbox", required=True)
    setup.add_argument("--folder", required=True)
    setup.add_argument("--grok-mode", choices=["email", "webhook"], default="email")
    prep = commands.add_parser("prepare")
    prep.add_argument("--issue-url", required=True)
    group = prep.add_mutually_exclusive_group(required=True)
    group.add_argument("--brief")
    group.add_argument("--question")
    send = commands.add_parser("dispatch")
    send.add_argument("--providers", nargs="+", choices=PROVIDERS, default=list(PROVIDERS))
    send.add_argument("--dry-run", action="store_true")
    send.add_argument("--retry-rejected", action="store_true")
    collect = commands.add_parser("sync")
    status = commands.add_parser("status")
    doctor = commands.add_parser("doctor")
    for cmd in (prep, send, collect, status, doctor):
        cmd.add_argument("--repo", default=os.getcwd())
    for cmd in (send, collect, status):
        cmd.add_argument("--job-id", required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        params = ("--brief", args.brief) if args.brief else ("--question", args.question)
        return local("prepare", args.repo, "--issue-url", args.issue_url, *params)
    if args.action == "setup":
        return google.setup(args.client_file, args.inbox, args.folder, args.grok_mode)
    if args.action == "doctor":
        exists = google.config_path().is_file()
        mode = google.load_config()["grok_mode"] if exists else None
        return {"python": sys.version.split()[0], "git": bool(shutil.which("git")),
                "gh": bool(shutil.which("gh")), "google_config_present": exists,
                "connected_apps_settings_present": (google.config_path().parent / "tools.json").is_file(),
                "grok_mode": mode, "webhook_config_valid": webhook("--check").returncode == 0 if mode == "webhook" else None,
                "repo": local("doctor", args.repo)}
    if args.action == "dispatch":
        return dispatch(args)
    if args.action == "sync":
        return sync(args)
    return local("status", args.repo, "--job-id", args.job_id)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, google.WorkspaceError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
