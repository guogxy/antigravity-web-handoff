# 后台 Chrome 1–8 标签页组派单与闭环验证

Web Handoff 通过内置的 **Chrome MV3 后台扩展 + Native Messaging 本地桥接**，直接在后台标签页操作已登录的 Gemini、ChatGPT 和 Grok，**全程不抢焦点、不弹窗口、不覆盖系统剪贴板**，并用 **1–8 编号彩色标签页组（Tab Groups）** 归类各路并行任务，方便你在 Chrome 标签栏一眼识别和随时切换。

## 一次启用（3 步）

1. 注册本机 Chrome Native Messaging 宿主清单（`Install.command` 会自动执行，也可手动运行）：
   ```sh
   python3 "$SCRIPT" chrome-setup
   ```
2. 打开 Chrome 地址栏进入 `chrome://extensions`，开启右上角 **开发者模式**，点击 **加载已解压的扩展程序**，选择已安装插件内的 `chrome-extension` 目录：
   `~/.gemini/config/plugins/antigravity-web-handoff/skills/web-handoff/chrome-extension`
3. 运行 `python3 "$SCRIPT" chrome-status`，看到 `"connected": true` 即后台通道就绪！点击 Chrome 工具栏里的 **Web Handoff** 图标还能直接看到 `1–8` 分组面板并一键折叠/切换。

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

- 未指定分组号而直接写 `chrome/gemini` / `chrome/chatgpt` 时，若后台扩展已连接会自动走后台通道（默认落入 `1` / `2` 号分组），绝不切前台窗口。
- 常用多组协作时可保存默认目标：
  ```sh
  python3 "$SCRIPT" defaults --target 1/gemini --target 2/chatgpt --target 3/gemini --target 4/chatgpt
  ```
- 分组管理命令：
  ```sh
  python3 "$SCRIPT" chrome-groups --init 1-4        # 后台预建 1-4 号折叠分组
  python3 "$SCRIPT" chrome-groups --list            # 查看 1-8 号分组与内部标签页
  python3 "$SCRIPT" chrome-groups --focus 2         # 仅在你主动想看时展开并切到 2 号分组
  python3 "$SCRIPT" chrome-groups --collapse-all    # 把 1-8 号分组一键折叠成紧凑数字徽标
  python3 "$SCRIPT" chrome-groups --close 3         # 关闭 3 号分组内的全部标签页
  ```

## 1. 按 1–8 分组拆题并后台并行派单（`send` / `start`）

```json
{
  "question": "审查并修复 ImageCache.swift 的并发重复加载问题",
  "subtasks": {
    "chrome/1/gemini": {
      "role": "并发契约审查",
      "question": "找出 ImageCache.swift 在 await 前后的 actor 重入竞态和触发时序。",
      "context_files": ["Sources/ImageCache.swift"],
      "inline_files": true,
      "acceptance": "指出竞态点与最小修复约束"
    },
    "chrome/2/chatgpt": {
      "role": "修复补丁生成",
      "question": "输出可直接 git apply 的 unified diff，用 in-flight Task 合并同一 key 的并发请求。",
      "context_files": ["Sources/ImageCache.swift"],
      "inline_files": true,
      "acceptance": "提供完整 ```diff 代码块"
    },
    "chrome/3/chatgpt": {
      "role": "异常与取消检查",
      "question": "列出 loader 抛错和 Task 取消时的 3 条关键清理要点。",
      "context_files": ["Sources/ImageCache.swift"],
      "inline_files": true
    },
    "chrome/4/gemini": {
      "role": "测试审查",
      "question": "审查 Tests/verify_cache.swift 是否能稳定复现竞态并建议补充断言。",
      "context_files": ["Sources/ImageCache.swift", "Tests/verify_cache.swift"],
      "inline_files": true
    }
  }
}
```

```sh
# 后台创建 1/2/3/4 号分组标签页并派单（默认保持折叠，不打断你当前操作），并行生成后自动回收
python3 "$SCRIPT" send --repo "$PROJECT" --tasks-file "$TASKS_JSON" \
  --current-accounts --collect --wait 180
```

## 2. 防截断 DOM Markdown 回收与候选补丁（`collect` / `import-reply`）

- 后台扩展直接在目标标签页 DOM 中判断生成状态（无活动 Stop 按钮 + 本轮 Copy 控件已渲染 + 间隔 1.2 秒两次快照一致），然后直接将助手消息 DOM 无损转换为 Markdown（保留代码块语言标识、表格、列表，自动过滤思考过程折叠区），**不触碰剪贴板**。
- 超时仍在生成时返回 `"status": "generating"`，不会把半截回复记为成功。
- 原始回复写入 `.git/ios-handoff/browser-jobs/<JOB_ID>/replies/`，代码块与 unified diff 自动提取到 `candidates/` 并执行只读 `git apply --check`，绝不盲目覆盖源码。

## 3. 本地验证与原后台标签页多轮追问（`verify` / `followup` / `reconcile`）

```sh
# 本地跑构建/测试，失败时自动生成精简报错简报
python3 "$SCRIPT" verify --repo "$PROJECT" --job-id "$JOB_ID" \
  --target chrome/2/chatgpt -- swift test

# 直接在 2 号分组的原后台标签页追加 Round 2 追问并回收修正补丁
python3 "$SCRIPT" followup --repo "$PROJECT" --job-id "$JOB_ID" \
  --target chrome/2/chatgpt --brief "$FOLLOWUP_MD" --collect --wait 120
```

若出现 `uncertain`（发送后未确认到己方消息），禁止换组/换号重发，先运行 `reconcile` 在后台原标签页只读核对：

```sh
python3 "$SCRIPT" reconcile --repo "$PROJECT" --job-id "$JOB_ID" --target chrome/2/chatgpt
```

## 可选回退：Safari / 前台无障碍通道

如需控制 Safari 或未使用 Chrome 扩展，仍保留 `safari/gemini`、`safari/chatgpt` 以及 `--transport native-ax` 回退通道（需 macOS 辅助功能权限，会切换浏览器前台窗口），详见 `browser_handoff.py doctor`。内置浏览器或手动复制结果可通过 `import-reply` 接入同一候选补丁与验证流程。
