# 后台 Chrome 1–8 标签页组、原生附件上传与闭环验证手册

Web Handoff v2 通过内置的 **Antigravity 图形化工作台（MCP App）+ Chrome MV3 后台扩展 + 分片 Native Messaging 桥接**，直接在后台标签页驱动已登录的 Gemini、ChatGPT 和 Grok，**全程不抢焦点、不弹系统文件框、不覆盖系统剪贴板**，并用 **1–8 编号彩色标签页组（Tab Groups）** 清晰归类并行任务。

## 一键安装并启动（免开开发者模式、免拖文件夹）

- **推荐：一键自动启动专用后台 Chrome**：
  - 在 Antigravity 打开侧边栏 **`+` → `Web Handoff`**，直接点击 **「一键自动安装并启动 Chrome」**（或命令行执行 `python3 "$SCRIPT" chrome-launch`）。
  - 它会使用 Chrome 官方 CDP `Extensions.loadUnpacked`（`--remote-debugging-pipe` + 独立持久化配置 `~/.config/web-handoff/chrome-profile`）自动加载扩展并连上 Native Messaging 桥接，**不干扰日常 Chrome 窗口**；仅首次启动时登录一次 Gemini / ChatGPT / Grok 即可长期记住。
- **可选：使用日常主 Chrome 账号**：
  - 若想复用已有日常 Chrome 的登录态，可点工作台 **「手动拖入日常 Chrome」**（在 `chrome://extensions` 开启开发者模式后把 `chrome-extension` 文件夹拖入一次即可）。

## 1–8 编号标签页组与目标格式

| 分组号 | Chrome 标签组颜色 | 目标写法（支持简写） | 适用站点 |
| --- | --- | --- | --- |
| `1` | 蓝（blue） | `chrome/1/gemini`（或 `1/gemini`） | `gemini` / `chatgpt` / `grok` |
| `2` | 青（cyan） | `chrome/2/chatgpt`（或 `2/chatgpt`） | `gemini` / `chatgpt` / `grok` |
| `3` | 绿（green） | `chrome/3/gemini`（或 `3/gemini`） | `gemini` / `chatgpt` / `grok` |
| `4` | 黄（yellow） | `chrome/4/chatgpt`（或 `4/chatgpt`） | `gemini` / `chatgpt` / `grok` |
| `5` | 橙（orange） | `chrome/5/gemini`（或 `5/gemini`） | `gemini` / `chatgpt` / `grok` |
| `6` | 粉（pink） | `chrome/6/chatgpt`（或 `6/chatgpt`） | `gemini` / `chatgpt` / `grok` |
| `7` | 紫（purple） | `chrome/7/grok`（或 `7/grok`） | `gemini` / `chatgpt` / `grok` |
| `8` | 红（red） | `chrome/8/chatgpt`（或 `8/chatgpt`） | `gemini` / `chatgpt` / `grok` |

- 省略分组号直接写 `chrome/gemini` / `chrome/chatgpt` / `chrome/grok` 时，自动落入默认分组 `1` / `2` / `3`。
- 保存常用默认目标：
  ```sh
  python3 "$SCRIPT" defaults --target 1/gemini --target 2/chatgpt --target 3/gemini --target 4/chatgpt
  ```
- 分组快捷管理：
  ```sh
  python3 "$SCRIPT" chrome-groups --init 1-4        # 后台预建 1-4 号折叠分组
  python3 "$SCRIPT" chrome-groups --list            # 查看 1-8 号分组与内部标签页
  python3 "$SCRIPT" chrome-groups --focus 2         # 仅在你主动查看时展开并切入 2 号分组
  python3 "$SCRIPT" chrome-groups --collapse-all    # 把 1-8 号分组一键折叠成紧凑数字徽标
  python3 "$SCRIPT" chrome-groups --close 3         # 关闭 3 号分组内的全部标签页
  ```

## 原生附件上传（截图 / PDF / >16 KB 长文件）

Web Handoff v2 彻底解决了大文件截断与截图无法上传的问题，且**全程后台静默，不弹出系统文件选择框**：

- **自动突破 Chrome 1 MiB 通道限制**：`chrome_native_host.py` 自动对超过 700 KB 的消息按 500 KB 分片，Chrome 扩展 `background.js` 无损重组后，通过 `DataTransfer` 注入 `<input type="file">` / 合成 `drop` / 合成 `paste` 事件完成原生上传，并自动等待预览芯片出现且上传进度条结束后再发送文字。
- **三种添加方式**：
  1. **图形化工作台**：在输入框直接 **`Cmd+V` 粘贴截图**、**拖拽文件**到输入框，或点 **`📎 截图 / 文件`** 按钮选择（单文件 `<= 12 MB`，单轮最多 8 个）。
  2. **命令行 `--attach`**：支持在 `start` / `plan` / `send` / `followup` 任意命令重复传参：
     ```sh
     python3 "$SCRIPT" send --repo "$PROJECT" \
       --target 1/gemini --target 2/chatgpt \
       --attach /path/to/bug-screenshot.png \
       --attach /path/to/crash-report.pdf \
       --question "结合截图和崩溃日志定位根因并给出修复 diff" \
       --current-accounts --collect --wait 180 --compact
     ```
  3. **超 16 KB 自动升级（零截断）**：在 `--tasks-file` 的 `context_files` 中：
     - 写带行号的片段（如 `Sources/ImageCache.swift:1-80`）→ 零额度本地切片内联；
     - 写小于 `16 KB` 的小文本文件 → 零额度本地内联；
     - 写 **超过 `16 KB` 的长源码/日志** 或 **图片/PDF 等二进制文件** → **自动升级为原生附件直传**，不再截断任何一行代码！

