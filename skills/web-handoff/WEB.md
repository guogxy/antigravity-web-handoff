# 网页即时派单与闭环验证

在 Antigravity 打开一个本地 Git 项目，可以用 `/web-handoff` 把任务拆分给多个已登录的外部浏览器（Safari、Chrome）或内置浏览器会话，并行生成后自动收回完整 Markdown 答复、提取候选补丁、在本地跑编译/测试验证，并在测试失败时把关键报错定向追问回原网页对话。

## 一句话闭环示例

> `/web-handoff 审查图片缓存的并发问题：让 Safari 的 Gemini 找出 await 前后的竞态，让 Chrome 的 ChatGPT 设计能复现竞态的测试，收回两份结果并在本地跑测试验证。`

常用同一组账号时，可说「`/web-handoff 把 Safari 和 Chrome 中的 Gemini、ChatGPT 设为这台 Mac 的默认发送目标`」。之后输入 `/web-handoff 你的问题` 即可发往默认目标；点名具体目标或传入子任务（`--subtask` / `--tasks-file`）会覆盖本条消息的默认选择。

插件通过 Antigravity 自己的终端调用本机 Swift + macOS 辅助功能桥接程序（`/usr/bin/swift`）。首次使用时需在 macOS「系统设置 → 隐私与安全性 → 辅助功能」中开启 **Antigravity**。可用 `browser_handoff.py doctor` 只读检查权限状态，或在用户要求初始化时运行 `doctor --request-permission` 唤起系统授权提示。

## 支持的目标与账号绑定

| 浏览器 | Gemini | ChatGPT | Grok |
| --- | --- | --- | --- |
| Safari | `safari/gemini` | `safari/chatgpt` | `safari/grok` |
| Chrome | `chrome/gemini` | `chrome/chatgpt` | `chrome/grok` |
| Antigravity 内置 | `antigravity/gemini` | `antigravity/chatgpt` | `antigravity/grok` |

- **外部原生自动通道**：`safari/gemini`、`safari/chatgpt`、`chrome/gemini`、`chrome/chatgpt` 支持本机自动派单（`send`）、原会话定位与 Markdown 回收（`collect`）、多轮追问（`followup`）与回执核对（`reconcile`）。
- **内置浏览器与手动通道**：`antigravity/*` 由 Antigravity 内置浏览器子代理操作；`*/grok` 普通网页支持 `copy` 剪贴板交接或官方签名 Webhook，拿到回复后可通过 `import-reply` 接入同一套候选补丁与本地验证账本。
- **绑定与当前账号**：使用固定账号时先运行 `bind` 记录页面可见标识（如邮箱）；明确使用当前已登录账号时传入 `--current-accounts`。

```sh
python3 "$SCRIPT" bind --repo "$PROJECT" --target safari/gemini --identity 'review-a@example.invalid'
```

## 1. 按子任务拆题派单（`start` / `plan` / `send`）

除向多处发送同一问题（`--question` / `--brief`）外，可通过 `--subtask TARGET=QUESTION` 或 `--tasks-file JSON_PATH` 为不同目标分配独立职责、上下文文件与验收标准：

```json
{
  "question": "审查图片缓存的并发问题",
  "subtasks": {
    "safari/gemini": {
      "role": "并发契约与竞态分析",
      "question": "检查 Sources/ImageCache.swift 在 await 前后的状态假设，指出可能的重入时序。",
      "context_files": ["Sources/ImageCache.swift"],
      "inline_files": true,
      "acceptance": "给出重入发生点、触发顺序和最小修复约束。"
    },
    "chrome/chatgpt": {
      "role": "并发复现测试设计",
      "question": "针对 Sources/ImageCache.swift 设计能稳定复现竞态的单元测试。",
      "context_files": ["Sources/ImageCache.swift"],
      "inline_files": true,
      "acceptance": "提供完整可编译的测试代码代码块。"
    }
  }
}
```

```sh
# 仅本地预览拆分计划（不打开网页、不发送）
python3 "$SCRIPT" start --repo "$PROJECT" --tasks-file "$TASKS_JSON" --current-accounts

# 依次向各浏览器发送（各站随后并行生成回复），并等待回收全部 Markdown 回复
python3 "$SCRIPT" send --repo "$PROJECT" --tasks-file "$TASKS_JSON" \
  --current-accounts --collect --wait 180
```

