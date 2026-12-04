#!/usr/bin/env python3
"""Plan, send, collect, follow up, and verify browser handoffs locally (with background Chrome 1-8 Tab Groups)."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

import chrome_bridge
import handoff


BROWSERS = ("safari", "chrome", "antigravity")
ORIGINS = {
    "gemini": "https://gemini.google.com",
    "chatgpt": "https://chatgpt.com",
    "grok": "https://grok.com",
}
GROUP_NUMBERS = chrome_bridge.GROUP_NUMBERS
BASE_TARGETS = tuple(f"{browser}/{service}" for browser in BROWSERS for service in ORIGINS)
CHROME_GROUP_TARGETS = tuple(f"chrome/{group}/{service}" for group in GROUP_NUMBERS for service in ORIGINS)
TARGETS = (*BASE_TARGETS, *CHROME_GROUP_TARGETS)
NATIVE_TARGETS = ("safari/gemini", "safari/chatgpt", "chrome/gemini", "chrome/chatgpt")
SEND_TARGETS = (*NATIVE_TARGETS, *CHROME_GROUP_TARGETS)
DEFAULT_CHROME_GROUPS = {"gemini": "1", "chatgpt": "2", "grok": "3"}
NATIVE_SOURCE = Path(__file__).resolve().with_name("macos_browser.swift")
NATIVE_CACHE = Path.home() / "Library" / "Caches" / "antigravity-web-handoff"
WEB_JOB_ID = re.compile(r"web-[a-f0-9]{24}")
GROUP_SHORTHAND = re.compile(r"^(?:chrome/)?(?:group[-_]?|g)?([1-8])/(gemini|chatgpt|grok)$", re.IGNORECASE)
FENCE_PATTERN = re.compile(r"^[ \t]*(`{3,}|~{3,})([^\n]*)\n(.*?)\n[ \t]*\1[ \t]*$", re.MULTILINE | re.DOTALL)
PATH_COMMENT_PATTERN = re.compile(r"^(?://|#|--|/\*+|<!--)\s*(?:[Ff]ile|[Pp]ath)\s*:\s*([^\s*>-]+)")
DIFF_TARGET_PATTERN = re.compile(r"^\+\+\+\s+(?:b/)?([^\t\n]+)", re.MULTILINE)
PRESERVED_SLOT_KEYS = (
    "browser",
    "group",
    "service",
    "origin",
    "identity",
    "subtask",
    "chat_url",
    "tab_id",
    "transport",
    "rounds",
    "latest_round",
    "replies",
    "latest_reply",
)
LANG_EXTENSIONS = {
    "swift": ".swift",
    "python": ".py",
    "py": ".py",
    "diff": ".patch",
    "patch": ".patch",
    "json": ".json",
    "yaml": ".yml",
    "yml": ".yml",
    "sh": ".sh",
    "bash": ".sh",
    "zsh": ".zsh",
    "js": ".js",
    "javascript": ".js",
    "ts": ".ts",
    "typescript": ".ts",
    "html": ".html",
    "css": ".css",
    "md": ".md",
    "markdown": ".md",
    "objc": ".m",
    "objective-c": ".m",
    "c": ".c",
    "cpp": ".cpp",
}


def normalize_target(raw):
    text = str(raw or "").strip()
    match = GROUP_SHORTHAND.fullmatch(text)
    if match:
        group, service = match.groups()
        return f"chrome/{group}/{service.lower()}"
    return text.lower()


def parse_target_choice(allowed):
    allowed_set = set(allowed)

    def _parse(value):
        norm = normalize_target(value)
        if norm not in allowed_set:
            raise argparse.ArgumentTypeError(f"invalid target '{value}'")
        return norm

    return _parse


def parse_target_parts(target):
    parts = target.split("/")
    if len(parts) == 3 and parts[0] == "chrome" and parts[1] in GROUP_NUMBERS and parts[2] in ORIGINS:
        return parts[0], parts[1], parts[2]
    if len(parts) == 2 and parts[0] in BROWSERS and parts[1] in ORIGINS:
        return parts[0], None, parts[1]
    raise handoff.HandoffError(f"Unsupported browser target: {target}")


def is_chrome_group_target(target):
    return target in CHROME_GROUP_TARGETS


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


def job_directory(repo, job_id):
    if WEB_JOB_ID.fullmatch(job_id):
        return repo.jobs.parent / "browser-jobs" / job_id
    if handoff.JOB_ID_PATTERN.fullmatch(job_id):
        return repo.jobs / job_id
    raise handoff.HandoffError(f"Invalid job ID: {job_id}")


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


def target_slug(target):
    return target.replace("/", "-")


def target_details(target, identity):
    browser, group, service = parse_target_parts(target)
    info = {"browser": browser, "service": service, "origin": ORIGINS[service], "identity": identity}
    if group is not None:
        info["group"] = group
    return info


DEFAULT_MAX_CONTEXT_CHARS = 16000
CONCISE_CONTRACT = (
    "Output format: skip greetings and filler; answer concisely with bullet findings "
    "and complete fenced code or unified diff blocks."
)
LINE_RANGE_SUFFIX = re.compile(r"^(.*):([1-9][0-9]*)(?:-([1-9][0-9]*))?$")


def slice_repo_file(root, raw_spec, remaining_chars):
    spec = raw_spec.strip()
    start_line = None
    end_line = None
    match = LINE_RANGE_SUFFIX.fullmatch(spec)
    rel = spec
    if match and not (root / spec).is_file():
        rel = match.group(1)
        start_line = int(match.group(2))
        end_line = int(match.group(3)) if match.group(3) else start_line
        if end_line < start_line:
            raise handoff.HandoffError(f"Invalid line range in context file: {spec}")

    candidate = (root / rel).resolve()
    try:
        clean_rel = str(candidate.relative_to(root))
    except ValueError:
        raise handoff.HandoffError(f"Context file must stay inside repository: {rel}") from None
    if not candidate.is_file():
        raise handoff.HandoffError(f"Context file not found: {clean_rel}")

    raw_text = candidate.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    label = clean_rel
    if start_line is not None:
        lines = raw_text.splitlines()
        selected = lines[start_line - 1 : end_line]
        body = "\n".join(selected)
        label = f"{clean_rel}:{start_line}-{end_line}"
    else:
        body = raw_text

    if remaining_chars is not None and len(body) > remaining_chars:
        if remaining_chars <= 80:
            body = ""
        else:
            body = body[: remaining_chars - 32].rstrip() + "\n... [truncated to context budget]"
    return label, body


def allocate_free_groups(count):
    preferred = list(GROUP_NUMBERS)
    try:
        st = chrome_bridge.bridge_status()
        groups = st.get("groups") or {}
        if st.get("connected") and groups:
            def score(g):
                info = groups.get(g) or {}
                last_status = (info.get("last_task") or {}).get("status")
                if last_status in ("sending", "generating"):
                    return (3, int(g))
                if not info.get("exists"):
                    return (0, int(g))
                if last_status in (None, "collected", "not-sent"):
                    return (1, int(g))
                return (2, int(g))
            preferred = sorted(GROUP_NUMBERS, key=score)
    except OSError:
        pass
    return preferred[:count]


def normalize_subtask_entry(repo, target, entry, default_concise=True):
    norm_target = normalize_target(target)
    if norm_target not in TARGETS:
        raise handoff.HandoffError(f"Unsupported browser target in subtask: {target}")
    if isinstance(entry, str):
        question = entry.replace("\r\n", "\n").strip()
        if not question:
            raise handoff.HandoffError(f"Subtask for {norm_target} must have a nonempty question")
        res = {"question": question}
        if default_concise:
            res["concise"] = True
        return norm_target, res
    if not isinstance(entry, dict):
        raise handoff.HandoffError(f"Subtask for {norm_target} must be a string or object")
    question = str(entry.get("question", "")).replace("\r\n", "\n").strip()
    if not question:
        raise handoff.HandoffError(f"Subtask for {norm_target} must include a nonempty 'question'")
    normalized = {"question": question}
    if entry.get("concise", default_concise):
        normalized["concise"] = True
    for key in ("role", "acceptance"):
        val = entry.get(key)
        if val is not None:
            text = str(val).replace("\r\n", "\n").strip()
            if text:
                normalized[key] = text

    budget = int(entry.get("max_context_chars") or DEFAULT_MAX_CONTEXT_CHARS)
    remaining = max(500, budget)
    excerpts = {}
    validated = []

    files = entry.get("context_files")
    if files is not None:
        if not isinstance(files, list) or any(not isinstance(item, str) or not item.strip() for item in files):
            raise handoff.HandoffError(f"context_files for {norm_target} must be a list of relative paths")
        root = repo.root.resolve()
        # Default to inlining sliced files locally so Antigravity spends 0 tokens reading source bodies.
        inline = bool(entry.get("inline_files", True))
        for raw_rel in files:
            label, content = slice_repo_file(root, raw_rel, remaining if inline else None)
            validated.append(label)
            if inline and content:
                excerpts[label] = content
                remaining = max(0, remaining - len(content))

    if entry.get("include_git_diff") and remaining > 120:
        diff_proc = subprocess.run(
            ["git", "-C", str(repo.root), "diff", "HEAD"],
            text=True,
            capture_output=True,
            check=False,
        )
        diff_text = (diff_proc.stdout or "").replace("\r\n", "\n").strip()
        if diff_text:
            if len(diff_text) > remaining:
                diff_text = diff_text[: remaining - 32].rstrip() + "\n... [diff truncated]"
            excerpts["git diff HEAD"] = diff_text

    if validated:
        normalized["context_files"] = validated
    if excerpts:
        normalized["excerpts"] = excerpts
    return norm_target, normalized


def parse_subtasks(repo, args):
    subtasks = {}
    overall_question = None
    tasks_file = getattr(args, "tasks_file", None)
    if tasks_file is not None:
        data = json.loads(Path(tasks_file).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise handoff.HandoffError("Tasks file must contain a JSON object")
        if isinstance(data.get("question"), str) and data["question"].strip():
            overall_question = data["question"].replace("\r\n", "\n").strip()
        default_concise = bool(data.get("concise", True))
        shared_files = data.get("shared_context_files") if isinstance(data.get("shared_context_files"), list) else None

        raw_map = data.get("subtasks") or data.get("tasks")
        auto_list = data.get("auto_subtasks")
        if isinstance(auto_list, list) and auto_list:
            if len(auto_list) > 8:
                raise handoff.HandoffError("auto_subtasks supports at most 8 parallel Chrome Tab Groups (1-8).")
            chosen_groups = allocate_free_groups(len(auto_list))
            raw_map = dict(raw_map or {})
            for idx, item in enumerate(auto_list):
                if not isinstance(item, dict):
                    raise handoff.HandoffError("Each entry in auto_subtasks must be an object.")
                svc = str(item.get("service") or "gemini").lower()
                if svc not in ORIGINS:
                    raise handoff.HandoffError(f"Unsupported service in auto_subtasks: {svc}")
                grp = str(item.get("group") or chosen_groups[idx])
                raw_map[f"chrome/{grp}/{svc}"] = item

        if not isinstance(raw_map, dict) or not raw_map:
            raise handoff.HandoffError("Tasks file must provide a nonempty 'subtasks' or 'auto_subtasks' definition")
        for target, spec in raw_map.items():
            if isinstance(spec, dict) and shared_files:
                merged = dict(spec)
                merged["context_files"] = list(dict.fromkeys([*shared_files, *(spec.get("context_files") or [])]))
                spec = merged
            norm_target, normalized_spec = normalize_subtask_entry(repo, target, spec, default_concise=default_concise)
            subtasks[norm_target] = normalized_spec

    cli_subtasks = getattr(args, "subtask", None) or []
    for item in cli_subtasks:
        if "=" not in item:
            raise handoff.HandoffError("Use TARGET=QUESTION format for --subtask, e.g. chrome/1/gemini=...")
        target, text = item.split("=", 1)
        norm_target, normalized_spec = normalize_subtask_entry(repo, target, text, default_concise=True)
        subtasks[norm_target] = normalized_spec

    return overall_question, subtasks


def render_subtask_body(subtask):
    parts = []
    if subtask.get("role"):
        parts.append(f"Role: {subtask['role']}")
    parts.append(subtask["question"])
    if subtask.get("context_files"):
        paths = ", ".join(subtask["context_files"])
        parts.append(f"Context Files: {paths}")
    if subtask.get("excerpts"):
        blocks = [f"File: {path}\n```\n{body.rstrip()}\n```" for path, body in subtask["excerpts"].items()]
        parts.append("\n\n".join(blocks))
    if subtask.get("acceptance"):
        parts.append(f"Acceptance Criteria:\n{subtask['acceptance']}")
    if subtask.get("concise"):
        parts.append(CONCISE_CONTRACT)
    return "\n\n".join(parts)


def format_prompt(job, target, slot, round_num=1, followup_question=None):
    if round_num >= 2:
        if not followup_question:
            raise handoff.HandoffError("Follow-up prompt requires a nonempty question")
        return f"Job ID: {job['job_id']}\nTarget: {target}\nRound: {round_num}\n\n{followup_question}\n"
    body = render_subtask_body(slot["subtask"]) if isinstance(slot.get("subtask"), dict) else job["question"]
    return f"Job ID: {job['job_id']}\nTarget: {target}\n\n{body}\n"


def target_view(job, target, slot):
    prompt = format_prompt(job, target, slot, round_num=1)
    return {**slot, "prompt": prompt}


def job_view(job, state):
    view = {
        "job_id": job["job_id"],
        "base_sha": job["base_sha"],
        "targets": {name: target_view(job, name, slot) for name, slot in state["targets"].items()},
    }
    if state.get("verifications"):
        view["verifications"] = state["verifications"]
    return view


def selected_target(state, target):
    norm_target = normalize_target(target)
    try:
        return state["targets"][norm_target]
    except KeyError:
        raise handoff.HandoffError(f"Plan target {norm_target} for this job first") from None


def bind(repo, args):
    target = normalize_target(args.target)
    identity = args.identity.strip()
    if not identity or not identity.isprintable():
        raise handoff.HandoffError("Provide a visible identity label on one line")
    with locked_bindings(repo) as path:
        state = read_bindings(path)
        if state["bindings"].get(target) != identity:
            state["bindings"][target] = identity
            handoff.save_job(path, state)
    return {"target": target, **target_details(target, identity)}


def add_targets(repo, path, state, selected, current_accounts, subtasks=None):
    subtasks = subtasks or {}
    targets = state["targets"]
    unplanned = [target for target in selected if target not in targets]
    changed = False

    if unplanned:
        with locked_bindings(repo) as bindings_path:
            bindings = read_bindings(bindings_path)["bindings"]
            missing = [target for target in unplanned if target not in bindings]
            if missing and not current_accounts:
                raise handoff.HandoffError("Bind identity labels for: " + ", ".join(missing))
            for target in unplanned:
                identity = None if current_accounts else bindings[target]
                entry = {**target_details(target, identity), "status": "pending"}
                if target in subtasks:
                    entry["subtask"] = subtasks[target]
                targets[target] = entry
            changed = True

    for target, spec in subtasks.items():
        if target in targets and targets[target].get("subtask") != spec:
            if targets[target]["status"] not in ("pending", "not-sent"):
                raise handoff.HandoffError(f"Cannot replace subtask on already-dispatched target {target}")
            targets[target]["subtask"] = spec
            changed = True

    if changed:
        handoff.save_job(path, state)


def save_plan(repo, job_id, selected, web_brief=None, current_accounts=False, subtasks=None):
    requested = list(dict.fromkeys(normalize_target(t) for t in selected))
    with planned_job(repo, job_id, web_brief) as (job, path, state):
        add_targets(repo, path, state, requested, current_accounts, subtasks=subtasks)
        return {**job_view(job, state), "requested_targets": requested}


def resolve_question_and_targets(repo, args, allow_empty_targets=False):
    file_question, subtasks = parse_subtasks(repo, args)
    brief_path = getattr(args, "brief", None)
    raw_question = getattr(args, "question", None)
    if brief_path is not None:
        question = Path(brief_path).read_text(encoding="utf-8-sig")
    elif raw_question is not None:
        question = raw_question
    elif file_question is not None:
        question = file_question
    elif subtasks:
        summaries = [f"{t}: {spec.get('role') or spec['question'].splitlines()[0]}" for t, spec in subtasks.items()]
        question = "Subtask handoff — " + "; ".join(summaries)
    else:
        question = ""
    question = question.replace("\r\n", "\n").strip()
    if not question:
        raise handoff.HandoffError("Provide a nonempty question, brief, or subtask specification")

    explicit_targets = [normalize_target(t) for t in (getattr(args, "target", None) or [])]
    combined_targets = list(dict.fromkeys([*explicit_targets, *subtasks.keys()]))
    if not combined_targets and not allow_empty_targets:
        raise handoff.HandoffError("Select at least one browser target")
    return question, combined_targets, subtasks


def start(repo, args, current_accounts=None):
    if current_accounts is None:
        current_accounts = bool(getattr(args, "current_accounts", False))
    question, targets, subtasks = resolve_question_and_targets(repo, args)
    base_sha = repo.head()
    if subtasks:
        material = json.dumps([base_sha, question, subtasks], ensure_ascii=False, sort_keys=True).encode("utf-8")
    else:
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
    return save_plan(repo, job_id, targets, web_brief, current_accounts, subtasks=subtasks)


def plan(repo, args):
    _, subtasks = parse_subtasks(repo, args)
    explicit = [normalize_target(t) for t in (getattr(args, "target", None) or [])]
    targets = list(dict.fromkeys([*explicit, *subtasks.keys()]))
    if not targets:
        raise handoff.HandoffError("Specify at least one --target or --subtask/--tasks-file")
    return save_plan(repo, args.job_id, targets, current_accounts=getattr(args, "current_accounts", False), subtasks=subtasks)


def status(repo, args):
    with planned_job(repo, args.job_id) as (job, _path, state):
        return job_view(job, state)


def preserved_slot_fields(slot):
    return {key: slot[key] for key in PRESERVED_SLOT_KEYS if key in slot}


def claim(repo, args):
    target = normalize_target(args.target)
    with planned_job(repo, args.job_id) as (job, path, state):
        slot = selected_target(state, target)
        if slot["status"] not in ("pending", "not-sent"):
            return {
                **target_view(job, target, slot),
                "job_id": args.job_id,
                "target": target,
                "claimed": False,
                "claim_id": None,
            }

        claim_id = uuid.uuid4().hex
        slot = {
            **preserved_slot_fields(slot),
            "status": "claimed",
            "claim_id": claim_id,
            "attempt": slot.get("attempt", 0) + 1,
            "claimed_at": handoff.timestamp(),
        }
        state["targets"][target] = slot
        handoff.save_job(path, state)
        return {**target_view(job, target, slot), "job_id": args.job_id, "target": target, "claimed": True}


def record(repo, args):
    target = normalize_target(args.target)
    receipt = args.receipt.strip()
    if not receipt:
        raise handoff.HandoffError("Provide evidence or a recovery note in --receipt")
    chat_url = getattr(args, "chat_url", None)
    tab_id = getattr(args, "tab_id", None)
    group = getattr(args, "group", None)
    transport = getattr(args, "transport", None)
    with planned_job(repo, args.job_id) as (job, path, state):
        slot = selected_target(state, target)
        if args.claim_id != slot.get("claim_id"):
            raise handoff.HandoffError("The claim ID does not match the target's active handoff")
        if slot["status"] == args.outcome and slot.get("receipt") == receipt:
            changed = False
            for k, v in (("chat_url", chat_url), ("tab_id", tab_id), ("group", group), ("transport", transport)):
                if v is not None and slot.get(k) != v:
                    slot[k] = v
                    changed = True
            if changed:
                handoff.save_job(path, state)
            return job_view(job, state)
        if slot["status"] not in ("claimed", "uncertain"):
            raise handoff.HandoffError(f"Cannot change a {slot['status']} handoff")

        slot.update(status=args.outcome, receipt=receipt, recorded_at=handoff.timestamp())
        if chat_url:
            slot["chat_url"] = chat_url
        if tab_id is not None:
            slot["tab_id"] = tab_id
        if group is not None:
            slot["group"] = group
        if transport is not None:
            slot["transport"] = transport
        handoff.save_job(path, state)
        return job_view(job, state)


def copy(repo, args):
    target = normalize_target(args.target)
    with planned_job(repo, args.job_id) as (job, _path, state):
        slot = selected_target(state, target)
        view = target_view(job, target, slot)
    result = subprocess.run(
        ["pbcopy"], input=view["prompt"], encoding="utf-8", capture_output=True, check=False
    )
    if result.returncode:
        raise handoff.HandoffError("pbcopy could not copy the browser handoff")
    return {"job_id": args.job_id, "target": target, "copied": True,
            "identity": view["identity"], "origin": view["origin"], "status": view["status"]}


@contextmanager
def native_ui_lock():
    # External Safari/Chrome AX operations share one macOS foreground and pasteboard across repositories.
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


def chrome_bridge_available():
    try:
        return bool(chrome_bridge.discover_sockets())
    except OSError:
        return False


def choose_transport(target, slot=None, requested="auto"):
    browser, group, _service = parse_target_parts(target)
    if group is not None:
        return "chrome-bg"
    if slot and slot.get("transport") == "chrome-bg":
        return "chrome-bg"
    if browser == "chrome":
        if requested == "chrome-bg":
            return "chrome-bg"
        if requested == "native-ax":
            return "native-ax"
        if chrome_bridge_available():
            return "chrome-bg"
    return "native-ax"


def chrome_bg_group(target, slot=None):
    _browser, group, service = parse_target_parts(target)
    if group is not None:
        return group
    if slot and slot.get("group"):
        return str(slot["group"])
    return DEFAULT_CHROME_GROUPS.get(service, "1")


def chrome_bg_send(slot):
    _browser, _group, service = parse_target_parts(slot["target"])
    group = chrome_bg_group(slot["target"], slot)
    payload = {
        "action": "send",
        "target": slot["target"],
        "group": group,
        "service": service,
        "expected_identity": slot["identity"],
        "job_id": slot["job_id"],
        "prompt": slot["prompt"],
        "collapse_group": slot.get("collapse_group", True),
    }
    try:
        result = chrome_bridge.request(payload, group=group, timeout=75.0)
    except (OSError, ValueError) as error:
        return "not-sent", str(error)
    if not isinstance(result, dict) or result.get("target") != slot["target"]:
        return "uncertain", "No matching Chrome background bridge receipt. Check Tab Group " + group + " before retrying."
    outcome = result.get("outcome")
    receipt = result.get("receipt") or result.get("detail")
    if outcome not in ("sent", "not-sent", "uncertain") or not isinstance(receipt, str) or not receipt.strip():
        return "uncertain", "Incomplete Chrome background receipt. Check Tab Group " + group + " before retrying."
    if outcome == "sent":
        if not result.get("receipt") or (slot["identity"] and result.get("identity") != slot["identity"]):
            return "uncertain", "Chrome background confirmation could not be matched."
    if isinstance(result.get("chat_url"), str) and result["chat_url"].strip():
        slot["_captured_chat_url"] = result["chat_url"].strip()
    if result.get("tab_id") is not None:
        slot["_captured_tab_id"] = result["tab_id"]
    slot["_captured_group"] = str(result.get("group") or group)
    slot["_captured_transport"] = "chrome-bg"
    return outcome, receipt


def chrome_bg_collect(slot):
    _browser, _group, service = parse_target_parts(slot["target"])
    group = chrome_bg_group(slot["target"], slot)
    payload = {
        "action": "collect",
        "target": slot["target"],
        "group": group,
        "service": service,
        "expected_identity": slot.get("identity"),
        "job_id": slot["job_id"],
        "round": slot["round"],
        "tab_id": slot.get("tab_id"),
        "chat_url": slot.get("chat_url"),
    }
    try:
        result = chrome_bridge.request(payload, group=group, timeout=45.0)
    except (OSError, ValueError) as error:
        return {"outcome": "error", "detail": str(error)}
    if not isinstance(result, dict) or result.get("target") != slot["target"]:
        return {"outcome": "error", "detail": "Invalid response from Chrome background bridge during collect."}
    outcome = result.get("outcome")
    if outcome == "collected":
        markdown = result.get("reply_markdown")
        if not isinstance(markdown, str) or not markdown.strip():
            return {"outcome": "generating", "detail": "Chrome bridge reported collected without nonempty Markdown."}
        if slot.get("identity") and result.get("identity") != slot["identity"]:
            return {"outcome": "error", "detail": "The active Chrome identity did not match the saved binding."}
        return {
            "outcome": "collected",
            "markdown": markdown.replace("\r\n", "\n").strip() + "\n",
            "format": result.get("reply_format") or "dom-markdown",
            "receipt": result.get("receipt") or result.get("detail") or "Collected reply from background Chrome tab.",
            "chat_url": result.get("chat_url") if isinstance(result.get("chat_url"), str) else None,
            "tab_id": result.get("tab_id"),
            "group": str(result.get("group") or group),
        }
    return {
        "outcome": outcome or "error",
        "detail": result.get("detail") or result.get("receipt") or "Could not collect reply from background Chrome tab.",
        "chat_url": result.get("chat_url") if isinstance(result.get("chat_url"), str) else None,
        "tab_id": result.get("tab_id"),
        "group": str(result.get("group") or group),
    }


def chrome_bg_followup(slot):
    _browser, _group, service = parse_target_parts(slot["target"])
    group = chrome_bg_group(slot["target"], slot)
    payload = {
        "action": "followup",
        "target": slot["target"],
        "group": group,
        "service": service,
        "expected_identity": slot.get("identity"),
        "job_id": slot["job_id"],
        "round": slot["round"],
        "tab_id": slot.get("tab_id"),
        "chat_url": slot.get("chat_url"),
        "prompt": slot["prompt"],
    }
    try:
        result = chrome_bridge.request(payload, group=group, timeout=75.0)
    except (OSError, ValueError) as error:
        return "not-sent", str(error), None, None
    if not isinstance(result, dict) or result.get("target") != slot["target"]:
        return "uncertain", "No matching Chrome background receipt for follow-up.", None, None
    outcome = result.get("outcome")
    receipt = result.get("receipt") or result.get("detail")
    chat_url = result.get("chat_url") if isinstance(result.get("chat_url"), str) and result["chat_url"].strip() else None
    tab_id = result.get("tab_id")
    if outcome not in ("sent", "not-sent", "uncertain") or not isinstance(receipt, str) or not receipt.strip():
        return "uncertain", "Incomplete Chrome background follow-up receipt.", chat_url, tab_id
    if outcome == "sent":
        if not result.get("receipt") or (slot.get("identity") and result.get("identity") != slot["identity"]):
            return "uncertain", "Chrome background follow-up confirmation could not be matched.", chat_url, tab_id
    return outcome, receipt, chat_url, tab_id


def chrome_bg_reconcile(slot):
    _browser, _group, service = parse_target_parts(slot["target"])
    group = chrome_bg_group(slot["target"], slot)
    payload = {
        "action": "reconcile",
        "target": slot["target"],
        "group": group,
        "service": service,
        "expected_identity": slot.get("identity"),
        "job_id": slot["job_id"],
        "round": slot["round"],
        "tab_id": slot.get("tab_id"),
        "chat_url": slot.get("chat_url"),
    }
    try:
        result = chrome_bridge.request(payload, group=group, timeout=30.0)
    except (OSError, ValueError) as error:
        return {"outcome": "error", "detail": str(error)}
    if not isinstance(result, dict) or result.get("target") != slot["target"]:
        return {"outcome": "error", "detail": "Invalid reconcile response from Chrome background bridge."}
    return result


def doctor(request_permission=False):
    bg = chrome_bridge.bridge_status()
    try:
        process = invoke_native({"action": "request-permission" if request_permission else "doctor"})
        result = json.loads(process.stdout)
    except OSError as error:
        native_res = {"ready": False, "outcome": "not-sent", "detail": str(error)}
        if bg["connected"]:
            return {**native_res, "ready": True, "outcome": "ready", "chrome_background": bg}
        return {**native_res, "chrome_background": bg}
    except subprocess.TimeoutExpired:
        return {"ready": bg["connected"], "outcome": "ready" if bg["connected"] else "not-sent",
                "detail": "The macOS browser preflight timed out.", "chrome_background": bg}
    except ValueError:
        result = None
    if not isinstance(result, dict) or result.get("outcome") not in ("ready", "not-sent"):
        return {"ready": bg["connected"], "outcome": "ready" if bg["connected"] else "not-sent",
                "detail": "Swift returned no valid preflight. Verify Xcode Command Line Tools and reinstall Web Handoff.",
                "chrome_background": bg}
    native_ready = process.returncode == 0 and result["outcome"] == "ready"
    return {**result, "ready": native_ready or bg["connected"], "chrome_background": bg}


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
    if isinstance(result.get("chat_url"), str) and result["chat_url"].strip():
        slot["_captured_chat_url"] = result["chat_url"].strip()
    return outcome, receipt


def native_followup(slot, lock_fd):
    request = {
        "action": "followup",
        "target": slot["target"],
        "expected_identity": slot["identity"],
        "job_id": slot["job_id"],
        "round": slot["round"],
        "chat_url": slot.get("chat_url"),
        "prompt": slot["prompt"],
    }
    try:
        process = invoke_native(request, lock_fd)
    except OSError as error:
        return "not-sent", str(error), None
    except subprocess.TimeoutExpired:
        return "uncertain", "Native browser helper timed out during follow-up. Check the conversation before retrying.", None
    try:
        result = json.loads(process.stdout)
    except ValueError:
        result = None
    if not isinstance(result, dict) or result.get("target") != slot["target"]:
        return "uncertain", "No matching bridge receipt for follow-up. Check the conversation before retrying.", None
    outcome = result.get("outcome")
    receipt = result.get("receipt") or result.get("detail")
    chat_url = result.get("chat_url") if isinstance(result.get("chat_url"), str) and result["chat_url"].strip() else None
    if outcome not in ("sent", "not-sent", "uncertain") or not isinstance(receipt, str) or not receipt.strip():
        return "uncertain", "Incomplete bridge receipt for follow-up. Check the conversation before retrying.", chat_url
    if outcome == "sent":
        if process.returncode or not result.get("receipt") or (slot["identity"] and result.get("identity") != slot["identity"]):
            return "uncertain", "Bridge confirmation could not be matched for follow-up.", chat_url
    return outcome, receipt, chat_url


def native_collect(slot, lock_fd):
    request = {
        "action": "collect",
        "target": slot["target"],
        "expected_identity": slot["identity"],
        "job_id": slot["job_id"],
        "round": slot["round"],
        "chat_url": slot.get("chat_url"),
    }
    try:
        process = invoke_native(request, lock_fd)
    except OSError as error:
        return {"outcome": "error", "detail": str(error)}
    except subprocess.TimeoutExpired:
        return {"outcome": "generating", "detail": "Native browser collect probe timed out."}
    try:
        result = json.loads(process.stdout)
    except ValueError:
        result = None
    if not isinstance(result, dict) or result.get("target") != slot["target"]:
        return {"outcome": "error", "detail": "Invalid response from macOS browser helper during collect."}
    outcome = result.get("outcome")
    if outcome == "collected":
        markdown = result.get("reply_markdown")
        if process.returncode or not isinstance(markdown, str) or not markdown.strip():
            return {"outcome": "generating", "detail": "Bridge reported collected without nonempty Markdown."}
        if slot["identity"] and result.get("identity") != slot["identity"]:
            return {"outcome": "error", "detail": "The active browser identity did not match the saved binding."}
        return {
            "outcome": "collected",
            "markdown": markdown.replace("\r\n", "\n").strip() + "\n",
            "format": result.get("reply_format") or "markdown",
            "receipt": result.get("receipt") or result.get("detail") or "Collected reply.",
            "chat_url": result.get("chat_url") if isinstance(result.get("chat_url"), str) else None,
        }
    if outcome == "generating":
        return {
            "outcome": "generating",
            "detail": result.get("detail") or "Reply is still generating.",
            "chat_url": result.get("chat_url") if isinstance(result.get("chat_url"), str) else None,
        }
    return {
        "outcome": outcome or "error",
        "detail": result.get("detail") or result.get("receipt") or "Could not collect reply from browser.",
        "chat_url": result.get("chat_url") if isinstance(result.get("chat_url"), str) else None,
    }


def native_reconcile(slot, lock_fd):
    request = {
        "action": "reconcile",
        "target": slot["target"],
        "expected_identity": slot["identity"],
        "job_id": slot["job_id"],
        "round": slot["round"],
        "chat_url": slot.get("chat_url"),
    }
    try:
        process = invoke_native(request, lock_fd)
        result = json.loads(process.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        return {"outcome": "error", "detail": str(error)}
    if not isinstance(result, dict) or result.get("target") != slot["target"]:
        return {"outcome": "error", "detail": "Invalid reconcile response from macOS browser helper."}
    return result


def safe_hint_path(raw_hint):
    if not raw_hint:
        return None
    cleaned = raw_hint.strip().strip("`'\"").replace("\\", "/")
    if not cleaned or cleaned.startswith("/") or ":" in cleaned:
        return None
    parts = [p for p in cleaned.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        return None
    if "." not in parts[-1]:
        return None
    return "/".join(parts)


def check_unified_diff(repo, patch_text):
    result = subprocess.run(
        ["git", "-C", str(repo.root), "apply", "--check", "-"],
        input=patch_text,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode == 0:
        return {"applicable": True, "detail": "git apply --check passed"}
    detail = (result.stderr or result.stdout).strip().splitlines()
    return {"applicable": False, "detail": detail[0] if detail else "git apply --check failed"}


def extract_candidates(repo, job_dir, target, round_num, markdown):
    slug = target_slug(target)
    cand_dir = job_dir / "candidates" / slug / f"round-{round_num}"
    cand_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    for stale in cand_dir.glob("*"):
        if stale.is_file():
            stale.unlink()

    candidates = []
    for idx, match in enumerate(FENCE_PATTERN.finditer(markdown), start=1):
        info = match.group(2).strip()
        body = match.group(3).replace("\r\n", "\n")
        if not body.strip():
            continue
        tokens = info.split()
        first_token = tokens[0] if tokens else ""
        lang = first_token
        hinted_path = None
        if ":" in first_token:
            maybe_lang, maybe_path = first_token.split(":", 1)
            lang = maybe_lang.lower()
            hinted_path = safe_hint_path(maybe_path)
        else:
            lang = first_token.lower()
            if safe_hint_path(first_token):
                hinted_path = safe_hint_path(first_token)
                lang = Path(hinted_path).suffix.lstrip(".").lower()
            elif len(tokens) >= 2:
                hinted_path = safe_hint_path(tokens[1])

        first_line = body.lstrip().splitlines()[0] if body.strip() else ""
        if hinted_path is None:
            comment_match = PATH_COMMENT_PATTERN.match(first_line)
            if comment_match:
                hinted_path = safe_hint_path(comment_match.group(1))

        is_diff = lang in ("diff", "patch") or ("--- " in body and "+++ " in body and "@@ " in body)
        if is_diff and hinted_path is None:
            diff_match = DIFF_TARGET_PATTERN.search(body)
            if diff_match and diff_match.group(1).strip() != "/dev/null":
                hinted_path = safe_hint_path(diff_match.group(1))

        ext = ".patch" if is_diff else LANG_EXTENSIONS.get(lang, Path(hinted_path).suffix if hinted_path else ".txt")
        if not ext.startswith("."):
            ext = "." + ext
        filename = f"candidate-{idx:02d}{ext}"
        file_path = cand_dir / filename
        handoff.atomic_write(file_path, body.rstrip("\n") + "\n")

        entry = {
            "index": idx,
            "kind": "unified-diff" if is_diff else "code-snippet",
            "language": lang or "text",
            "target_path_hint": hinted_path,
            "line_count": len(body.splitlines()),
            "saved_path": str(file_path),
        }
        if is_diff:
            entry["git_apply_check"] = check_unified_diff(repo, body.rstrip("\n") + "\n")
        candidates.append(entry)

    manifest_path = cand_dir / "manifest.json"
    manifest = {
        "target": target,
        "round": round_num,
        "candidate_count": len(candidates),
        "candidates": candidates,
    }
    handoff.save_job(manifest_path, manifest)
    return manifest_path, candidates


def extract_tldr(markdown, max_chars=220):
    stripped = FENCE_PATTERN.sub("", markdown or "")
    lines = [ln.strip().lstrip("#>-* ").strip() for ln in stripped.splitlines() if ln.strip()]
    joined = " | ".join(lines[:2])
    if len(joined) > max_chars:
        joined = joined[: max_chars - 1].rstrip() + "…"
    return joined or "(code-only reply)"


def write_job_summary(repo, job_id):
    """Build a tiny deterministic summary.md locally so Antigravity reads ~300 tokens instead of raw essays."""
    job_dir = job_directory(repo, job_id)
    summary_path = job_dir / "summary.md"
    with planned_job(repo, job_id) as (job, _path, state):
        head_sha = repo.head()
        lines = [
            f"# Web Handoff Digest: `{job_id}`",
            f"- Base SHA: `{job['base_sha'][:12]}` (current HEAD: `{head_sha[:12]}`{' — CHANGED' if head_sha != job['base_sha'] else ''})",
            f"- Goal: {job['question'].splitlines()[0][:180]}",
            "",
            "| Target | Group | Send | Round | Reply | Applicable Diffs |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        detail_sections = []
        applicable_patches = []
        for target, slot in state["targets"].items():
            latest = slot.get("latest_reply") or {}
            cands = latest.get("candidates") or []
            clean_diffs = [c for c in cands if (c.get("git_apply_check") or {}).get("applicable")]
            for c in clean_diffs:
                applicable_patches.append({"target": target, "path": c["saved_path"], "hint": c.get("target_path_hint")})
            diff_cell = f"{len(clean_diffs)}/{len(cands)} clean" if cands else "0"
            lines.append(
                f"| `{target}` | {slot.get('group') or '-'} | {slot.get('status')} | R{slot.get('latest_round') or 1} | {latest.get('status') or 'pending'} | {diff_cell} |"
            )
            if latest.get("path") and Path(latest["path"]).is_file():
                raw_md = Path(latest["path"]).read_text(encoding="utf-8", errors="replace")
                tldr = extract_tldr(raw_md)
                sec = [f"### `{target}` (R{latest.get('round', 1)})", f"- TL;DR: {tldr}", f"- Reply: `{latest['path']}`"]
                for c in cands:
                    chk = c.get("git_apply_check")
                    chk_txt = f" — `git apply`: {'PASS' if chk['applicable'] else 'CONFLICT'}" if chk else ""
                    hint_txt = f" ({c['target_path_hint']})" if c.get("target_path_hint") else ""
                    sec.append(f"- Candidate #{c['index']} [{c['kind']}/{c['language']}]{hint_txt}{chk_txt}: `{c['saved_path']}`")
                detail_sections.append("\n".join(sec))

        if detail_sections:
            lines.append("")
            lines.extend(detail_sections)
        handoff.atomic_write(summary_path, "\n".join(lines).rstrip() + "\n")
    return summary_path, applicable_patches


def compact_result(repo, result):
    """Strip bulky prompt text and redundant metadata to save Antigravity context tokens."""
    job_id = result.get("job_id")
    summary_path, applicable_patches = write_job_summary(repo, job_id)
    compact = {
        "job_id": job_id,
        "summary_path": str(summary_path),
        "applicable_patches": applicable_patches,
    }
    for flag in ("all_sent", "all_collected"):
        if flag in result:
            compact[flag] = result[flag]
    targets_out = {}
    with planned_job(repo, job_id) as (_job, _path, state):
        for target, slot in state["targets"].items():
            latest = slot.get("latest_reply") or {}
            targets_out[target] = {
                "group": slot.get("group"),
                "status": slot.get("status"),
                "round": slot.get("latest_round") or 1,
                "reply_status": latest.get("status") or ((result.get("collected") or result.get("targets") or {}).get(target) or {}).get("status"),
                "reply_path": latest.get("path"),
                "candidate_count": latest.get("candidate_count", 0),
            }
    compact["targets"] = targets_out
    return compact


def digest(repo, args):
    summary_path, applicable_patches = write_job_summary(repo, args.job_id)
    out = {
        "job_id": args.job_id,
        "summary_path": str(summary_path),
        "applicable_patches": applicable_patches,
    }
    if getattr(args, "print_markdown", False):
        out["markdown"] = summary_path.read_text(encoding="utf-8")
    return out


def store_collected_reply(repo, job_id, target, round_num, markdown, reply_format, receipt, chat_url=None, tab_id=None, group=None):
    target = normalize_target(target)
    clean_md = markdown.replace("\r\n", "\n").strip()
    if not clean_md:
        raise handoff.HandoffError("Collected reply Markdown cannot be empty")
    clean_md += "\n"
    job_dir = job_directory(repo, job_id)
    replies_dir = job_dir / "replies"
    replies_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    slug = target_slug(target)
    round_path = replies_dir / f"{slug}-round-{round_num}.md"
    latest_path = replies_dir / f"{slug}.md"

    with planned_job(repo, job_id) as (job, state_path, state):
        slot = selected_target(state, target)
        handoff.atomic_write(round_path, clean_md)
        handoff.atomic_write(latest_path, clean_md)
        manifest_path, candidates = extract_candidates(repo, job_dir, target, round_num, clean_md)
        reply_record = {
            "round": round_num,
            "status": "collected",
            "format": reply_format,
            "receipt": receipt,
            "path": str(round_path),
            "latest_path": str(latest_path),
            "candidates_manifest": str(manifest_path),
            "candidate_count": len(candidates),
            "candidates": candidates,
            "collected_at": handoff.timestamp(),
        }
        replies = dict(slot.get("replies") or {})
        replies[str(round_num)] = reply_record
        slot["replies"] = replies
        slot["latest_reply"] = reply_record
        if chat_url:
            slot["chat_url"] = chat_url
        if tab_id is not None:
            slot["tab_id"] = tab_id
        if group is not None:
            slot["group"] = group
        handoff.save_job(state_path, state)
        view = job_view(job, state)
    write_job_summary(repo, job_id)
    return reply_record, view


def target_active_round(slot):
    return int(slot.get("latest_round") or 1)


def target_round_status(slot, round_num):
    if round_num == 1:
        return slot.get("status")
    for entry in slot.get("rounds") or []:
        if entry.get("round") == round_num:
            return entry.get("status")
    return None


def collect(repo, args):
    wait_seconds = max(0.0, float(getattr(args, "wait", 0) or 0))
    explicit_round = getattr(args, "round", None)
    requested_targets = [normalize_target(t) for t in (getattr(args, "target", None) or [])]
    transport_pref = getattr(args, "transport", "auto")

    with planned_job(repo, args.job_id) as (_job, _path, state):
        if requested_targets:
            targets = list(dict.fromkeys(requested_targets))
            for t in targets:
                selected_target(state, t)
                if t not in SEND_TARGETS:
                    raise handoff.HandoffError(f"Target {t} uses manual/embedded browser; use import-reply instead.")
        else:
            targets = [
                t for t, slot in state["targets"].items()
                if t in SEND_TARGETS and target_round_status(slot, explicit_round or target_active_round(slot)) == "sent"
            ]
            if not targets:
                raise handoff.HandoffError("No sent browser targets found to collect for this job.")

    deadline = time.monotonic() + wait_seconds
    results = {}
    poll_interval = 1.5

    def apply_probe_outcome(target, probe_slot, probe):
        if probe.get("chat_url") or probe.get("tab_id") is not None:
            with planned_job(repo, args.job_id) as (_job, state_path, state):
                slot = selected_target(state, target)
                changed = False
                if probe.get("chat_url") and slot.get("chat_url") != probe["chat_url"]:
                    slot["chat_url"] = probe["chat_url"]
                    changed = True
                if probe.get("tab_id") is not None and slot.get("tab_id") != probe["tab_id"]:
                    slot["tab_id"] = probe["tab_id"]
                    changed = True
                if changed:
                    handoff.save_job(state_path, state)

        if probe["outcome"] == "collected":
            record_entry, _ = store_collected_reply(
                repo,
                args.job_id,
                target,
                probe_slot["round"],
                probe["markdown"],
                probe["format"],
                probe["receipt"],
                chat_url=probe.get("chat_url"),
                tab_id=probe.get("tab_id"),
                group=probe.get("group"),
            )
            results[target] = record_entry
            return False
        if probe["outcome"] == "generating":
            results[target] = {
                "round": probe_slot["round"],
                "status": "generating",
                "detail": probe.get("detail", "Reply is still generating."),
            }
            return True
        results[target] = {
            "round": probe_slot["round"],
            "status": probe["outcome"],
            "detail": probe.get("detail", "Collection failed."),
        }
        return False

    while True:
        bg_batch = []
        ax_batch = []
        for target in targets:
            with planned_job(repo, args.job_id) as (_job, _state_path, state):
                slot = selected_target(state, target)
                round_num = explicit_round or target_active_round(slot)
                existing = (slot.get("replies") or {}).get(str(round_num))
                if existing and existing.get("status") == "collected":
                    results[target] = existing
                    continue
                r_status = target_round_status(slot, round_num)
                if r_status != "sent":
                    results[target] = {
                        "round": round_num,
                        "status": r_status or "not-sent",
                        "detail": f"Round {round_num} is '{r_status or 'not-sent'}'; confirm send before collecting.",
                    }
                    continue
                transport = choose_transport(target, slot=slot, requested=transport_pref)
                probe_slot = {
                    "target": target,
                    "identity": slot.get("identity"),
                    "job_id": args.job_id,
                    "round": round_num,
                    "chat_url": slot.get("chat_url"),
                    "tab_id": slot.get("tab_id"),
                    "group": slot.get("group"),
                }
            if transport == "chrome-bg":
                bg_batch.append((target, probe_slot))
            else:
                ax_batch.append((target, probe_slot))

        pending_poll = []
        if bg_batch:
            # Probe all background Chrome Tab Groups concurrently!
            with ThreadPoolExecutor(max_workers=min(8, len(bg_batch))) as pool:
                futures = [(t, ps, pool.submit(chrome_bg_collect, ps)) for t, ps in bg_batch]
                for target, probe_slot, fut in futures:
                    if apply_probe_outcome(target, probe_slot, fut.result()):
                        pending_poll.append(target)

        for target, probe_slot in ax_batch:
            with native_ui_lock() as lock_fd:
                probe = native_collect(probe_slot, lock_fd)
            if apply_probe_outcome(target, probe_slot, probe):
                pending_poll.append(target)

        if not pending_poll or time.monotonic() >= deadline:
            break
        sleep_for = min(poll_interval, max(0.2, deadline - time.monotonic()))
        time.sleep(sleep_for)
        poll_interval = min(4.0, poll_interval + 0.5)

    summary_path, _ = write_job_summary(repo, args.job_id)
    all_collected = bool(results) and all(item.get("status") == "collected" for item in results.values())
    return {"job_id": args.job_id, "targets": results, "all_collected": all_collected, "summary_path": str(summary_path)}


def import_reply(repo, args):
    target = normalize_target(args.target)
    markdown = Path(args.reply_file).read_text(encoding="utf-8-sig")
    with planned_job(repo, args.job_id) as (_job, _path, state):
        slot = selected_target(state, target)
        round_num = args.round or target_active_round(slot)
        r_status = target_round_status(slot, round_num)
        if r_status not in ("sent", "pending"):
            raise handoff.HandoffError(f"Cannot import reply when Round {round_num} status is '{r_status}'")
    receipt = args.receipt.strip() if getattr(args, "receipt", None) else f"Imported Markdown reply from {Path(args.reply_file).name}"
    entry, _ = store_collected_reply(repo, args.job_id, target, round_num, markdown, "imported-markdown", receipt)
    return {"job_id": args.job_id, "target": target, "reply": entry, "all_collected": True}


def followup(repo, args):
    target = normalize_target(args.target)
    if target not in SEND_TARGETS:
        raise handoff.HandoffError("Automated in-thread follow-up requires a supported Chrome Group (1-8) or Safari/Chrome target.")
    question = args.question if args.brief is None else Path(args.brief).read_text(encoding="utf-8-sig")
    question = question.replace("\r\n", "\n").strip()
    if not question:
        raise handoff.HandoffError("Provide a nonempty follow-up question or brief")
    transport_pref = getattr(args, "transport", "auto")

    with planned_job(repo, args.job_id) as (job, state_path, state):
        slot = selected_target(state, target)
        if slot.get("status") != "sent":
            raise handoff.HandoffError(f"Round 1 for {target} has status '{slot.get('status')}'; cannot send follow-up.")
        rounds = list(slot.get("rounds") or [])
        if rounds and rounds[-1].get("status") in ("claimed", "uncertain"):
            raise handoff.HandoffError(
                f"Round {rounds[-1]['round']} for {target} is '{rounds[-1]['status']}'; reconcile before sending another follow-up."
            )
        if rounds and rounds[-1].get("status") == "not-sent":
            round_num = rounds[-1]["round"]
            attempt = rounds[-1].get("attempt", 0) + 1
            rounds.pop()
        else:
            round_num = max([1] + [int(r["round"]) for r in rounds]) + 1
            attempt = 1

        claim_id = uuid.uuid4().hex
        prompt = format_prompt(job, target, slot, round_num=round_num, followup_question=question)
        round_entry = {
            "round": round_num,
            "question": question,
            "prompt": prompt,
            "status": "claimed",
            "claim_id": claim_id,
            "attempt": attempt,
            "claimed_at": handoff.timestamp(),
        }
        rounds.append(round_entry)
        slot["rounds"] = rounds
        handoff.save_job(state_path, state)
        transport = choose_transport(target, slot=slot, requested=transport_pref)
        dispatch_slot = {
            "target": target,
            "identity": slot.get("identity"),
            "job_id": args.job_id,
            "round": round_num,
            "chat_url": slot.get("chat_url"),
            "tab_id": slot.get("tab_id"),
            "group": slot.get("group"),
            "prompt": prompt,
        }

    tab_id = None
    if transport == "chrome-bg":
        outcome, receipt, chat_url, tab_id = chrome_bg_followup(dispatch_slot)
    else:
        with native_ui_lock() as lock_fd:
            outcome, receipt, chat_url = native_followup(dispatch_slot, lock_fd)

    with planned_job(repo, args.job_id) as (_job, state_path, state):
        slot = selected_target(state, target)
        for r_item in slot.get("rounds") or []:
            if r_item.get("claim_id") == claim_id:
                r_item.update(status=outcome, receipt=receipt, recorded_at=handoff.timestamp())
                break
        if outcome == "sent":
            slot["latest_round"] = round_num
        if chat_url:
            slot["chat_url"] = chat_url
        if tab_id is not None:
            slot["tab_id"] = tab_id
        handoff.save_job(state_path, state)

    response = {
        "job_id": args.job_id,
        "target": target,
        "round": round_num,
        "status": outcome,
        "receipt": receipt,
        "attempt": attempt,
        "all_sent": outcome == "sent",
    }
    if outcome == "sent" and getattr(args, "collect", False):
        collected = collect(
            repo,
            argparse.Namespace(
                job_id=args.job_id,
                target=[target],
                round=round_num,
                wait=getattr(args, "wait", 120),
                transport=transport_pref,
            ),
        )
        response["collection"] = collected["targets"].get(target)
        response["all_collected"] = collected["all_collected"]
    return response


def reconcile(repo, args):
    target = normalize_target(args.target)
    if target not in SEND_TARGETS:
        raise handoff.HandoffError("Reconcile supports Chrome Group (1-8) and Safari/Chrome Gemini/ChatGPT targets.")
    transport_pref = getattr(args, "transport", "auto")
    with planned_job(repo, args.job_id) as (_job, _state_path, state):
        slot = selected_target(state, target)
        rounds = list(slot.get("rounds") or [])
        if rounds and rounds[-1].get("status") in ("claimed", "uncertain"):
            round_num = rounds[-1]["round"]
        else:
            round_num = 1
        transport = choose_transport(target, slot=slot, requested=transport_pref)
        probe_slot = {
            "target": target,
            "identity": slot.get("identity"),
            "job_id": args.job_id,
            "round": round_num,
            "chat_url": slot.get("chat_url"),
            "tab_id": slot.get("tab_id"),
            "group": slot.get("group"),
        }

    if transport == "chrome-bg":
        result = chrome_bg_reconcile(probe_slot)
    else:
        with native_ui_lock() as lock_fd:
            result = native_reconcile(probe_slot, lock_fd)

    outcome = result.get("outcome")
    with planned_job(repo, args.job_id) as (job, state_path, state):
        slot = selected_target(state, target)
        if isinstance(result.get("chat_url"), str) and result["chat_url"].strip():
            slot["chat_url"] = result["chat_url"].strip()
        if result.get("tab_id") is not None:
            slot["tab_id"] = result["tab_id"]
        if outcome == "sent":
            receipt = result.get("receipt") or f"Reconciled visible turn for Round {round_num}."
            if round_num == 1 and slot.get("status") in ("claimed", "uncertain"):
                slot.update(status="sent", receipt=receipt, recorded_at=handoff.timestamp())
            else:
                for r_item in slot.get("rounds") or []:
                    if r_item.get("round") == round_num and r_item.get("status") in ("claimed", "uncertain"):
                        r_item.update(status="sent", receipt=receipt, recorded_at=handoff.timestamp())
                        slot["latest_round"] = max(int(slot.get("latest_round") or 1), round_num)
                        break
            handoff.save_job(state_path, state)
        elif outcome == "not-found" and getattr(args, "mark_not_sent", False):
            note = "Verified absent from browser conversation; marked not-sent for clean retry."
            if round_num == 1 and slot.get("status") in ("claimed", "uncertain"):
                slot.update(status="not-sent", receipt=note, recorded_at=handoff.timestamp())
            else:
                for r_item in slot.get("rounds") or []:
                    if r_item.get("round") == round_num and r_item.get("status") in ("claimed", "uncertain"):
                        r_item.update(status="not-sent", receipt=note, recorded_at=handoff.timestamp())
                        break
            handoff.save_job(state_path, state)
        return {
            "job_id": args.job_id,
            "target": target,
            "round": round_num,
            "reconcile_outcome": outcome,
            "detail": result.get("detail") or result.get("receipt") or "",
            "job": job_view(job, state),
        }


def trim_failure_excerpt(output, max_lines=55, max_chars=3200):
    lines = [line.rstrip() for line in output.replace("\r\n", "\n").splitlines() if line.strip()]
    if not lines:
        return "(no command output)"
    key_markers = ("error:", "failed", "failure", "fatal:", "assertion", "exception", "traceback", "❌")
    prioritized = [line for line in lines if any(m in line.lower() for m in key_markers)]
    selected = prioritized[-max_lines:] if len(prioritized) >= 6 else lines[-max_lines:]
    joined = "\n".join(selected)
    if len(joined) > max_chars:
        joined = "...\n" + joined[-max_chars:]
    return joined


def verify(repo, args):
    cmd = list(args.cmd or [])
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        raise handoff.HandoffError("Provide a local verification command after '--', e.g. -- swift test")
    timeout_sec = max(1, int(getattr(args, "timeout", 180) or 180))
    target = normalize_target(args.target) if getattr(args, "target", None) else None

    with planned_job(repo, args.job_id) as (job, _state_path, state):
        if target is not None:
            selected_target(state, target)
        base_sha = job["base_sha"]

    current_head = repo.head()
    started = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(
            cmd,
            cwd=repo.root,
            text=True,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
        returncode = proc.returncode
        combined_output = (proc.stdout or "") + ("\n" if proc.stdout and proc.stderr else "") + (proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        returncode = 124
        out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        combined_output = f"Verification command timed out after {timeout_sec}s.\n{out}\n{err}"

    duration_sec = round(time.monotonic() - started, 2)
    passed = (returncode == 0) and not timed_out
    job_dir = job_directory(repo, args.job_id)
    ver_dir = job_dir / "verifications"
    ver_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    with planned_job(repo, args.job_id) as (_job, state_path, state):
        history = list(state.get("verifications") or [])
        index = len(history) + 1
        log_path = ver_dir / f"verify-{index:02d}.log"
        handoff.atomic_write(log_path, combined_output.replace("\r\n", "\n").rstrip() + "\n")

        followup_brief_path = None
        if not passed:
            excerpt = trim_failure_excerpt(combined_output)
            cmd_display = " ".join(cmd)
            brief_text = (
                f"本地验证未通过（命令：`{cmd_display}`，退出码：{returncode}）。\n\n"
                f"关键报错与失败输出如下：\n"
                f"```text\n{excerpt}\n```\n\n"
                f"请结合上一轮方案定位失败原因，给出最小修正方案（保留完整代码块或 unified diff）及验证要点。\n"
            )
            followup_brief_path = ver_dir / f"verify-{index:02d}-followup.md"
            handoff.atomic_write(followup_brief_path, brief_text)

        entry = {
            "index": index,
            "target": target,
            "command": cmd,
            "passed": passed,
            "returncode": returncode,
            "timed_out": timed_out,
            "duration_seconds": duration_sec,
            "base_sha": base_sha,
            "head_sha": current_head,
            "head_changed": current_head != base_sha,
            "log_path": str(log_path),
            "followup_brief_path": str(followup_brief_path) if followup_brief_path else None,
            "verified_at": handoff.timestamp(),
        }
        history.append(entry)
        state["verifications"] = history
        handoff.save_job(state_path, state)

    if not passed and getattr(args, "auto_followup", False):
        if not target:
            raise handoff.HandoffError("--auto-followup requires --target to know which conversation to follow up")
        fu = followup(
            repo,
            argparse.Namespace(
                job_id=args.job_id,
                target=target,
                question=None,
                brief=Path(entry["followup_brief_path"]),
                collect=getattr(args, "collect", False),
                wait=getattr(args, "wait", 120),
                transport=getattr(args, "transport", "auto"),
            ),
        )
        entry = {**entry, "auto_followup": fu}

    return {"job_id": args.job_id, "verification": entry}


def default_targets(targets=None, clear=False):
    """User-chosen destinations for a question that does not name any recipients."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = config / "web-handoff" / "browser-targets.json"
    if clear:
        path.unlink(missing_ok=True)
        return []
    if targets is not None:
        selected = list(dict.fromkeys(normalize_target(item) for item in targets))
        if not selected or any(item not in SEND_TARGETS for item in selected):
            raise handoff.HandoffError("Select at least one supported Chrome Group (1-8) or external browser target.")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handoff.save_job(path, {"current_account_targets": selected})
        return selected
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    selected = data.get("current_account_targets") if isinstance(data, dict) else None
    if not isinstance(selected, list) or any(normalize_target(item) not in SEND_TARGETS for item in selected):
        raise handoff.HandoffError("Invalid browser defaults. Set the destinations again.")
    return list(dict.fromkeys(normalize_target(item) for item in selected))


