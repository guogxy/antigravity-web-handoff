---
name: web-handoff
description: 通过 Chrome 后台扩展与 1-8 编号彩色标签页组（零抢焦点）向已登录的 Gemini、ChatGPT、Grok 会话拆分或发送任务，回收完整 Markdown 回复与候选补丁，支持原会话多轮追问与本地编译/测试验证闭环；兼容云端 Issue/Docs 流程。
---

# Web Handoff

Use the scripts next to this `SKILL.md`. Resolve their absolute paths from the installed skill. Run them with Python 3.9+ on macOS or Linux and pass the user's actual Git checkout with `--repo`. Throughout this guide `browser_handoff.py`, `workflow.py`, `handoff.py`, and `connected_apps.py` refer to files inside this skill's `scripts/` directory. Keep arguments as separate values. Never put secrets in a prompt or a project file.

## Primary Mode: Background Chrome Tab Groups (1–8, Zero Focus Stealing)

Prefer the bundled **Chrome MV3 background extension + Native Messaging bridge** (`chrome-extension/`) so Chrome never pops to the foreground, never steals mouse/keyboard focus, and never overwrites the system clipboard.

1. **Check or initialize Chrome bridge (`chrome-status` / `chrome-setup` / `chrome-groups`)**:
   - Run `browser_handoff.py chrome-status` to check if Chrome is connected and inspect numbered Tab Groups `1`–`8`.
   - If the Native Messaging host manifest is missing, run `browser_handoff.py chrome-setup`. Instruct the user (once) to load the unpacked folder `<skill_dir>/chrome-extension` in `chrome://extensions` (Developer Mode → Load unpacked).
   - Manage numbered groups (`1` blue, `2` cyan, `3` green, `4` yellow, `5` orange, `6` pink, `7` purple, `8` red) with:
     - `browser_handoff.py chrome-groups --init 1-4` (or `1-8`) — creates collapsed background groups
     - `browser_handoff.py chrome-groups --list` — inspects group tabs and URLs
     - `browser_handoff.py chrome-groups --focus 2` — jumps to Group `2` ONLY when the user wants to view it
     - `browser_handoff.py chrome-groups --collapse-all` — collapses all numbered groups into compact pills
2. **Split & dispatch tasks silently in background groups (`send` / `start`)**:
   - Address specific numbered groups with `chrome/1/gemini`, `chrome/2/chatgpt`, `chrome/3/grok`, ..., `chrome/8/gemini` (shorthand `1/gemini`, `2/chatgpt` also accepted). Bare `chrome/gemini` and `chrome/chatgpt` automatically route to the background Chrome bridge when connected (groups `1` and `2`).
   - Decompose multi-angle engineering tasks via `--subtask 1/gemini="..." --subtask 2/chatgpt="..."` or `--tasks-file JSON_PATH` (`{"question": "...", "subtasks": {"chrome/1/gemini": {"role": "...", "question": "...", "context_files": [...], "acceptance": "..."}, ...}}`). Include only minimal approved files inside `--repo`.
   - Pass `--current-accounts` for signed-in Chrome profiles without saved bindings. For a preview/trial, run `start` or `plan` only and stop before transmitting.
3. **Collect complete Markdown replies & isolated candidate patches (`collect` / `import-reply`)**:
   - Dispatch all subtasks first so background tabs generate in parallel, then run `browser_handoff.py collect --repo PROJECT --job-id JOB --wait 180` (or pass `--collect --wait 180` to `send`).
   - Background DOM collection checks that no Stop button is active, the assistant turn has its turn-level Copy button rendered, and two consecutive DOM snapshots 1.2s apart match — never returning half-streamed output as complete. If still generating on timeout, it reports `"status": "generating"` so you can re-run `collect`.
   - Replies are stored in `.git/ios-handoff/.../replies/` and fenced code/diff blocks are extracted into `.git/ios-handoff/.../candidates/` (unified diffs include a read-only `git apply --check`). Never blindly overwrite tracked files with the longest code block.
4. **Verify locally & follow up in the exact background tab (`verify` / `followup` / `reconcile`)**:
   - Run local builds/tests via `browser_handoff.py verify --repo PROJECT --job-id JOB [--target chrome/2/chatgpt] -- <command args...>`.
   - On failure, `verify` generates a trimmed `followup_brief_path`. Send targeted errors back into the same background tab (`Round: 2+`) via `browser_handoff.py followup --repo PROJECT --job-id JOB --target chrome/2/chatgpt --brief BRIEF_FILE --collect --wait 120` (or `verify --auto-followup --collect`).
   - Never auto-failover an `uncertain` send to another account or group. Run `browser_handoff.py reconcile --repo PROJECT --job-id JOB --target TARGET` first.

Read [WEB.md](WEB.md) for full CLI flags, Tab Group color map, candidate manifest format, and optional Safari fallback.

## Setup & Optional Cloud/Issue Workflow

- For a bare `/web-handoff`, run `browser_handoff.py doctor` to show both Chrome background bridge status and optional Safari/macOS Accessibility status.
- Save defaults with `browser_handoff.py defaults --target chrome/1/gemini --target chrome/2/chatgpt ...` only at the user's request.
- For `/web-handoff 初始化` or async GitHub Issue + Gmail / Google Docs / Grok Webhook flows, run `workflow.py doctor --repo PROJECT` and follow [SETUP.md](SETUP.md).
