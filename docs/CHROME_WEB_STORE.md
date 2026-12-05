# Chrome Web Store 上架与 External Extensions 预装指南

为了让所有用户的日常 Chrome 免开开发者模式、免拖文件夹即可一键安装 **Web Handoff**，按以下 4 步上架 Chrome Web Store（可选 **Unlisted / 不公开列表**，仅凭链接可见，审核通常 1–3 天）：

## 1. 生成商店上传包（自动剥离 `key` 字段并校验 128×128 图标）

```sh
python3 skills/web-handoff/scripts/browser_handoff.py chrome-cws-pack --out ./dist/Web-Handoff-Chrome-Web-Store.zip
```

> 说明：本地未打包开发版的 `manifest.json` 保留了 `"key"` 以锁定扩展 ID；`chrome-cws-pack` 会自动剔除 `"key"`、校验 `icons/icon-16.png` / `48.png` / `128.png`、过滤 `.DS_Store`，直接产出符合 Chrome Web Store 审核标准的 ZIP。

## 2. 上传到 Chrome Web Store 开发者后台

打开 [Chrome Web Store Developer Dashboard](https://chrome.google.com/webstore/devconsole) → **New Item** → 上传 `Web-Handoff-Chrome-Web-Store.zip`，填写以下现成文案：

- **Single Purpose Description（单一用途说明）**：
  > Bridges a user's local Antigravity developer workstation to signed-in Gemini, ChatGPT, and Grok web sessions organized in numbered Chrome Tab Groups (1–8), enabling background prompt dispatch, file attachment upload, and Markdown reply collection without stealing window focus.
- **Privacy Policy URL（隐私政策网址）**：
  > `https://guogxy.github.io/antigravity-web-handoff/privacy.html`
- **Permission Justifications（权限逐项说明）**：
  - `tabs`: Open, reuse, and read URLs/IDs of background tabs on Gemini, ChatGPT, and Grok without activating them or stealing focus, and set `autoDiscardable: false` while a model is actively generating.
  - `tabGroups`: Organize parallel AI sessions into color-coded, collapsible Chrome Tab Groups numbered 1–8.
  - `scripting`: Inject `dom_driver.js` solely into the user's background Gemini, ChatGPT, and Grok tabs to attach user-selected files, submit prompts, observe completion end-markers via `MutationObserver`, and convert the assistant DOM into Markdown.
  - `nativeMessaging`: Communicate exclusively with the user's locally installed native host `com.guogxy.web_handoff` so Antigravity can dispatch tasks and receive collected replies on the same machine.
  - `alarms`: Keep the MV3 service worker responsive and perform catch-up checks on long-running generation tasks.
  - `storage`: Persist transient group status and active task watch state locally in `chrome.storage.local`.
  - Host permissions (`https://gemini.google.com/*`, `https://chatgpt.com/*`, `https://grok.com/*`): Restrict all scripting and DOM interaction strictly to these three user-selected AI chat origins.
- **Remote Code（远程代码）**：选择 **No, I am not using remote code**（所有脚本均打包在扩展本地）。
- **Visibility（可见性）**：可先选 **Unlisted（不公开列表）** 快速上线，确认稳定后再改 Public。

## 3. 官方 Store Extension ID（已回填，审核通过即解锁官方一键预装）

- **官方 Chrome Web Store 扩展 ID**：`bappkkfpnipliadlfgegnfkpbllpedgg`
- **商店直达链接（审核通过后生效）**：`https://chromewebstore.google.com/detail/bappkkfpnipliadlfgegnfkpbllpedgg`

该 32 位 ID 已默认写入 `skills/web-handoff/scripts/chrome_bridge.py` 的 `STORE_EXTENSION_ID`（仍可用环境变量 `WEB_HANDOFF_STORE_EXTENSION_ID` 或参数 `--store-extension-id <ID>` 覆盖）：

```sh
python3 skills/web-handoff/scripts/browser_handoff.py chrome-setup
```

该命令会自动完成两件事（100% Chrome 官方文档支持）：
1. 在 `~/Library/Application Support/Google/Chrome/External Extensions/<ID>.json` 写入 `{"external_update_url": "https://clients2.google.com/service/update2/crx"}`，日常 Chrome 下次启动会自动弹出官方「启用扩展」提示；
2. 同时把 `chrome-extension://<ID>/` 写入 `NativeMessagingHosts/com.guogxy.web_handoff.json`，与开发版 ID 无缝兼容。