def send(repo, args):
    _, subtasks = parse_subtasks(repo, args)
    if any(t not in SEND_TARGETS for t in subtasks):
        unsupported = [t for t in subtasks if t not in SEND_TARGETS]
        raise handoff.HandoffError("Send supports Chrome Group (1-8) and Safari/Chrome Gemini/ChatGPT targets; unsupported: " + ", ".join(unsupported))

    explicit = [normalize_target(t) for t in (args.target or [])]
    effective_targets = list(dict.fromkeys([*explicit, *subtasks.keys()]))
    if not effective_targets:
        if args.job_id:
            raise handoff.HandoffError("Name the target(s) to resume for this job.")
        effective_targets = default_targets()
        if not effective_targets:
            raise handoff.HandoffError("Name the browser targets or configure defaults first.")
        args.current_accounts = True
    args.target = effective_targets

    if args.job_id:
        planned = save_plan(repo, args.job_id, args.target, current_accounts=args.current_accounts, subtasks=subtasks)
    else:
        planned = start(repo, args, current_accounts=args.current_accounts)
    job_id = planned["job_id"]
    requested = planned["requested_targets"]
    if not args.current_accounts and any(planned["targets"][target]["identity"] is None for target in requested):
        raise handoff.HandoffError("This plan uses current signed-in accounts. Specify --current-accounts to send.")

    transport_pref = getattr(args, "transport", "auto")
    collapse_group = not getattr(args, "expand_groups", False)
    outcomes = {}

    bg_targets = []
    ax_targets = []
    for target in requested:
        transport = choose_transport(target, slot=planned["targets"].get(target), requested=transport_pref)
        if transport == "chrome-bg":
            bg_targets.append(target)
        else:
            ax_targets.append(target)

    def send_bg_one(target):
        job_target = argparse.Namespace(job_id=job_id, target=target)
        slot = claim(repo, job_target)
        if slot["claimed"]:
            slot["collapse_group"] = collapse_group
            outcome, receipt = chrome_bg_send(slot)
            record(
                repo,
                argparse.Namespace(
                    job_id=job_id,
                    target=target,
                    claim_id=slot["claim_id"],
                    outcome=outcome,
                    receipt=receipt,
                    chat_url=slot.get("_captured_chat_url"),
                    tab_id=slot.get("_captured_tab_id"),
                    group=slot.get("_captured_group"),
                    transport="chrome-bg",
                ),
            )
        else:
            outcome = slot["status"]
            receipt = slot.get("receipt", "Another attempt holds this claim. Check the target chat before retrying.")
        return target, {"status": outcome, "receipt": receipt, "attempt": slot["attempt"]}

    # Dispatch all background Chrome Tab Group targets concurrently for maximum throughput!
    if len(bg_targets) > 1:
        with ThreadPoolExecutor(max_workers=min(8, len(bg_targets))) as pool:
            for target, entry in pool.map(send_bg_one, bg_targets):
                outcomes[target] = entry
    elif len(bg_targets) == 1:
        target, entry = send_bg_one(bg_targets[0])
        outcomes[target] = entry

    for target in ax_targets:
        job_target = argparse.Namespace(job_id=job_id, target=target)
        with native_ui_lock() as lock_fd:
            slot = claim(repo, job_target)
            if slot["claimed"]:
                outcome, receipt = native_send(slot, lock_fd)
                record(
                    repo,
                    argparse.Namespace(
                        job_id=job_id,
                        target=target,
                        claim_id=slot["claim_id"],
                        outcome=outcome,
                        receipt=receipt,
                        chat_url=slot.get("_captured_chat_url"),
                        transport="native-ax",
                    ),
                )
            else:
                outcome = slot["status"]
                receipt = slot.get("receipt", "Another attempt holds this claim. Check the target chat before retrying.")
        outcomes[target] = {"status": outcome, "receipt": receipt, "attempt": slot["attempt"]}

    ordered_outcomes = {t: outcomes[t] for t in requested if t in outcomes}
    result = {"job_id": job_id, "targets": ordered_outcomes, "all_sent": all(item["status"] == "sent" for item in ordered_outcomes.values())}
    if getattr(args, "collect", False):
        sent_targets = [t for t, item in ordered_outcomes.items() if item["status"] == "sent"]
        if sent_targets:
            collected = collect(
                repo,
                argparse.Namespace(
                    job_id=job_id,
                    target=sent_targets,
                    round=1,
                    wait=getattr(args, "wait", 120),
                    transport=transport_pref,
                ),
            )
            result["collected"] = collected["targets"]
            result["all_collected"] = collected["all_collected"] and result["all_sent"]
            result["summary_path"] = collected.get("summary_path")
        else:
            result["collected"] = {}
            result["all_collected"] = False
    return result


