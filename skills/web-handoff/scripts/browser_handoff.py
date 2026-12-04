#!/usr/bin/env python3
"""Plan, send, and record browser handoffs locally."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

import handoff


BROWSERS = ("safari", "chrome", "antigravity")
ORIGINS = {
    "gemini": "https://gemini.google.com",
    "chatgpt": "https://chatgpt.com",
    "grok": "https://grok.com",
}
TARGETS = tuple(f"{browser}/{service}" for browser in BROWSERS for service in ORIGINS)
NATIVE_TARGETS = ("safari/gemini", "safari/chatgpt", "chrome/gemini", "chrome/chatgpt")
NATIVE_SOURCE = Path(__file__).resolve().with_name("macos_browser.swift")
NATIVE_CACHE = Path.home() / "Library" / "Caches" / "antigravity-web-handoff"
WEB_JOB_ID = re.compile(r"web-[a-f0-9]{24}")


@contextmanager
def locked_state(path):
    fd = os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield path


@contextmanager
def locked_bindings(repo):
    directory = repo.jobs.parent
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with locked_state(directory / "browser-bindings.json") as path:
        yield path


@contextmanager
def planned_job(repo, job_id, web_brief=None):
    if WEB_JOB_ID.fullmatch(job_id):
        directory = repo.jobs.parent / "browser-jobs" / job_id
        if web_brief is not None:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not directory.is_dir():
            raise handoff.HandoffError(f"Browser job {job_id} was not found in this repository")
        with locked_state(directory / "browser.json") as path:
            state = read_state(path, web_brief)
            if state is None:
                raise handoff.HandoffError(f"Browser job {job_id} has no saved plan")
            check_job_state(state, job_id)
            if web_brief is not None and any(state.get(key) != web_brief[key] for key in ("base_sha", "question")):
                raise handoff.HandoffError(f"Browser job ID collision for {job_id}")
            yield state, path, state
        return

    with handoff.locked_job(repo, job_id) as job_path:
        job = handoff.read_job(job_path)
        path = job_path.with_name("browser.json")
        state = read_state(path, {"schema_version": 1, "job_id": job_id, "targets": {}})
        check_job_state(state, job_id)
        yield job, path, state


def read_state(path, initial):
    if not path.exists():
        return initial
    state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or state.get("schema_version") != 1:
        raise handoff.HandoffError(f"Invalid saved browser state in {path.name}")
    return state


def check_job_state(state, job_id):
    if state.get("job_id") != job_id or not isinstance(state.get("targets"), dict):
        raise handoff.HandoffError(f"Invalid browser state for {job_id}")


def read_bindings(path):
    state = read_state(path, {"schema_version": 1, "bindings": {}})
    if not isinstance(state.get("bindings"), dict):
        raise handoff.HandoffError("Invalid saved browser bindings")
    return state


def target_details(target, identity):
    browser, service = target.split("/")
    return {"browser": browser, "service": service, "origin": ORIGINS[service], "identity": identity}


def target_view(job, target, slot):
    prompt = f"Job ID: {job['job_id']}\nTarget: {target}\n\n{job['question']}\n"
    return {**slot, "prompt": prompt}


def job_view(job, state):
    return {
        "job_id": job["job_id"],
        "base_sha": job["base_sha"],
        "targets": {name: target_view(job, name, slot) for name, slot in state["targets"].items()},
    }


def selected_target(state, target):
    try:
        return state["targets"][target]
    except KeyError:
        raise handoff.HandoffError(f"Plan target {target} for this job first") from None


def bind(repo, args):
    identity = args.identity.strip()
    if not identity or not identity.isprintable():
        raise handoff.HandoffError("Provide a visible identity label on one line")
    with locked_bindings(repo) as path:
        state = read_bindings(path)
        if state["bindings"].get(args.target) != identity:
            state["bindings"][args.target] = identity
            handoff.save_job(path, state)
    return {"target": args.target, **target_details(args.target, identity)}


def add_targets(repo, path, state, selected, current_accounts):
    targets = state["targets"]
    unplanned = [target for target in selected if target not in targets]
    if not unplanned:
        return
    with locked_bindings(repo) as bindings_path:
        bindings = read_bindings(bindings_path)["bindings"]
        missing = [target for target in unplanned if target not in bindings]
        if missing and not current_accounts:
            raise handoff.HandoffError("Bind identity labels for: " + ", ".join(missing))
        for target in unplanned:
            identity = None if current_accounts else bindings[target]
            targets[target] = {**target_details(target, identity), "status": "pending"}
        handoff.save_job(path, state)


def save_plan(repo, job_id, selected, web_brief=None, current_accounts=False):
    requested = list(dict.fromkeys(selected))
    with planned_job(repo, job_id, web_brief) as (job, path, state):
        add_targets(repo, path, state, requested, current_accounts)
        return {**job_view(job, state), "requested_targets": requested}


def start(repo, args, current_accounts=False):
    question = args.question if args.brief is None else args.brief.read_text(encoding="utf-8-sig")
    question = question.replace("\r\n", "\n").strip()
    if not question:
        raise handoff.HandoffError("Provide a nonempty question or brief")
    base_sha = repo.head()
    material = json.dumps([base_sha, question], ensure_ascii=False).encode("utf-8")
    job_id = "web-" + hashlib.sha256(material).hexdigest()[:24]
    web_brief = {
        "schema_version": 1,
        "job_id": job_id,
        "base_sha": base_sha,
        "question": question,
        "created_at": handoff.timestamp(),
        "targets": {},
    }
    return save_plan(repo, job_id, args.target, web_brief, current_accounts)


def plan(repo, args):
    return save_plan(repo, args.job_id, args.target)


def status(repo, args):
    with planned_job(repo, args.job_id) as (job, _path, state):
        return job_view(job, state)


def claim(repo, args):
    with planned_job(repo, args.job_id) as (job, path, state):
        slot = selected_target(state, args.target)
        if slot["status"] not in ("pending", "not-sent"):
            return {
                **target_view(job, args.target, slot),
                "job_id": args.job_id,
                "target": args.target,
                "claimed": False,
                "claim_id": None,
            }

        claim_id = uuid.uuid4().hex
        slot = {
            **{key: slot[key] for key in ("browser", "service", "origin", "identity")},
            "status": "claimed",
            "claim_id": claim_id,
            "attempt": slot.get("attempt", 0) + 1,
            "claimed_at": handoff.timestamp(),
        }
        state["targets"][args.target] = slot
        handoff.save_job(path, state)
        return {**target_view(job, args.target, slot), "job_id": args.job_id, "target": args.target, "claimed": True}


def record(repo, args):
    receipt = args.receipt.strip()
    if not receipt:
        raise handoff.HandoffError("Provide evidence or a recovery note in --receipt")
    with planned_job(repo, args.job_id) as (job, path, state):
        slot = selected_target(state, args.target)
        if args.claim_id != slot.get("claim_id"):
            raise handoff.HandoffError("The claim ID does not match the target's active handoff")
        if slot["status"] == args.outcome and slot.get("receipt") == receipt:
            return job_view(job, state)
        if slot["status"] not in ("claimed", "uncertain"):
            raise handoff.HandoffError(f"Cannot change a {slot['status']} handoff")

        slot.update(status=args.outcome, receipt=receipt, recorded_at=handoff.timestamp())
        handoff.save_job(path, state)
        return job_view(job, state)


def copy(repo, args):
    with planned_job(repo, args.job_id) as (job, _path, state):
        slot = selected_target(state, args.target)
        view = target_view(job, args.target, slot)
    result = subprocess.run(
        ["pbcopy"], input=view["prompt"], encoding="utf-8", capture_output=True, check=False
    )
    if result.returncode:
        raise handoff.HandoffError("pbcopy could not copy the browser handoff")
    return {"job_id": args.job_id, "target": args.target, "copied": True,
            "identity": view["identity"], "origin": view["origin"], "status": view["status"]}


@contextmanager
def native_ui_lock():
    # Both browsers share one macOS foreground, including across unrelated repositories.
    NATIVE_CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(NATIVE_CACHE / "foreground.lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield lock.fileno()


def invoke_native(request, lock_fd=None):
    if sys.platform != "darwin":
        raise OSError("External Safari and Chrome handoff requires a macOS host.")
    if not NATIVE_SOURCE.is_file():
        raise OSError("macOS browser helper is missing. Reinstall Web Handoff.")
    if not Path("/usr/bin/swift").is_file():
        raise OSError("Swift is unavailable. Install Xcode Command Line Tools on this Mac.")
    return subprocess.run(
        ["/usr/bin/swift", str(NATIVE_SOURCE)], input=json.dumps(request, ensure_ascii=False),
        encoding="utf-8", errors="replace", capture_output=True, timeout=150,
        # Keep the foreground lock held in the helper if this dispatcher is interrupted.
        pass_fds=(lock_fd,) if lock_fd is not None else (),
    )


def doctor(request_permission=False):
    try:
        process = invoke_native({"action": "request-permission" if request_permission else "doctor"})
        result = json.loads(process.stdout)
    except OSError as error:
        return {"ready": False, "outcome": "not-sent", "detail": str(error)}
    except subprocess.TimeoutExpired:
        return {"ready": False, "outcome": "not-sent", "detail": "The macOS browser preflight timed out."}
    except ValueError:
        result = None
    if not isinstance(result, dict) or result.get("outcome") not in ("ready", "not-sent"):
        return {"ready": False, "outcome": "not-sent",
                "detail": "Swift returned no valid preflight. Verify Xcode Command Line Tools and reinstall Web Handoff."}
    return {**result, "ready": process.returncode == 0 and result["outcome"] == "ready"}


def native_send(slot, lock_fd):
    request = {
        "action": "send",
        "target": slot["target"],
        "expected_identity": slot["identity"],
        "job_id": slot["job_id"],
        "prompt": slot["prompt"],
    }
    try:
        process = invoke_native(request, lock_fd)
    except OSError as error:
        return "not-sent", str(error)
    except subprocess.TimeoutExpired:
        return "uncertain", "Native browser helper timed out. Check the target chat before retrying."
    try:
        result = json.loads(process.stdout)
    except ValueError:
        result = None
    if not isinstance(result, dict) or result.get("target") != slot["target"]:
        return "uncertain", "No matching bridge receipt. Check the target chat before retrying."
    outcome = result.get("outcome")
    receipt = result.get("receipt") or result.get("detail")
    if outcome not in ("sent", "not-sent", "uncertain") or not isinstance(receipt, str) or not receipt.strip():
        return "uncertain", "Incomplete bridge receipt. Check the target chat before retrying."
    if outcome == "sent":
        if process.returncode or not result.get("receipt") or (slot["identity"] and result.get("identity") != slot["identity"]):
            return "uncertain", "Bridge confirmation could not be matched. Check the target chat before retrying."
    return outcome, receipt


def default_targets(targets=None, clear=False):
    """User-chosen destinations for a question that does not name any recipients."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = config / "web-handoff" / "browser-targets.json"
    if clear:
        path.unlink(missing_ok=True)
        return []
    if targets is not None:
        selected = list(dict.fromkeys(targets))
        if not selected or any(item not in NATIVE_TARGETS for item in selected):
            raise handoff.HandoffError("Select at least one supported external browser target.")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handoff.save_job(path, {"current_account_targets": selected})
        return selected
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    selected = data.get("current_account_targets") if isinstance(data, dict) else None
    if not isinstance(selected, list) or any(item not in NATIVE_TARGETS for item in selected):
        raise handoff.HandoffError("Invalid browser defaults. Set the destinations again.")
    return list(dict.fromkeys(selected))