## 1. 多分组拆题、真并发派单与省额回收（`send`）

```json
{
  "question": "审查并修复 ImageCache.swift 的并发重复加载问题",
  "shared_attachments": ["/path/to/profiler-screenshot.png"],
  "shared_context_files": ["Sources/ImageCache.swift"],
  "subtasks": {
    "chrome/1/gemini": {
      "role": "并发契约审查",
      "question": "找出 ImageCache.swift 在 await 前后的 actor 重入竞态和触发时序。",
      "acceptance": "指出竞态点与最小修复约束"
    },
    "chrome/2/chatgpt": {
      "role": "修复补丁生成",
      "question": "输出可直接 git apply 的 unified diff，用 in-flight Task 合并同一 key 的并发请求。",
      "acceptance": "提供完整 ```diff 代码块"
    },
    "chrome/3/grok": {
      "role": "测试与边界检查",
      "question": "检查取消与抛错路径，补充最小回归测试。",
      "context_files": ["Tests/verify_cache.swift:1-120"]
    }
  }
}
```

```sh
# 真并发发送到各后台分组，自动并发轮询并在完成后输出超精简 JSON（指向 summary.md 与通过校验的 diff）
python3 "$SCRIPT" send --repo "$PROJECT" --tasks-file "$TASKS_JSON" \
  --current-accounts --collect --wait 240 --compact
```

## 2. 事件驱动异步回收、结尾特定词（End Marker）与防休眠守候（`wait` / `collect` / `digest`）

- **异步不阻塞派单**：不带 `--collect` 调用 `send` 会在 2–5 秒内把全部组发完并立刻返回；Chrome 扩展自动对目标标签页开启 `autoDiscardable: false` 防休眠，并挂载页面侧 `MutationObserver` 守候（不再靠频繁跨进程轮询）。
- **结尾特定词精准收尾（默认开启，可自定义）**：
  - 每轮提示词末尾自动追加唯一结束暗号（如 `[[WH_END:a1b2c3d4-r1]]`），也可通过 `--end-marker "【全部回答完毕】"` 自定义，或传 `--strict-end-marker` 强制“只认结束词、不走静默回退”，或传 `--no-end-marker` 关闭。
  - 当助手回复末尾出现该结束词且停止生成时，扩展在 350ms 内立即确认收尾、**自动剥离结尾标记**，并通过 Native Messaging 主动推送 `watch_event` 给 `chrome_native_host.py`，后台守护进程立刻自动落盘 Markdown、提取校验 diff 并更新 `summary.md`（即使关闭工作台也会自动完成）。
  - 若模型偶尔忘记输出结束词（非严格模式），则自动回退到“无活动 Stop 按钮 + Copy 控件就绪 + 5 秒 DOM 无变化”防截断兜底；若遇人机验证 / 限流 / 掉登录，立刻推送 `blocked` 状态并支持工作台一键「切入处理」。
- **事件唤醒等待（`wait`）**：
  ```sh
  # 1) 异步秒发（立刻返回 JOB_ID，后台自动监听与落盘）
  python3 "$SCRIPT" send --repo "$PROJECT" --tasks-file "$TASKS_JSON" --current-accounts --compact

  # 2) 事件驱动等待（零 DOM 轮询，支持长达 10-60 分钟的长思考模型，收到结束词瞬间唤醒）
  python3 "$SCRIPT" wait --repo "$PROJECT" --job-id "$JOB_ID" --timeout 900 --compact
  ```
- 所有结果隔离保存在 `.git/web-handoff/jobs/<JOB_ID>/`：
  - `summary.md`：本地生成的省额汇总摘要（含各组 TL;DR、附件列表和通过 `git apply --check` 的补丁路径）；
  - `replies/<slug>-round-<N>.md`：完整无损回复；
  - `candidates/<slug>/round-<N>/`：自动提取的代码块与 unified diff 候选补丁（只读预校验，绝不自动覆盖工作区，可在图形工作台一键应用或撤销）。

## 3. 本地验证与原后台会话多轮追问（`verify` / `followup` / `reconcile`）

```sh
# 1) 本地运行构建/测试，失败自动提炼报错日志并生成精简追问简报
python3 "$SCRIPT" verify --repo "$PROJECT" --job-id "$JOB_ID" \
  --target chrome/2/chatgpt -- swift test

# 2) 在 2 号分组原后台会话追加 Round 2 追问（同样支持 --attach 附带新截图或长日志）
python3 "$SCRIPT" followup --repo "$PROJECT" --job-id "$JOB_ID" \
  --target chrome/2/chatgpt --brief "$FOLLOWUP_MD" \
  --attach /path/to/new-failure.png --collect --wait 120
```

若出现 `uncertain`（发送后未确认到己方消息），禁止换组/换号重发，先运行 `reconcile` 在原后台标签页只读核对：

```sh
python3 "$SCRIPT" reconcile --repo "$PROJECT" --job-id "$JOB_ID" --target chrome/2/chatgpt
```