def parse_group_list(spec):
    if not spec:
        return list(GROUP_NUMBERS)
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_s, end_s = part.split("-", 1)
            if not (start_s.isdigit() and end_s.isdigit()):
                raise handoff.HandoffError(f"Invalid group range: {part}")
            lo, hi = int(start_s), int(end_s)
            if lo < 1 or hi > 8 or lo > hi:
                raise handoff.HandoffError("Tab Groups must be between 1 and 8.")
            out.extend(str(n) for n in range(lo, hi + 1))
        else:
            if part not in GROUP_NUMBERS:
                raise handoff.HandoffError(f"Tab Group must be 1 through 8, got: {part}")
            out.append(part)
    if not out:
        raise handoff.HandoffError("Provide at least one group number (1-8).")
    return list(dict.fromkeys(out))


def handle_chrome_groups(args):
    if args.init is not None:
        groups = parse_group_list(args.init)
        return chrome_bridge.request({
            "action": "groups",
            "op": "init",
            "groups": groups,
            "service": args.service,
            "collapse": not args.expand,
        }, timeout=60.0)
    if args.focus is not None:
        g = parse_group_list(args.focus)[0]
        return chrome_bridge.request({"action": "groups", "op": "focus", "group": g}, group=g, timeout=15.0)
    if args.collapse_all:
        return chrome_bridge.request({"action": "groups", "op": "collapse", "all": True}, timeout=15.0)
    if args.collapse is not None:
        groups = parse_group_list(args.collapse)
        return chrome_bridge.request({"action": "groups", "op": "collapse", "groups": groups}, timeout=15.0)
    if args.close is not None:
        g = parse_group_list(args.close)[0]
        return chrome_bridge.request({"action": "groups", "op": "close", "group": g}, group=g, timeout=15.0)
    return chrome_bridge.request({"action": "groups", "op": "list"}, timeout=15.0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("doctor", help="Check Chrome background extension bridge and macOS Accessibility readiness")
    check.add_argument("--request-permission", action="store_true", help="Ask macOS to show its Accessibility consent prompt")

    csetup = commands.add_parser("chrome-setup", help="Install the Chrome Native Messaging host manifest for background Tab Groups 1-8")
    csetup.add_argument("--extension-id", action="append", help="Optional extra Chrome extension ID to authorize")

    commands.add_parser("chrome-status", help="Inspect live Chrome background extension connection and Tab Groups 1-8")

    cgroups = commands.add_parser("chrome-groups", help="Create, list, focus, collapse, or close numbered Chrome Tab Groups 1-8")
    cg_op = cgroups.add_mutually_exclusive_group()
    cg_op.add_argument("--list", action="store_true", help="List Tab Groups 1-8 (default)")
    cg_op.add_argument("--init", metavar="GROUPS", help="Pre-create numbered groups in background, e.g. 1-4 or 1,2,3,4,5,6,7,8")
    cg_op.add_argument("--focus", metavar="GROUP", help="Expand and jump to a numbered group (1-8)")
    cg_op.add_argument("--collapse", metavar="GROUPS", help="Collapse specific numbered groups, e.g. 1-4")
    cg_op.add_argument("--collapse-all", action="store_true", help="Collapse all numbered groups 1-8 into compact pills")
    cg_op.add_argument("--close", metavar="GROUP", help="Close all tabs inside a numbered group (1-8)")
    cgroups.add_argument("--service", choices=tuple(ORIGINS), default="gemini", help="Initial site URL for --init (default: gemini)")
    cgroups.add_argument("--expand", action="store_true", help="Keep newly initialized groups expanded instead of collapsed")

    defaults = commands.add_parser("defaults", help="Show or change default destinations for questions on this Mac")
    change = defaults.add_mutually_exclusive_group()
    change.add_argument("--target", type=parse_target_choice(SEND_TARGETS), action="append",
                        help="Save the full set of default destinations (supports chrome/1/gemini .. chrome/8/grok)")
    change.add_argument("--clear", action="store_true", help="Clear saved browser defaults")

    descriptions = (
        ("bind", bind, "Save an expected account label for a browser and service"),
        ("start", start, "Create or resume a browser-only brief without a GitHub issue"),
        ("plan", plan, "Attach one or more bound targets or subtasks to an existing job"),
        ("status", status, "Show all browser handoffs, replies, candidates, and verifications for a job"),
        ("claim", claim, "Reserve the next dispatch attempt for a planned target"),
        ("record", record, "Record or reconcile the observed dispatch outcome"),
        ("copy", copy, "Copy a planned brief to the macOS clipboard"),
        ("send", send, "Send a question or subtasks in parallel across Chrome Tab Groups 1-8"),
        ("collect", collect, "Collect completed Markdown replies in parallel and build a compact summary.md"),
        ("digest", digest, "Build or print the compact local summary.md digest for a job (saves Antigravity tokens)"),
        ("import-reply", import_reply, "Import a Markdown reply for a target and extract candidate patches"),
        ("followup", followup, "Send a follow-up question in the same browser conversation"),
        ("reconcile", reconcile, "Check tabs or recorded chat URL to reconcile an uncertain send"),
        ("verify", verify, "Run a local build/test command and generate a targeted follow-up brief on failure"),
    )
    for name, handler, description in descriptions:
        command = commands.add_parser(name, help=description)
        command.set_defaults(handler=handler)
        command.add_argument("--repo", type=Path, default=Path.cwd(), help="Git checkout or worktree")

        if name in ("plan", "status", "claim", "record", "copy", "collect", "digest", "import-reply", "followup", "reconcile", "verify"):
            command.add_argument("--job-id", required=True)

        if name in ("send", "collect", "status"):
            command.add_argument("--compact", action="store_true",
                                 help="Return a minimal token-saving JSON summary pointing to summary.md")

        if name == "digest":
            command.add_argument("--print-markdown", action="store_true",
                                 help="Include summary.md contents in JSON output")

        if name in ("send", "collect", "followup", "reconcile", "verify"):
            command.add_argument("--transport", choices=("auto", "chrome-bg", "native-ax"), default="auto",
                                 help="Transport mode: auto (prefers Chrome background extension), chrome-bg, or native-ax")

        if name in ("start", "plan", "send"):
            allowed = SEND_TARGETS if name == "send" else TARGETS
            command.add_argument("--target", type=parse_target_choice(allowed), action="append")
            command.add_argument("--subtask", action="append", metavar="TARGET=QUESTION",
                                 help="Assign a dedicated subtask question to a specific target (e.g. chrome/1/gemini=...)")
            command.add_argument("--tasks-file", type=Path,
                                 help="JSON file describing overall question and per-target subtasks")
            if name in ("start", "plan", "send"):
                command.add_argument("--current-accounts", action="store_true",
                                     help="Use the signed-in accounts visible in the selected browsers for new targets")
        elif name == "collect":
            command.add_argument("--target", type=parse_target_choice(SEND_TARGETS), action="append",
                                 help="Specific target(s) to collect; defaults to all sent targets")
            command.add_argument("--round", type=int, help="Specific round to collect; defaults to each target's latest round")
            command.add_argument("--wait", type=float, default=0,
                                 help="Maximum seconds to poll while replies are still generating")
        elif name == "verify":
            command.add_argument("--target", type=parse_target_choice(TARGETS),
                                 help="Associate verification with a specific target conversation")
            command.add_argument("--timeout", type=int, default=180, help="Command timeout in seconds")
            command.add_argument("--auto-followup", action="store_true",
                                 help="Automatically send the generated failure brief to --target on failure")
            command.add_argument("--collect", action="store_true",
                                 help="When --auto-followup is set, also wait and collect the follow-up reply")
            command.add_argument("--wait", type=float, default=120,
                                 help="Wait timeout in seconds when collecting an auto-followup")
            command.add_argument("cmd", nargs=argparse.REMAINDER,
                                 help="Verification command and arguments after '--'")
        elif name not in ("status", "digest"):
            allowed = SEND_TARGETS if name in ("followup", "reconcile") else TARGETS
            command.add_argument("--target", type=parse_target_choice(allowed), required=True)

        if name in ("start", "send"):
            brief = command.add_mutually_exclusive_group(required=False)
            brief.add_argument("--question")
            brief.add_argument("--brief", type=Path)
            if name == "send":
                brief.add_argument("--job-id", help="Resume this job with the specified destinations")
                command.add_argument("--collect", action="store_true",
                                     help="Wait for and collect replies after all targets are sent")
                command.add_argument("--wait", type=float, default=120,
                                     help="Maximum seconds to wait when --collect is enabled")
                command.add_argument("--expand-groups", action="store_true",
                                     help="Leave numbered Chrome Tab Groups expanded instead of collapsing them")

        if name == "followup":
            brief = command.add_mutually_exclusive_group(required=True)
            brief.add_argument("--question")
            brief.add_argument("--brief", type=Path)
            command.add_argument("--collect", action="store_true",
                                 help="Wait for and collect the follow-up reply after sending")
            command.add_argument("--wait", type=float, default=120,
                                 help="Maximum seconds to wait when --collect is enabled")

        if name == "import-reply":
            command.add_argument("--reply-file", type=Path, required=True, help="Local Markdown file containing the reply")
            command.add_argument("--round", type=int, help="Round number (defaults to target's active round)")
            command.add_argument("--receipt", help="Optional provenance note for the imported reply")

        if name == "reconcile":
            command.add_argument("--mark-not-sent", action="store_true",
                                 help="Mark the round as not-sent if confirmed absent from tabs/URL")

        if name == "bind":
            command.add_argument("--identity", required=True, help="Visible account label, without credentials")
        if name == "record":
            command.add_argument("--claim-id", required=True)
            command.add_argument("--outcome", choices=("sent", "uncertain", "not-sent"), required=True)
            command.add_argument("--receipt", required=True)
            command.add_argument("--chat-url", help="Optional verified conversation URL")

    args = parser.parse_args()
    try:
        if args.command == "defaults":
            print(json.dumps({"targets": default_targets(args.target, args.clear)}))
            return 0
        if args.command == "chrome-setup":
            print(json.dumps(chrome_bridge.install_native_host(extension_ids=args.extension_id), ensure_ascii=False))
            return 0
        if args.command == "chrome-status":
            res = chrome_bridge.bridge_status()
            print(json.dumps(res, ensure_ascii=False))
            return 0 if res["connected"] else 1
        if args.command == "chrome-groups":
            print(json.dumps(handle_chrome_groups(args), ensure_ascii=False))
            return 0
        if args.command == "doctor":
            result = doctor(args.request_permission)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["ready"] else 1
        repo = handoff.Repository(args.repo)
        result = args.handler(repo, args)
        output = compact_result(repo, result) if getattr(args, "compact", False) else result
        print(json.dumps(output, ensure_ascii=False))
        if args.command == "send":
            if not result["all_sent"]:
                return 1
            if getattr(args, "collect", False) and not result.get("all_collected", False):
                return 1
        elif args.command == "collect" and not result["all_collected"]:
            return 1
        elif args.command == "followup":
            if not result["all_sent"]:
                return 1
            if getattr(args, "collect", False) and not result.get("all_collected", False):
                return 1
        elif args.command == "verify" and not result["verification"]["passed"]:
            return 1
    except (handoff.HandoffError, OSError, ValueError) as error:
        print(f"web-handoff browser: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
