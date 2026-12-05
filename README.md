# Web Handoff for Antigravity (`v2.3.0`)

专为 **Antigravity** 打造的极简多网页 AI 协同插件：**Antigravity 图形化工作台（MCP App）** + **Chrome MV3 1–8 编号彩色标签页组后台扩展**。

全程**零抢焦点、不弹系统窗口、不污染剪贴板**，将大型开发任务**真并发**拆分给已登录的 Gemini、ChatGPT、Grok 网页会话；支持**原生截图 / PDF / 超 16 KB 大文件后台静默上传**与**零额度本地代码切片**，自动无损回收 Markdown 与通过 `git apply --check` 预检的候选补丁，并在工作台内完成一键应用/撤销、本地测试与原会话多轮追问闭环。

## 核心特性

- **极简双屏图形化工作台（MCP App）**：内置 Antigravity 侧边栏 `+ → Web Handoff` 与左侧全屏入口，原生适配深浅主题：
  - **工作台**：1–8 彩色分组卡片（点选参与派单、切换模型、一键预建/折叠/切入）+ 需求输入框（支持 **`Cmd+V` 直接粘贴截图**、**拖拽文件**或点击 **`📎 截图 / 文件`** 按钮）。
  - **结果与补丁**：基于事件推送的无限时长后台守候（无 135 秒轮询超时，即使关闭工作台也会自动落盘），支持结束词确认标识、限流/人机验证一键「切入处理」、`summary.md` 省额汇总预览、Diff 语法高亮与**一键应用 / 撤销候选补丁**。
- **事件驱动异步回收 + 结尾特定词精准收尾（彻底告别短轮询卡顿与思考停顿截断）**：
  - 派单默认在末尾追加每轮唯一结束暗号（如 `[[WH_END:a1b2c3d4-r1]]`，支持 `--end-marker` 自定义与 `--strict-end-marker` 严格模式），助手输出完毕命中即 350ms 内确认收尾并自动从保存的 Markdown 中剥离。
  - 扩展挂载页面侧 `MutationObserver` + `autoDiscardable: false` 防休眠，完成后通过 Native Messaging 主动推送给本地守护进程自动落盘与预检 diff，CLI 提供零轮询 `wait` 命令与非阻塞 `send`，长思考模型（Pro / Deep Research）不再卡死主会话。
- **原生后台附件上传（彻底解决截图与 >16 KB 长文件截断）**：
  - `chrome_native_host.py` 自动突破 Chrome 1 MiB Native Messaging 单帧上限（500 KB 自动分片、扩展侧无损重组），单文件支持最高 `12 MB`（单轮最多 8 个）。
  - 扩展通过 `DataTransfer` 注入 `<input type="file">` / 合成 `drop` / 合成 `paste` 实现**纯后台零弹窗上传**，并等待预览芯片出现且上传进度条消失后再提交。
  - `context_files` 智能分流：带行号（如 `Sources/ImageCache.swift:1-80`）或 `<= 16 KB` 的小文件零额度本地内联；**图片 / PDF 或超过 `16 KB` 的长源码自动升级为原生附件直传**，零截断！
- **高性能真并发 & 极致节省 Antigravity 额度**：
  - `ThreadPoolExecutor` 并发派单与并发回收，自动复用空闲空白标签页。
  - 本地脚本直接打包代码切片与附件（Antigravity 0 Token 读源码）+ 子任务默认精简输出契约 + 本地自动生成超短 `summary.md` 与 `--compact` 输出，大幅压缩对话轮数与上下文消耗。
- **极简纯粹的 v2 架构**：完全移除旧版 v1（Gmail / Google Drive / Webhook / Safari 前台 Accessibility Swift）遗留代码，全部作业状态清晰隔离存储在项目 `.git/web-handoff/jobs/`。

## 2 步快速启用

1. **安装 Antigravity 插件**（自动注册图形工作台与本机 Chrome Native Messaging 宿主）：
   - 从 [Releases](https://github.com/guogxy/antigravity-web-handoff/releases/latest) 下载解压 `Web-Handoff-macOS.zip` 并双击 **`Install.command`**；或运行：
     ```sh
     agy plugin install https://github.com/guogxy/antigravity-web-handoff
     python3 ~/.gemini/config/plugins/antigravity-web-handoff/skills/web-handoff/scripts/browser_handoff.py chrome-setup
     ```
2. **一键自动安装并启动 Chrome 后台扩展**（无需开开发者模式、无需拖文件夹）：
   - 在 Antigravity 打开侧边栏 **`+` → `Web Handoff`**，点击顶部 **「一键自动安装并启动 Chrome」**（或执行 `browser_handoff.py chrome-launch`）；
   - 通过 Chrome 官方 CDP `Extensions.loadUnpacked` 自动加载扩展到独立持久化配置（不干扰日常 Chrome），首次登录一次 Gemini / ChatGPT / Grok 即可永久生效。（如需复用日常主 Chrome 账号，也可点「手动拖入日常 Chrome」。）

之后既可在图形工作台直接点选分组 + 粘贴截图并发派单，也可在任意 Git 项目对话中直接输入：
> `/web-handoff 把这张报错截图和 ImageCache.swift 发给后台 1 号 Gemini 和 2 号 ChatGPT，回收 diff 并在本地验证。`

详细 CLI 参数与高级配置见 [后台 1–8 分组与附件上传操作手册](skills/web-handoff/WEB.md)。

## English

**Web Handoff v2.2.0** pairs an event-driven 2-view Antigravity MCP App workbench with a zero-focus-stealing Chrome MV3 background extension managing color-coded Tab Groups `1`–`8`, including **1-click automated Chrome extension loading** (`chrome-launch` via official CDP `Extensions.loadUnpacked` on a dedicated persistent profile). It dispatches subtasks asynchronously across signed-in Gemini, ChatGPT, and Grok sessions with **native background file uploads** (screenshots via `Cmd+V`/drag-drop, PDFs, and automatic promotion of `>16 KB` source files over chunked Native Messaging without OS dialogs) and **end-of-response sentinel markers** (`[[WH_END:...]]`, customizable via `--end-marker` / `--strict-end-marker`). Page-side `MutationObserver` watchers with anti-discard tab protection push finished replies automatically to disk (`summary.md` + verified `git apply --check` diffs) and wake `wait` / workbench UI instantaneously without polling timeouts. [Full Workflow Guide](skills/web-handoff/WEB.md) · [MIT License](LICENSE)
