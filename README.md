# Web Handoff for Antigravity

专为 **Antigravity** 打造的多网页 AI 协同插件（内置 **Antigravity 图形化 MCP App 工作台** + **Chrome MV3 1–8 编号彩色标签页组后台扩展**）。在不抢焦点、不弹窗口、不污染剪贴板的前提下，将大型开发任务**真并发**拆分给已登录的 Gemini、ChatGPT、Grok 网页会话，零额度本地切片注入源码、无损回收 Markdown 与候选补丁，并在本地完成编译/测试与原会话多轮追问闭环。

## 核心特性

- **Antigravity 图形化工作台（MCP App）**：内置侧边栏 `+ → Web Handoff` 与左侧全屏导航入口，支持自适应深浅主题，提供 **1–8 分组矩阵**、**可视化拆题派单**、**高亮 Diff 候选补丁查看与本地验证**、**架构流程图**四个视图。
- **纯后台零打扰（1–8 彩色标签页组）**：通过 Chrome MV3 扩展 + Native Messaging 本地桥接，用 `active: false` 在 `1`（蓝）到 `8`（红）八个可折叠标签页组内静默完成建页/复用、账号校验、输入发送与 DOM 转 Markdown 回收。
- **高性能并发 & 大幅节省 Antigravity 额度**：
  - **并发派单与并发回收**：`ThreadPoolExecutor` 同时驱动多路后台分组，4–8 路同时提交并采用自适应退避并发轮询；自动复用同组空闲空白页减少内存占用。
  - **零额度本地代码切片**：`context_files` 支持行号切片（如 `Sources/ImageCache.swift:1-60`）、`shared_context_files`、`include_git_diff` 和 `max_context_chars` 预算上限，由本地脚本直接读取打包，Antigravity 无需把源码读进自身上下文。
  - **去废话契约 + 本地汇总摘要（`summary.md` / `--compact`）**：子任务默认附带精简输出约束；回收后本地自动生成超精简 `summary.md`（各组 TL;DR + `git apply --check` 通过状态 + 补丁路径），一次把多轮轮询压缩为单次工具调用。
- **安全工程闭环**：防半截截断回收、候选补丁隔离存入 `.git/ios-handoff/`（绝不盲目覆盖源码）、`verify` 本地测试失败自动提炼报错并支持 `followup` 带着 `Round: 2+` 回到原标签页追问、`uncertain` 阻断防重发。

## 快速安装与启用

1. **安装 Antigravity 插件**（自动安装图形工作台并注册本机 Chrome Native Messaging 宿主）：
   - 下载并解压后双击 **`Install.command`**，或运行：
     ```sh
     agy plugin install https://github.com/guogxy/antigravity-web-handoff
     python3 ~/.gemini/config/plugins/antigravity-web-handoff/skills/web-handoff/scripts/browser_handoff.py chrome-setup
     ```
2. **在 Chrome 一次性加载后台扩展**（仅需做一次，用于解锁 1–8 编号标签页组与零抢焦点后台运行）：
   - 打开 `chrome://extensions` → 开启右上角 **开发者模式** → 点击 **加载已解压的扩展程序** → 选择：
     `~/.gemini/config/plugins/antigravity-web-handoff/skills/web-handoff/chrome-extension`
3. **打开图形化工作台或使用 `/web-handoff`**：
   - 在 Antigravity 点击侧边栏 **`+` → `Web Handoff`** 或左侧导航栏 **`Web Handoff`** 即可打开图形界面；
   - 或在任意 Git 项目对话中直接输入：
     > `/web-handoff 把 ImageCache.swift 的并发审查拆给后台 1 号 Gemini 和 2 号 ChatGPT，回收 diff 并在本地跑测试验证。`

详细 CLI 参数与高级配置见 [后台 1–8 分组操作手册](skills/web-handoff/WEB.md) · [可选云端 Gmail/Webhook 流程](skills/web-handoff/SETUP.md)。

## English

Web Handoff ships a graphical Antigravity MCP App workbench alongside a zero-focus-stealing Chrome MV3 background extension managing numbered Tab Groups `1`–`8`. It dispatches subtasks concurrently across signed-in Gemini, ChatGPT, and Grok tabs, slices local repo files by line range (`path:start-end`) without spending Antigravity tokens, collects stable DOM-to-Markdown replies into isolated candidate patches with `git apply --check`, generates a compact local `summary.md` digest (`--compact`), and closes the loop with local `verify` runs and in-thread `Round: 2+` follow-ups. [Workflow Guide](skills/web-handoff/WEB.md) · [MIT License](LICENSE)