## 2. 回收完整 Markdown 与提取候选补丁（`collect` / `import-reply`）

也可以先运行不带 `--collect` 的 `send`，等各网页并行思考时在本地准备环境，随后运行 `collect`：

```sh
python3 "$SCRIPT" collect --repo "$PROJECT" --job-id "$JOB_ID" --wait 180
```

- **防半截截断机制**：桥接程序会定位含匹配 `Job ID`、`Target`（及对应 `Round`）的原对话标签页（若标签页已关闭且保存了会话 URL，则重新打开并校验首轮标记），确认页面不存在活动的 `Stop` 按钮、助手回复底部已出现本轮 `Copy` 按钮，且连续两次采样文本稳定后才判定完成。若超时仍在生成，返回 `"status": "generating"`（退出码 `1`），绝不把半截输出记为成功。
- **无损 Markdown 与剪贴板恢复**：优先调用该轮回复底部的原生复制控件读取完整 Markdown（保留代码块语言标记、缩进与表格），读取后立即恢复系统剪贴板原有内容；若控件未更新剪贴板则回退到无障碍结构化提取。
- **候选补丁隔离存储（不直接覆盖源码）**：
  - 原始回复保存在 `.git/ios-handoff/browser-jobs/<JOB_ID>/replies/<target>-round-<N>.md`（不会污染 Git 工作区）。
  - 回复中的代码块与 diff 自动提取到 `.git/ios-handoff/browser-jobs/<JOB_ID>/candidates/<target>/round-<N>/` 并生成 `manifest.json`；若是 unified diff，会自动附带只读 `git apply --check` 预检结果。由 Antigravity 核对 `base_sha` 后再决定如何应用到工程文件。
- **导入其他来源回复**：内置浏览器或手动复制的回复可通过 `import-reply` 纳入同一套流程：

```sh
python3 "$SCRIPT" import-reply --repo "$PROJECT" --job-id "$JOB_ID" \
  --target antigravity/gemini --reply-file "$REPLY_MD"
```

## 3. 本地编译/测试验证与原会话多轮追问（`verify` / `followup`）

在本地应用候选改动或测试代码后，用 `verify` 执行真实构建或测试命令（在 `--` 之后传入命令参数）：

```sh
python3 "$SCRIPT" verify --repo "$PROJECT" --job-id "$JOB_ID" \
  --target chrome/chatgpt -- swift test
```

- 验证结果与完整输出记录在 `.git/ios-handoff/.../verifications/verify-<N>.log`，并写入作业 `status`。
- 若命令失败（退出码非 0 或超时），`verify` 会自动提炼关键报错行，生成精简的追问简报 `verify-<N>-followup.md`。
- 用 `followup` 将报错发回**同一个网页会话**（自动附带 `Round: 2`、`Round: 3` 等轮次标记，核对原会话首轮标记且确保不覆盖草稿），并可直接回收新一轮修正方案：

```sh
python3 "$SCRIPT" followup --repo "$PROJECT" --job-id "$JOB_ID" \
  --target chrome/chatgpt --brief "$FOLLOWUP_MD" --collect --wait 120
```

也可以在 `verify` 时显式加上 `--auto-followup --collect --wait 120`，在本地测试失败时一步完成原会话追问与新回复回收。

## 4. 异常恢复与防重发（`reconcile` / `copy` / `status`）

- `sent` 表示已确认发出，`not-sent` 表示确认未发出（可安全重试），`uncertain` 表示点击发送后缺少确认回执。
- **禁止自动换号重发 `uncertain` 任务**，以免同一任务重复执行。运行中断或出现 `uncertain` 时，先运行 `reconcile` 在已打开标签页或已记录的会话 URL 中只读核对己方消息：

```sh
python3 "$SCRIPT" reconcile --repo "$PROJECT" --job-id "$JOB_ID" --target safari/gemini
python3 "$SCRIPT" status --repo "$PROJECT" --job-id "$JOB_ID"
```

若页面中存在匹配本轮 `Job ID`、`Target`、`Round` 的消息，`reconcile` 会自动将状态更新为 `sent`，随后即可直接 `collect` 收取回复；若确认页面未收到且加传 `--mark-not-sent`，才会重置为 `not-sent` 允许重发。
