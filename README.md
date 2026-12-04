# Web Handoff for Antigravity

把开发任务拆分或发送到你指定的 Gemini、ChatGPT 或 Grok 网页会话，自动收回完整 Markdown 答复并提取为候选补丁，在本地运行编译与测试验证，失败时定向追问原网页会话。

## 安装

[下载 Web Handoff（macOS）](https://github.com/guogxy/antigravity-web-handoff/releases/latest/download/Web-Handoff-macOS.zip)。解压整个 ZIP 后双击 **Install.command**。也可以用 Antigravity CLI 安装：

```sh
agy plugin install https://github.com/guogxy/antigravity-web-handoff
```

安装后，在 Antigravity 打开本地 Git 项目并新建对话，输入 `/web-handoff`。脚本需要 Git 和 Python 3.9+；外部 Safari / Chrome 自动收发与追问需要 macOS、可用的 `/usr/bin/swift`，以及在「系统设置 → 隐私与安全性 → 辅助功能」中授予 **Antigravity** 权限。Web Handoff 使用独立的插件目录和命令，可与原版 `/ios-handoff` 并行安装。

## 闭环用法（拆题 → 并行派单 → 回收候选补丁 → 本地验证 → 原会话追问）

在 Antigravity 打开一个 Git 项目，既可以把同一问题发往多处，也可以让 Antigravity 按职责拆分任务闭环执行：

> `/web-handoff 审查图片缓存的并发问题：让 Safari 的 Gemini 查 await 前后的竞态风险，让 Chrome 的 ChatGPT 设计复现测试，收回两份结果并在本地跑测试验证。`

- **独立子任务**：支持 `--subtask TARGET=QUESTION` 与 `--tasks-file`，为每个浏览器会话指定独立角色、上下文文件与验收条件。
- **防截断回收与候选补丁隔离**：等待网页端生成完毕（无活动停止按钮、出现回复复制栏且文本稳定）后无损读取 Markdown 并恢复系统剪贴板；代码块与 unified diff 自动存入 `.git/ios-handoff/` 下的候选目录（自动执行只读 `git apply --check`），绝不盲目覆盖工程源码。
- **本地验证与原会话追问**：通过 `verify` 运行本地 `swift test` / `xcodebuild` / 单元测试，失败时自动生成精简报错简报，用 `followup` 发回原网页对话（`Round: 2+`）继续迭代。
- **安全防重发**：发送中断记为 `uncertain`，通过 `reconcile` 只读核对原对话消息，不自动换号重发。详细命令见 [操作手册与闭环指南](skills/web-handoff/WEB.md)。

## 可选云端流程

已有 Gemini Tasks 或 Grok Automations 的用户可继续通过 Gmail 或 Grok 签名 Webhook 派发 GitHub Issue，并收取 Google Docs 报告。[云端设置](skills/web-handoff/SETUP.md) · [MCP 与触发规则](TRIGGER_RULES.md)

## English

Install Web Handoff, open a Git project in Antigravity, and invoke `/web-handoff`. Split engineering tasks across signed-in Safari/Chrome Gemini and ChatGPT sessions, collect completed Markdown replies as isolated candidate patches, run local verification commands, and send targeted error follow-ups in the same conversation thread. [Browser workflow](skills/web-handoff/WEB.md)

## 日本語

Web Handoff をインストールし、Antigravity で Git プロジェクトを開いて `/web-handoff` を実行します。Safari / Chrome のログイン済み Gemini・ChatGPT セッションへサブタスクを振り分け、完了した Markdown 回答を候補パッチとして回収し、ローカル検証と同一スレッドでの追加質問まで一貫して行えます。[ブラウザ連携手順](skills/web-handoff/WEB.md)

项目源自 [Antigravity iOS Workflow](https://github.com/guogxy/antigravity-ios-workflow)。[三语指南](https://guogxy.github.io/antigravity-web-handoff/) · [MIT License](LICENSE)
