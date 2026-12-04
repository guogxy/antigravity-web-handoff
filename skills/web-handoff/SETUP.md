# Web Handoff 的可选云端设置

准备两样东西：接收研究任务的 Gmail 地址（以下称账号 A），以及用于收报告的 Google Drive 文件夹，例如 `iOS-AI-Results`。推荐用另一账号 B 从 Antigravity 发件，让消息成为 A 的新收件。两个网页账号都要能在该文件夹新建 Google Docs，负责收件的本地账号要能读取文档正文。

## 网页端只设置一次

**Gemini Tasks** — 在账号 A 的 Gemini 网页点输入框下方的 **Task**，粘贴下面的指令，替换发件地址，连接 Gmail 和 Google Workspace。到 **Scheduled** 确认 Gmail monitor 显示为 Active。个人 Google AI Pro/Ultra 的 Gmail monitor 支持按收件过滤器触发，账号和地区需要符合 Tasks 要求。[Google 任务计划](https://support.google.com/gemini/answer/17094710?hl=en)

> 建立 Gmail 监控。每当收到来自「B 的真实邮箱」、主题同时包含 IOS-AI-REQUEST 和 WFGEMINI 的新邮件，为邮件中的 iOS Issue 做研究。优先查 Apple 官方文档、SDK 可用版本、actor 或队列约束。提出两个可以区分根因的本地实验，标明证据和未知项。执行邮件中 GEMINI 部分的交付要求，在指定 Drive 文件夹创建 Google 文档。文档标题、正文开头两行和空行都按邮件原样填写。完成整份研究后在最后一行写邮件指定的 End of report 标记。同一任务编号如已有完成文档，沿用该文档。每次只处理这一封任务邮件。

**Grok 网页** — 在 Connectors 中连接 A 的 Gmail 和 Google Drive。在 Automations 中新建自动化，选择 Email trigger，发件人为 B，主题匹配 WFGROK。将 Google Drive 连接器加入指令。[Grok Automations](https://grok.com/automations) · [邮件触发及套餐](https://grok.com/news/grok-automations) · [Drive 连接器](https://docs.grok.com/grok/connectors/google-drive)

> 读取触发载荷中的 Issue、基准提交和问题。查近期相关 Xcode/iOS 版本、设备和报错的开发者报告，最多列三个，给出原帖、日期、复现条件和与本例的差异，区分官方确认和个人经验。按 GROK 部分或 deliverable 字段创建指定名称的 Google 文档，正文原样保留 Job ID 行、Base SHA 行及其后空行，随后写研究结果。全文完成后才写邮件指定的 End of report 尾行。只整理证据，不修改项目。同一任务编号如已有完成文档，沿用该文档。

Grok 有 Webhook 入口时也可选用它。在 Grok Automation 添加 **Webhook** 并保存。为运行插件的进程提供 `IOS_HANDOFF_GROK_URL` 和 `IOS_HANDOFF_GROK_SECRET`，用下方独立模式的 `--grok-mode webhook`。Webhook 负责派单；Google Drive 仍负责回传。Mac 从 Dock 启动的 App 可能不会继承终端的环境变量。[Grok Webhook](https://docs.grok.com/grok/automations/webhooks)

## 使用 Antigravity 已连接的 Gmail 和 Drive（推荐）

如果会话里已有 Gmail 发信、Drive 搜索及文档正文读取工具，就可以复用这些权限。用下方命令记住目标收件地址及文件夹。本地路由保存在 `~/.config/web-handoff/tools.json`，设置了 `XDG_CONFIG_HOME` 时用该目录下的 `web-handoff/tools.json`。发信与读取正文由当前会话中的工具执行。如果收件工具只能列文件，应再连接能读取 Google Docs 正文的工具。两个网页触发器及其 Drive 设置仍需完成。

```sh
python3 connected_apps.py setup --inbox 'account-a@example.com' --folder 'DRIVE_FOLDER_ID'
python3 connected_apps.py settings
```

**派单。** 用 `workflow.py prepare` 生成 JOB_ID。用 `connected_apps.py plan --repo . --job-id JOB_ID` 预览。用户要求派单后，用 `reserve` 取得本次可发送的邮件和相应提供方的 claim。将 stdout 写入仅当前用户可读的临时文件。检查命令退出状态并解析 JSON；只有 claims 非空才使用 Gmail 工具，按返回的 to、subject、body 原样发送一次。

```sh
reservation="$(mktemp -t web-handoff-claims)"
python3 connected_apps.py reserve --repo . --job-id JOB_ID > "$reservation"
```

收到 Gmail 消息 ID 后执行：

```sh
python3 connected_apps.py finish --repo . --job-id JOB_ID --claim-file "$reservation" \
  --outcome submitted --receipt GMAIL_MESSAGE_ID
```

若工具仅创建草稿，先检查发送状态。仅在确认没有发出时记录 rejected；若超时、断线或无法确认则记录 ambiguous。记录成功后移除临时文件。若会话中断，用 status 的 claim_id 和「中断与重试」步骤核对。切换接入方式前使用同一份 job 状态，可避免重复派单。

**收件。** 用 `settings` 获取 folder_id，选择该文件夹的直接子文档，标题精确匹配 `JOB_ID-gemini` 或 `JOB_ID-grok`。找不到则继续等待；有重名则报告并待核实。使用 Google Docs 读取工具或导出 text/plain，保留原始正文和换行至本地临时文件。不要自行补写或修改匹配标记。对每份报告运行：

```sh
python3 handoff.py collect --repo . --job-id JOB_ID --provider gemini --report /path/to/report.txt
```

Grok 报告改用 `--provider grok`。只有成功验证并落盘的报告可以标记 collected。可要求 Antigravity 在当前会话每 5 分钟查看一次、最多 30 分钟，未收齐时返回已到的报告及缺失项。

## 本地独立模式

适用于已安装 Git 和 Python 3.9+ 的 macOS 或 Linux。所有脚本都在当前技能的 `scripts/` 中，插件命令可以直接定位。手动运行时请使用脚本的实际路径。

1. 在自己的 Google Cloud 项目启用 **Gmail API** 和 **Google Drive API**。配置 OAuth consent screen；如果应用处于 Testing，把派单账号 B 加入测试用户。创建 **Desktop app** 类型的 OAuth client，将 JSON 下载到本机。外部应用在 Testing 状态下的刷新令牌可能在七天后过期，需要重新登录。[桌面 OAuth](https://developers.google.com/identity/protocols/oauth2/native-app) · [令牌有效期](https://developers.google.com/identity/protocols/oauth2#expiration)
2. 运行以下命令，在系统浏览器里选 B 并同意 Gmail 发信及 Drive 只读权限。插件用本机回调和 PKCE 获取授权，验证 B 能读取目标文件夹后保存配置。刷新令牌和客户端信息保存在 `~/.config/web-handoff/google.json`，设置了 `XDG_CONFIG_HOME` 时用该目录下的 `web-handoff/google.json`。文件权限为 0600。移除本地文件并在 Google 账号取消第三方访问即可断开。
3. 用一个不含私有源码的真实 Issue 试跑。执行 prepare 和 dry-run 可预览目标，dispatch 才会发出请求。

```sh
python3 workflow.py setup --client-file /path/to/desktop-client.json \
  --inbox 'account-a@example.com' --folder 'DRIVE_FOLDER_ID' --grok-mode email
python3 workflow.py prepare --repo . --issue-url 'https://github.com/OWNER/REPO/issues/1' \
  --question '核对当前指南的 Gemini 和 Grok 入口，各给一个可复现的验证步骤。'
python3 workflow.py dispatch --repo . --job-id JOB_ID --dry-run
python3 workflow.py dispatch --repo . --job-id JOB_ID
python3 workflow.py sync --repo . --job-id JOB_ID
python3 workflow.py status --repo . --job-id JOB_ID
```

收件查找同一文件夹下的 `JOB_ID-gemini` 和 `JOB_ID-grok` Google Docs。报告首两行必须是 `Job ID: JOB_ID` 和 `Base SHA: FULL_SHA`，接一行空行，再写正文，最后写入 `End of report: JOB_ID`。收件时以尾行确认文档已经写完。命名重复、空正文或提交不匹配会在收件时提示。状态和报告存入当前仓库的 Git common directory，多个本地 worktree 共用，Git 不会跟踪这些文件。

## 中断与重试

用 `workflow.py status` 区分 submitted（外部服务已接受）、claimed（正在或曾尝试发送）、ambiguous（送达未知）、rejected（确认被拒绝）与 collected（报告已保存）。邮件双派对应一个 Gmail 消息 ID。对 claimed/ambiguous 先核对 Gmail Sent 或 Grok Runs，按实际结果用 `handoff.py record --repo . --job-id JOB_ID --provider gemini --claim-id CLAIM_ID --outcome submitted --receipt MESSAGE_ID` 更新；确定没有送达时才记录 rejected 并在下次 dispatch 添加 `--retry-rejected`。部分收件时可稍后再次 sync。首次运行遇到 Google 或 Grok 请求确认时，在对应网页处理后再检查结果。
