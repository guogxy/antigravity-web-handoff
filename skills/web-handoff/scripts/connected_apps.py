#!/usr/bin/env python3
"""Prepare local handoffs for an agent using its connected Gmail and Drive tools."""

import argparse
from email.errors import HeaderParseError
from email.headerregistry import Address
import json
from pathlib import Path
import re
import sys

import google_workspace as google
import handoff


MODE = "connected_apps"


def settings_path():
    return google.config_path().with_name("tools.json")


def settings_values(inbox, folder):
    try:
        address = Address(addr_spec=inbox)
    except (ValueError, TypeError, HeaderParseError):
        raise ValueError("Provide one recipient email address.") from None
    if not address.username or not address.domain or str(address) != inbox:
        raise ValueError("Provide one recipient email address.")
    return {"mode": MODE, "inbox": inbox, "folder_id": google.read_folder_id(folder)}


def setup(inbox, folder):
    config = settings_values(inbox, folder)
    path = settings_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handoff.atomic_write(path, json.dumps(config, indent=2) + "\n")
    return config


def settings():
    try:
        config = json.loads(settings_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError("Run connected_apps.py setup first to configure the inbox and Drive folder.") from None
    if not isinstance(config, dict) or config.get("mode") != MODE:
        raise ValueError("Run connected_apps.py setup to repair the local settings.")
    return settings_values(config["inbox"], config["folder_id"])


def preview(config, job, providers, claims):
    result = {
        "job_id": job["job_id"],
        "folder_id": config["folder_id"],
        "subject": None,
        "to": None,
        "body": None,
        "report_titles": [],
        "claims": claims,
    }
    if providers:
        message = google.compose_brief(config, job, providers)
        result.update(subject=str(message["Subject"]), to=str(message["To"]), body=message.get_content(),
                      report_titles=[google.report_name(job, provider) for provider in providers])
    return result


def plan_or_reserve(repo, args):
    config = settings()
    job = handoff.status(repo, args)
    providers = []
    for name in dict.fromkeys(args.providers):
        provider = job["providers"][name]
        submission = provider["submission"]["status"]
        can_send = submission == "pending" or (submission == "rejected" and args.retry_rejected)
        if can_send and provider["result"]["status"] == "missing":
            providers.append(name)

    email = preview(config, job, providers, {})
    if args.action == "plan" or not providers:
        return email

    claims = {}
    for name in providers:
        claim = handoff.claim(repo, argparse.Namespace(job_id=args.job_id, provider=name,
                                                       retry_rejected=args.retry_rejected))
        if claim["claimed"]:
            claims[name] = claim["claim_id"]
    if list(claims) == providers:
        email["claims"] = claims
        return email
    return preview(config, job, list(claims), claims)


def finish(repo, args):
    try:
        record = json.loads(args.claim_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("Provide a readable JSON reservation file from connected_apps.py reserve.") from None
    if not isinstance(record, dict) or record.get("job_id") != args.job_id:
        raise ValueError("The reservation file does not match the requested job ID.")

    claims = record.get("claims")
    if not isinstance(claims, dict) or not claims or not all(
        provider in handoff.PROVIDERS and isinstance(claim, str) and re.fullmatch(r"[0-9a-f]{32}", claim)
        for provider, claim in claims.items()
    ):
        raise ValueError("The reservation file does not contain valid provider claims.")

    receipt = (args.receipt or "").strip() or None
    if args.outcome == "submitted" and receipt is None:
        raise ValueError("Provide a Gmail message ID as the submission receipt.")

    job = handoff.status(repo, args)
    # Validate every claim before recording outcomes so a malformed file cannot partially finish a job.
    for provider, claim_id in claims.items():
        submission = job["providers"][provider]["submission"]
        already_recorded = submission["status"] == args.outcome and submission.get("receipt") == receipt
        if submission.get("claim_id") != claim_id or (
            not already_recorded and submission["status"] not in ("claimed", "ambiguous")
        ):
            raise ValueError(f"The reservation no longer matches the active {provider} claim.")

    for provider, claim_id in claims.items():
        job = handoff.record(repo, argparse.Namespace(job_id=args.job_id, provider=provider, claim_id=claim_id,
                                                      outcome=args.outcome, receipt=receipt))
    return job


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    configure = commands.add_parser("setup", help="Save a destination inbox and report folder locally.")
    configure.add_argument("--inbox", required=True)
    configure.add_argument("--folder", required=True)
    commands.add_parser("settings", help="List the saved routing settings.")
    for name in ("plan", "reserve", "finish"):
        command = commands.add_parser(name)
        command.add_argument("--repo", type=Path, default=Path.cwd())
        command.add_argument("--job-id", required=True)
        if name == "finish":
            command.add_argument("--claim-file", type=Path, required=True)
            command.add_argument("--outcome", choices=("submitted", "ambiguous", "rejected"), required=True)
            command.add_argument("--receipt")
        else:
            command.add_argument("--providers", nargs="+", choices=handoff.PROVIDERS, default=handoff.PROVIDERS)
            command.add_argument("--retry-rejected", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.action == "setup":
            result = setup(args.inbox, args.folder)
        elif args.action == "settings":
            result = settings()
        else:
            repo = handoff.Repository(args.repo)
            action = finish if args.action == "finish" else plan_or_reserve
            result = action(repo, args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (handoff.HandoffError, OSError, ValueError, KeyError, TypeError) as error:
        print(f"web-handoff: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
