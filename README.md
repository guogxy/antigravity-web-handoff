# Web Handoff for Antigravity

通过 **Chrome MV3 后台扩展 + 1–8 编号彩色标签页组**，让 Antigravity 在完全不抢前台焦点、不打断日常使用的前提下，把开发任务拆分给多个已登录的 Gemini、ChatGPT 和 Grok 网页标签页并行执行，自动收回完整 Markdown 答复并提取为候选补丁，在本地运行编译与测试验证，失败时定向追问原后台对话。

## 核心特点

- **纯后台零打扰**：基于 Chrome Native Messaging + `chrome.tabs` / `chrome.tabGroups` / `chrome.scripting`，所有新建标签页（`active: false`）、输入提交、等待生成、DOM 转 Markdown 回收和原会话追问全部在后台完成，不跳窗口、不抢键鼠、不污染系统剪贴板。
- **1–8 编号彩色标签页组**：仿照多会话分组工作台，提供 `1`（蓝）到 `8`（红）八个可折叠标签页组（目标写法 `chrome/1/gemini`..`chrome/8/grok` 或简写 `1/gemini`）。扩展弹窗内置 1–8 快捷网格，随时一键折叠或切到任意分组查看。
- **工程闭环（拆题 → 回收 → 候选补丁 → 本地验证 → 原会话追问）**：
  - 支持 `--subtask` / `--tasks-file` 为各分组分配独立职责、仓库内上下文文件与验收条件。
  - 防半截截断：确认无活动 Stop 按钮 + 复制栏出现 + 双次快照稳定后才记为完成。
  - 候选补丁隔离存入 `.git/ios-handoff/`（unified diff 自动执行只读 `git apply --check`），绝不盲目覆盖源码。
  - `verify` 跑本地构建/测试，失败自动生成精简报错简报，`followup` 直接在原后台标签页发 `Round: 2+` 追问。

## 安装与启用

1. 双击 **Install.command**（或用 `agy plugin install https://github.com/guogxy/antigravity-web-handoff` 安装后运行 `browser_handoff.py chrome-setup`），自动注册本机 Chrome Native Messaging 宿主。
2. 在 Chrome 打开 `chrome://extensions` → 开启右上角 **开发者模式** → 点击 **加载已解压的扩展程序** → 选择：
   `~/.gemini/config/plugins/antigravity-web-handoff/skills/web-handoff/chrome-extension`
3. 在 Antigravity 打开任意 Git 项目，输入：
   > `/web-handoff 用后台 Chrome 1 号分组 Gemini 查并发竞态、2 号分组 ChatGPT 写修复 diff，收回两份结果并在本地验证。`

详细命令与多轮恢复指南见 [后台 Chrome 1–8 分组操作手册](skills/web-handoff/WEB.md)。

## 可选云端与兼容流程

- 兼容原版 Gmail / Google Drive / Grok 签名 Webhook 云端研究流程（[SETUP.md](skills/web-handoff/SETUP.md)）。
- 兼容 Safari / Antigravity 内置浏览器以及 `import-reply` 手动导入流程。

## English

Install Web Handoff, load its bundled `chrome-extension/` once in `chrome://extensions`, and invoke `/web-handoff` in Antigravity. Dispatch subtasks silently to background Chrome Tab Groups `1`–`8` (`chrome/1/gemini` .. `chrome/8/grok`) without stealing focus or clipboard, collect stable Markdown replies as isolated candidate patches, run local verification commands, and send targeted in-thread follow-ups. [Browser workflow](skills/web-handoff/WEB.md)
