---
name: web-handoff
description: 通过 Chrome 后台扩展与 1-8 编号彩色标签页组（零抢焦点）向已登录的 Gemini、ChatGPT、Grok 会话并发拆分派单，零额度本地切片注入代码，回收完整 Markdown 与汇总摘要/候选补丁，支持原会话多轮追问与本地验证闭环；附带 Antigravity 图形化工作台。
---

# Web Handoff

Use the scripts next to this `SKILL.md`. Resolve their absolute paths from the installed skill. Run them with Python 3.9+ on macOS or Linux and pass the user's actual Git checkout with `--repo`. Keep arguments as separate values. Never put secrets in a prompt or a project file.

## Antigravity Quota-Saving Playbook (MANDATORY for multi-group tasks)

To minimize Antigravity token usage and wall-clock time when orchestrating big tasks across 2–8 web sessions:

1. **Zero-token local file slicing — never paste large files yourself**:
   - Do **NOT** read full source files into your own context just to copy them into prompts.
   - Instead write a tiny temporary `--tasks-file` JSON specifying only relative paths or line ranges (`"context_files": ["Sources/ImageCache.swift:1-80"]`, `"shared_context_files": [...]`, or `"include_git_diff": true`, `"max_context_chars": 16000`). `browser_handoff.py` slices and packs those files locally at **0 Antigravity tokens**.
2. **One-shot parallel dispatch + collection (`--collect --wait 240 --compact`)**:
   - Never burn 4–6 separate LLM turns polling `collect` one by one.
   - Use a single call: `browser_handoff.py send --repo PROJECT --tasks-file TASKS.json --current-accounts --collect --wait 240 --compact`.
   - `send` dispatches all background Chrome Tab Groups (`1`–`8`) **concurrently** (`ThreadPoolExecutor`), polls them **concurrently** with adaptive backoff, and returns a ~400-byte compact JSON pointing to `summary.md` and passing diff candidates.
   - Use `"auto_subtasks": [{"service": "gemini", ...}, {"service": "chatgpt", ...}]` in `TASKS.json` when you want automatic assignment to idle Chrome groups `1`–`8`.
3. **Read `summary.md` + passing diffs first, not raw web essays**:
   - Subtasks automatically append a concise output contract (`"concise": true` by default) to strip web fluff.
   - After collection, read ONLY `summary_path` (`summary.md`) and the `applicable_patches` that already passed `git apply --check`. Open full `replies/*.md` files only when deeper analysis is needed.
4. **Use the Graphical Workbench (`open_workbench`) when helpful**:
   - This plugin bundles the `antigravity-web-handoff_web-handoff-ui` MCP App (side pane `+` → **Web Handoff**, or left sidebar **Web Handoff**) for visual 1–8 group control, diff inspection, and local verification.

## Primary Mode: Background Chrome Tab Groups (1–8, Zero Focus Stealing)

- Check connection & 1–8 group state: `browser_handoff.py chrome-status` (or `chrome-setup` to register Native Messaging host).
- Manage groups: `browser_handoff.py chrome-groups --init 1-4` / `--init 1-8` / `--list` / `--focus N` / `--collapse-all` / `--close N`.
- Target syntax: `chrome/1/gemini`..`chrome/8/grok` (shorthand `1/gemini`, `2/chatgpt`). Bare `chrome/gemini` & `chrome/chatgpt` auto-route to the background Chrome bridge when connected.
- Completion guarantee: background DOM collection requires no active Stop button, turn-level Copy toolbar rendered, and 1.2s stability across consecutive DOM snapshots. Timeout during streaming returns `"generating"`, never truncated partial text.
- Local verification & targeted in-thread follow-up:
  - `browser_handoff.py verify --repo PROJECT --job-id JOB --target chrome/2/chatgpt -- <cmd args...>`
  - On failure, pass the generated trimmed `followup_brief_path` to `followup --repo PROJECT --job-id JOB --target chrome/2/chatgpt --brief BRIEF --collect --wait 120` (or pass `--auto-followup --collect` to `verify`).
  - Reconcile `uncertain` sends with `reconcile` before any retry; never auto-failover to another group/account.

Read [WEB.md](WEB.md) for full CLI flags, Tab Group color map, candidate manifest format, and optional Safari/cloud fallback ([SETUP.md](SETUP.md)).
