# Web Handoff for Antigravity

把一条问题发到你指定的 Gemini、ChatGPT 或 Grok 网页会话。Web Handoff 核对浏览器、站点和账号，记录每个目标的发送结果。各站答案留在自己的聊天中。

## 安装

[下载 Web Handoff 1.1.0-beta.2（macOS）](https://github.com/guogxy/antigravity-web-handoff/releases/download/v1.1.0-beta.2/Web-Handoff-macOS.zip)。解压整个 ZIP 后双击 **Install.command**。也可以用 Antigravity CLI 安装。

```sh
agy plugin install https://github.com/guogxy/antigravity-web-handoff
```

安装后，在 Antigravity 打开本地 Git 项目并新建对话，输入 `/web-handoff`。脚本需要 Git 和 Python 3.9 或更新版本。外部浏览器模式还需要 macOS、可用的 Swift 工具链，以及系统授予 Antigravity 运行环境的辅助功能权限。Web Handoff 使用独立的插件目录和命令，可与原版 `/ios-handoff` 一起安装。[安装包与发布说明](https://github.com/guogxy/antigravity-web-handoff/releases/tag/v1.1.0-beta.2)

## 派单

在 Antigravity 打开一个 Git 项目，把问题和浏览器写在同一条命令里。

> /web-handoff 把「Swift actor 为什么会在 await 期间重入？」发给 Safari 和 Chrome 里当前登录的 Gemini 和 ChatGPT。

选好常用账号后，可以把这四处设为本机默认目标，之后只需输入 `/web-handoff 你的问题`。也可以只点名一处，例如“发给 Safari 的 Gemini”。插件在 Mac 上逐个操作已登录的网页，按目标返回发送回执。收到问题后各站可以并行生成答案。使用“试派”可先预览。Grok 网页仍由用户手动提交。[操作手册与故障恢复](skills/web-handoff/WEB.md)

## 1.1.0-beta.1 实测

2026-12-04 在 macOS 上安装了独立插件，并在 Antigravity 2.36.0 的新会话中确认能够发现 `/web-handoff`。用同一个算术问题验证发送，每个目标附有独立标记。验证依据是新对话中可见的己方消息。

| 浏览器 | Gemini | ChatGPT | 这次使用的通道 |
| --- | --- | --- | --- |
| Safari | 已发送 | 已发送 | Codex 宿主的 macOS 辅助功能，配合已安装插件的账本 |
| Chrome | 已发送 | 已发送 | Codex 宿主的外部 Chrome 工具，配合已安装插件的账本 |
| Antigravity 内置 | 已打开，未登录 | 已打开，未登录 | Antigravity 桌面会话调用内置浏览器子代理 |

Safari 与 Chrome 在各站使用了相同的账号，测试覆盖四个发送位置。此次 Antigravity 会话没有外部 Safari 控制工具；其外部 Chrome DevTools MCP 调用 `list_pages` 在 60 秒后超时。要从 Antigravity 单独复现前两行，需要先连通相应工具。Grok 消费网页的手动发送和签名 Webhook 未包含在这次实测中。

## 可选云端流程

已有 Gemini Tasks 或 Grok Automations 的用户可继续通过 Gmail 或 Grok 签名 Webhook 派发 GitHub Issue，并收取 Google Docs 报告。该流程兼容原版的本地作业，云端连接需在 Web Handoff 中单独设置。[云端设置](skills/web-handoff/SETUP.md) · [MCP 与触发规则](TRIGGER_RULES.md)

## English

Install Web Handoff, open a Git project in Antigravity, and invoke `/web-handoff`. Name the browser, provider, and account for each destination. A trial previews the handoff locally. [Browser workflow](skills/web-handoff/WEB.md)

## 日本語

Web Handoff をインストールし、Antigravity で Git プロジェクトを開いて `/web-handoff` を実行します。送信先ごとにブラウザ、サービス、アカウントを指定します。試行ではローカルで送信内容を確認できます。[ブラウザ連携手順](skills/web-handoff/WEB.md)

项目源自 [Antigravity iOS Workflow](https://github.com/guogxy/antigravity-ios-workflow)，其中的协作指南和初版模板来自 Gemini Canvas 与配置包。[三语指南](https://guogxy.github.io/antigravity-web-handoff/) · [MIT License](LICENSE)
