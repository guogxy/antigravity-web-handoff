---
name: web-handoff
description: 通过 Chrome 后台扩展与 1-8 编号彩色标签页组（零抢焦点）向已登录的 Gemini、ChatGPT、Grok 会话并发拆分派单，支持原生截图/PDF/超16KB大文件后台上传、结尾特定词（End Marker）精准收尾、MutationObserver 事件驱动异步自动回收与本地验证闭环；附带 Antigravity 图形化工作台。
---

# Web Handoff

Use the scripts next to this `SKILL.md`. Resolve their absolute paths from the installed skill. Run them with Python 3.9+ on macOS or Linux and pass the user's actual Git checkout with `--repo`. Keep arguments as separate values. Never put secrets in a prompt or a project file.

## Antigravity Quota-Saving Playbook (MANDATORY for multi-group tasks)

To minimize Antigravity token usage and wall-clock time when orchestrating big tasks across 2–8 web sessions:

1. **Zero-token local file slicing & automatic native attachment upload**:
   - Do **NOT** read full source files into your own context just to copy them into prompts.
   - Write a tiny temporary `--tasks-file` JSON specifying relative paths or line ranges (`"context_files": ["Sources/ImageCache.swift:1-80"]`, `"shared_context_files": [...]`, `"include_git_diff": true`), or attach screenshots / PDFs / large files via `--attach FILE` / `"attachments": [...]` / `"shared_attachments": [...]`.
   - `browser_handoff.py` slices small snippets locally at **0 Antigravity tokens**, and **automatically promotes** any binary/image/PDF file or full text file **`> 16 KB`** in `context_files` to a native file attachment (chunked over Native Messaging and injected via `DataTransfer` / synthetic drop / paste in the background Chrome tab — zero OS file dialog, zero truncation!).
2. **Non-blocking async dispatch + event-driven `wait` (never block on long Thinking models!)**:
   - **Recommended async flow**: run `browser_handoff.py send --repo PROJECT --tasks-file TASKS.json --current-accounts --compact` (without `--collect`). It dispatches all Chrome groups (`1`–`8`) in parallel, appends a unique per-turn end marker (`[[WH_END:<8hex>-r1]]`, customizable via `--end-marker` / `--strict-end-marker`), arms page-side `MutationObserver` watchers + `autoDiscardable: false` anti-sleep protection, and returns immediately in ~3s!
   - As each tab finishes and prints its end marker, Chrome pushes a `watch_event` over Native Messaging → `chrome_native_host.py` automatically saves the stripped Markdown, runs `git apply --check`, and updates `summary.md` in the background (even if Antigravity or the workbench is closed).
   - To wait asynchronously without polling Chrome DOM, run `browser_handoff.py wait --repo PROJECT --job-id JOB --timeout 900 --compact` as a background command (`run_command` with `WaitMsBeforeAsync: 500`), or use one-shot `send ... --collect --wait 240 --compact` for fast tasks.
   - Use `"auto_subtasks": [{"service": "gemini", ...}, {"service": "chatgpt", ...}]` in `TASKS.json` when you want automatic assignment to idle Chrome groups `1`–`8`.
3. **Read `summary.md` + passing diffs first, not raw web essays**:
   - Subtasks automatically append a concise output contract (`"concise": true` by default) to strip web fluff.
   - After collection, read ONLY `summary_path` (`summary.md`) and the `applicable_patches` that already passed `git apply --check`. Open full `replies/*.md` files only when deeper analysis is needed.
4. **Use the Graphical Workbench (`open_workbench`) when helpful**:
   - This plugin bundles the `antigravity-web-handoff_web-handoff-ui` MCP App (side pane `+` → **Web Handoff**, or left sidebar **Web Handoff**) with 2 focused views (**工作台** with 1–8 group cards + Cmd+V screenshot paste / file drag-drop, and **结果与补丁** with live 3s polling, syntax-highlighted diff preview, 1-click patch apply/revert, and local verification).

## Background Chrome Tab Groups (1–8, Zero Focus Stealing)

- Check connection & 1–8 group state: `browser_handoff.py chrome-status`. If disconnected, run **`browser_handoff.py chrome-launch`** to automatically register Native Messaging, launch a dedicated persistent Chrome profile (`~/.config/web-handoff/chrome-profile`), and load the extension via Chrome's official CDP `Extensions.loadUnpacked` in one shot (no Developer Mode or manual dragging!).
- Manage groups: `browser_handoff.py chrome-groups --init 1-4` / `--init 1-8` / `--list` / `--focus N` / `--collapse-all` / `--close N`.
- Target syntax: `chrome/1/gemini`..`chrome/8/grok` (shorthand `1/gemini`, `2/chatgpt`, `7/grok`), PLUS multi-account Google Gemini routing (`1/gemini` → `/app`, `2/gemini@u1` → `/u/1/app`, `3/gemini@u2` → `/u/2/app`, automatically adopting already-open blank Gemini tabs into numbered groups!). Bare `chrome/gemini`, `chrome/chatgpt`, `chrome/grok` default to groups `1`, `2`, `3`.
- Chrome Web Store & External Extensions pre-install: `browser_handoff.py chrome-cws-pack --out Web-Handoff-Chrome-Web-Store.zip` builds a CWS-compliant zip (strips dev `key`, validates 128px PNG icon); `chrome-setup --store-extension-id <32-char-id>` writes Chrome's official `External Extensions/<id>.json` (`external_update_url`) and authorizes the Store ID in `NativeMessagingHosts`.
- Attachments on Round 1 or Round `2+`: pass repeatable `--attach FILE` (up to 8 files per turn, `<= 12 MB` per file) on `start`, `plan`, `send`, or `followup`.
- Completion guarantee (End Marker + Event Push): prompts append a per-turn end marker (`[[WH_END:<8hex>-r<N>]]`, or custom `--end-marker` / `--strict-end-marker`). Page-side `MutationObserver` confirms completion immediately once the marker appears at the tail and streaming stops (stripping the marker cleanly from saved Markdown), with a 5s DOM-stability fallback if the model omits it (unless `--strict-end-marker` is set). CAPTCHA / rate-limit / login screens immediately push `status: "blocked"` alerts instead of hanging until timeout.
- Local verification & targeted in-thread follow-up:
  - `browser_handoff.py verify --repo PROJECT --job-id JOB --target chrome/2/chatgpt -- <cmd args...>`
  - On failure, pass the generated trimmed `followup_brief_path` to `followup --repo PROJECT --job-id JOB --target chrome/2/chatgpt --brief BRIEF --collect --wait 120` (or pass `--auto-followup --collect` to `verify`).
  - Reconcile `uncertain` sends with `reconcile` before any retry; never auto-failover to another group/account.

Read [WEB.md](WEB.md) for full CLI flags, native attachment rules, Tab Group color map, and candidate manifest format.
