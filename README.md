# Web Handoff for Antigravity

把一条问题发到你指定的 Gemini、ChatGPT 或 Grok 网页会话。Web Handoff 核对浏览器、站点和账号，记录每个目标的发送结果。各站答案留在自己的聊天中。

## 安装

[下载 Web Handoff 1.1.0-beta.1（macOS）](https://github.com/guogxy/antigravity-web-handoff/releases/download/v1.1.0-beta.1/Web-Handoff-macOS.zip)。解压整个 ZIP 后双击 **Install.command**。也可以用 Antigravity CLI 安装。

```sh
agy plugin install https://github.com/guogxy/antigravity-web-handoff
```

安装后，在 Antigravity 打开本地 Git 项目并新建对话，输入 `/web-handoff`。脚本需要 Git 和 Python 3.9 或更新版本。Web Handoff 使用独立的插件目录和命令，可与原版 `/ios-handoff` 一起安装。[安装包与发布说明](https://github.com/guogxy/antigravity-web-handoff/releases/tag/v1.1.0-beta.1)

## 派单

在相应浏览器登录后，可以这样开始。

> /web-handoff 绑定 Safari 的 Gemini 和 Chrome 的 ChatGPT，核对各自已登录的账号。

> /web-handoff 网页试派到这两个目标。问题是“Swift actor 的可重入性会怎样影响图片缓存？”

> /web-handoff 把刚才试派的问题发给这两个目标。

试派生成本地预览。正式派单后，各站可同时生成答复。Safari、Chrome 和 Antigravity 内置浏览器有不同的控制渠道，取决于当前宿主的授权。Grok 消费网页由用户手动提交。网页派单只需本地 Git 项目，可直接问问题或从已有作业继续。[浏览器、账号与发送操作](skills/web-handoff/WEB.md)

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