def send(repo, args):
    if not args.target:
        if args.job_id:
            raise handoff.HandoffError("Name the target(s) to resume for this job.")
        args.target = default_targets()
        if not args.target:
            raise handoff.HandoffError("Name the browser targets or configure defaults first.")
        args.current_accounts = True
    if args.job_id:
        planned = save_plan(repo, args.job_id, args.target, current_accounts=args.current_accounts)
    else:
        planned = start(repo, args, current_accounts=args.current_accounts)
    job_id = planned["job_id"]
    requested = planned["requested_targets"]
    if not args.current_accounts and any(planned["targets"][target]["identity"] is None for target in requested):
        raise handoff.HandoffError("This plan uses current signed-in accounts. Specify --current-accounts to send.")
    outcomes = {}
    for target in requested:
        job_target = argparse.Namespace(job_id=job_id, target=target)
        with native_ui_lock() as lock_fd:
            slot = claim(repo, job_target)
            if slot["claimed"]:
                outcome, receipt = native_send(slot, lock_fd)
                record(repo, argparse.Namespace(job_id=job_id, target=target, claim_id=slot["claim_id"],
                                                outcome=outcome, receipt=receipt))
            else:
                outcome = slot["status"]
                receipt = slot.get("receipt", "Another attempt holds this claim. Check the target chat before retrying.")
        outcomes[target] = {"status": outcome, "receipt": receipt, "attempt": slot["attempt"]}
    return {"job_id": job_id, "targets": outcomes, "all_sent": all(item["status"] == "sent" for item in outcomes.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("doctor", help="Check native browser permissions without opening a page or sending a question")
    check.add_argument("--request-permission", action="store_true", help="Ask macOS to show its Accessibility consent prompt")
    defaults = commands.add_parser("defaults", help="Show or change default destinations for questions on this Mac")
    change = defaults.add_mutually_exclusive_group()
    change.add_argument("--target", choices=NATIVE_TARGETS, action="append", help="Save the full set of default destinations")
    change.add_argument("--clear", action="store_true", help="Clear saved browser defaults")
    descriptions = (
        ("bind", bind, "Save an expected account label for a browser and service"),
        ("start", start, "Create or resume a browser-only brief without a GitHub issue"),
        ("plan", plan, "Attach one or more bound targets to an existing job"),
        ("status", status, "Show all browser handoffs for an existing job"),
        ("claim", claim, "Reserve the next dispatch attempt for a planned target"),
        ("record", record, "Record or reconcile the observed dispatch outcome"),
        ("copy", copy, "Copy a planned brief to the macOS clipboard"),
        ("send", send, "Send a question through the Mac’s external Chrome or Safari browser"),
    )
    for name, handler, description in descriptions:
        command = commands.add_parser(name, help=description)
        command.set_defaults(handler=handler)
        command.add_argument("--repo", type=Path, default=Path.cwd(), help="Git checkout or worktree")
        if name not in ("bind", "start", "send"):
            command.add_argument("--job-id", required=True)
        if name in ("start", "plan", "send"):
            choices = NATIVE_TARGETS if name == "send" else TARGETS
            command.add_argument("--target", choices=choices, action="append", required=name != "send")
        elif name != "status":
            command.add_argument("--target", choices=TARGETS, required=True)
        if name in ("start", "send"):
            brief = command.add_mutually_exclusive_group(required=True)
            brief.add_argument("--question")
            brief.add_argument("--brief", type=Path)
            if name == "send":
                brief.add_argument("--job-id", help="Resume this job with the specified destinations")
                command.add_argument("--current-accounts", action="store_true",
                                     help="Use the signed-in accounts visible in the selected browsers for new targets")
        if name == "bind":
            command.add_argument("--identity", required=True, help="Visible account label, without credentials")
        if name == "record":
            command.add_argument("--claim-id", required=True)
            command.add_argument("--outcome", choices=("sent", "uncertain", "not-sent"), required=True)
            command.add_argument("--receipt", required=True)

    args = parser.parse_args()
    try:
        if args.command == "defaults":
            print(json.dumps({"targets": default_targets(args.target, args.clear)}))
            return 0
        if args.command == "doctor":
            result = doctor(args.request_permission)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["ready"] else 1
        result = args.handler(handoff.Repository(args.repo), args)
        print(json.dumps(result, ensure_ascii=False))
        if args.command == "send" and not result["all_sent"]:
            return 1
    except (handoff.HandoffError, OSError, ValueError) as error:
        print(f"web-handoff browser: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
