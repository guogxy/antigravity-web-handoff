---
name: web-handoff
description: 向 Safari、Chrome 或 Antigravity 中已登录的 Gemini、ChatGPT、Grok 会话拆分或发送任务，回收完整 Markdown 回复与候选补丁，支持原会话多轮追问与本地编译/测试验证闭环；兼容云端 Issue 与 Google Docs 报告流程。
---

# Web Handoff

Use the scripts next to this `SKILL.md`. Resolve their absolute paths from the installed skill. Run them with Python 3.9+ on macOS or Linux and pass the user's actual Git checkout with `--repo`. Throughout this guide `browser_handoff.py`, `workflow.py`, `handoff.py`, and `connected_apps.py` refer to files inside this skill's `scripts/` directory. Keep arguments as separate values. Never put secrets in a prompt or a project file.

## Browser closed-loop workflow (Split → Send → Collect → Verify → Follow up)

1. **Split tasks or send a single question (`send` / `start`)**:
   - For a single question to external Safari or Chrome on macOS, run `browser_handoff.py send --repo PROJECT --question TEXT` (uses saved defaults on this Mac when no `--target` is named; explicit `--target` or `--subtask` replaces defaults for that turn). Pass `--current-accounts` when targeting currently signed-in accounts without saved bindings.
   - When the user gives an engineering task that benefits from distinct perspectives (e.g. concurrency audit + reproduction test design), decompose it into per-target subtasks with `--subtask TARGET=QUESTION` or `--tasks-file JSON_PATH` (`{"question": "...", "subtasks": {"safari/gemini": {"role": "...", "question": "...", "context_files": [...], "acceptance": "..."}, ...}}`). Include only minimal approved context files inside `--repo`.
   - For a preview/trial request, run `start` or `plan` only and stop before transmitting.
2. **Collect complete Markdown replies & candidate patches (`collect` / `import-reply`)**:
   - Dispatch ready targets first so web models generate in parallel, then collect with `browser_handoff.py collect --repo PROJECT --job-id JOB --wait 180` (or pass `--collect --wait 180` directly to `send`). For embedded Antigravity browser or manual targets, save the reply Markdown to a temporary file and run `browser_handoff.py import-reply --repo PROJECT --job-id JOB --target TARGET --reply-file FILE`.
   - `collect` verifies there is no active Stop button, confirms the assistant turn's completion toolbar (`Copy`) and text stability, and restores the macOS clipboard after reading lossless Markdown. If a target returns `"status": "generating"` on timeout, never treat partial text as complete — report that it is still generating and re-run `collect` when ready.
   - Replies are stored in `.git/ios-handoff/.../replies/` and fenced code/diff blocks are extracted into `.git/ios-handoff/.../candidates/` (unified diffs include a read-only `git apply --check` result). Never blindly overwrite project files with the longest code block; inspect candidates against `base_sha` before applying changes intentionally.
3. **Verify locally & follow up in the same conversation (`verify` / `followup` / `reconcile`)**:
   - Run local builds or tests via `browser_handoff.py verify --repo PROJECT --job-id JOB [--target TARGET] -- <command args...>`.
   - When verification fails, `verify` writes a concise `followup_brief_path` containing only the command, exit code, and trimmed error lines. Send targeted errors back to the originating web chat with `browser_handoff.py followup --repo PROJECT --job-id JOB --target TARGET --brief BRIEF_FILE --collect --wait 120` (or pass `--auto-followup --collect` to `verify`).
   - Never auto-failover an `uncertain` submission to another account (which risks duplicate execution). Reconcile an `uncertain` target first with `browser_handoff.py reconcile --repo PROJECT --job-id JOB --target TARGET`.

Read [WEB.md](WEB.md) for full CLI flags, target tables, candidate manifest structure, and recovery rules.

## Setup

For a bare `/web-handoff`, run `browser_handoff.py doctor` from this Antigravity session and show how to name browsers/sites or run a split-task closed loop. If `doctor` reports macOS Accessibility is disabled, explain enabling **System Settings → Privacy & Security → Accessibility → Antigravity** (during requested setup you may run `doctor --request-permission` to surface the macOS prompt; the user decides whether to grant it). Save defaults with `browser_handoff.py defaults --target ...` only at the user's request.

For `/web-handoff 初始化`, run `workflow.py doctor --repo PROJECT` and follow [SETUP.md](SETUP.md) for the optional asynchronous Gmail / Google Drive / Grok signed-webhook routes.

## Cloud / Issue workflow (Prepare, dispatch, sync)

1. Prefer an existing GitHub issue (`gh issue view ISSUE_URL --json title,body,url`); create one only when requested. Keep private code minimal and approved.
2. Run `workflow.py prepare --repo PROJECT --issue-url ISSUE_URL --brief BRIEF_FILE` to pin `job_id` and `base_sha`. Stop here if only preparing/previewing.
3. Dispatch via `workflow.py dispatch --repo PROJECT --job-id JOB` (preview first with `--dry-run`) or connected-apps tools in [SETUP.md](SETUP.md). Reconcile ambiguous sends before any retry.
4. Check or collect async Google Docs reports with `workflow.py status` / `workflow.py sync` (or `/schedule` for bounded polling), compare `base_sha` with `HEAD`, and verify locally with Xcode / project tests before posting conclusions back to the Issue.
