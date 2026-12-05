---
name: web-handoff
description: 通过 Chrome 后台扩展与 1-8 编号彩色标签页组（零抢焦点）向已登录的 Gemini、ChatGPT、Grok 会话并发拆分派单，支持原生截图/PDF/超16KB大文件后台上传、零额度本地代码切片、Markdown 与候选补丁回收、原会话多轮追问与本地验证闭环；附带 Antigravity 图形化工作台。
---

# Web Handoff

Use the scripts next to this `SKILL.md`. Resolve their absolute paths from the installed skill. Run them with Python 3.9+ on macOS or Linux and pass the user's actual Git checkout with `--repo`. Keep arguments as separate values. Never put secrets in a prompt or a project file.

## Antigravity Quota-Saving Playbook (MANDATORY for multi-group tasks)

To minimize Antigravity token usage and wall-clock time when orchestrating big tasks across 2–8 web sessions:

1. **Zero-token local file slicing & automatic native attachment upload**:
   - Do **NOT** read full source files into your own context just to copy them into prompts.
   - Write a tiny temporary `--tasks-file` JSON specifying relative paths or line ranges (`"context_files": ["Sources/ImageCache.swift:1-80"]`, `"shared_context_files": [...]`, `"include_git_diff": true`), or attach screenshots / PDFs / large files via `--attach FILE` / `"attachments": [...]` / `"shared_attachments": [...]`.
   - `browser_handoff.py` slices small snippets locally at **0 Antigravity tokens**, and **automatically promotes** any binary/image/PDF file or full text file **`> 16 KB`** in `context_files` to a native file attachment (chunked over Native Messaging and injected via `DataTransfer` / synthetic drop / paste in the background Chrome tab — zero OS file dialog, zero truncation!).
2. **One-shot parallel dispatch + collection (`--collect --wait 240 --compact`)**:
   - Never burn 4–6 separate LLM turns polling `collect` one by one.
   - Use a single call: `browser_handoff.py send --repo PROJECT --tasks-file TASKS.json --current-accounts --collect --wait 240 --compact`.
   - `send` dispatches all background Chrome Tab Groups (`1`–`8`) **concurrently** (`ThreadPoolExecutor`), polls them **concurrently** with adaptive backoff, and returns a ~400-byte compact JSON pointing to `summary.md` and passing diff candidates.
   - Use `"auto_subtasks": [{"service": "gemini", ...}, {"service": "chatgpt", ...}]` in `TASKS.json` when you want automatic assignment to idle Chrome groups `1`–`8`.
3. **Read `summary.md` + passing diffs first, not raw web essays**:
   - Subtasks automatically append a concise output contract (`"concise": true` by default) to strip web fluff.
   - After collection, read ONLY `summary_path` (`summary.md`) and the `applicable_patches` that already passed `git apply --check`. Open full `replies/*.md` files only when deeper analysis is needed.
4. **Use the Graphical Workbench (`open_workbench`) when helpful**:
   - This plugin bundles the `antigravity-web-handoff_web-handoff-ui` MCP App (side pane `+` → **Web Handoff**, or left sidebar **Web Handoff**) with 2 focused views (**工作台** with 1–8 group cards + Cmd+V screenshot paste / file drag-drop, and **结果与补丁** with live 3s polling, syntax-highlighted diff preview, 1-click patch apply/revert, and local verification).

## Background Chrome Tab Groups (1–8, Zero Focus Stealing)

- Check connection & 1–8 group state: `browser_handoff.py chrome-status` (or `chrome-setup` to register the Native Messaging host).
- Manage groups: `browser_handoff.py chrome-groups --init 1-4` / `--init 1-8` / `--list` / `--focus N` / `--collapse-all` / `--close N`.
- Target syntax: `chrome/1/gemini`..`chrome/8/grok` (shorthand `1/gemini`, `2/chatgpt`, `7/grok`). Bare `chrome/gemini`, `chrome/chatgpt`, `chrome/grok` default to groups `1`, `2`, `3`.
- Attachments on Round 1 or Round `2+`: pass repeatable `--attach FILE` (up to 8 files per turn, `<= 12 MB` per file) on `start`, `plan`, `send`, or `followup`.
- Completion guarantee: background DOM collection requires no active Stop button, turn-level Copy toolbar rendered, and 1.2s stability across consecutive DOM snapshots. Timeout during streaming returns `"generating"`, never truncated partial text.
- Local verification & targeted in-thread follow-up:
  - `browser_handoff.py verify --repo PROJECT --job-id JOB --target chrome/2/chatgpt -- <cmd args...>`
  - On failure, pass the generated trimmed `followup_brief_path` to `followup --repo PROJECT --job-id JOB --target chrome/2/chatgpt --brief BRIEF --collect --wait 120` (or pass `--auto-followup --collect` to `verify`).
  - Reconcile `uncertain` sends with `reconcile` before any retry; never auto-failover to another group/account.

Read [WEB.md](WEB.md) for full CLI flags, native attachment rules, Tab Group color map, and candidate manifest format.
