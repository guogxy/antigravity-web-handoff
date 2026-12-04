# 网页即时派单

在 Antigravity 输入 `/web-handoff 网页派单：把下面的问题发到 Chrome 的 ChatGPT 和 Safari 的 Gemini`，再给出问题。已有作业可直接提供 `JOB_ID`。先选定目标，再逐个发送。每个目标由浏览器和站点组成，实际收到问题的账号和工作区由当前页面决定。

## 从 Antigravity 直接发到外部浏览器

在本地 Git 项目的 Antigravity 对话中输入一句话即可指定四个目标。

> /web-handoff 把「Swift 的 actor 在 await 前后应该分别检查哪些状态？」发给 Safari 和 Chrome 里当前登录的 Gemini 和 ChatGPT。

常用同一组账号时，可以说“/web-handoff 把 Safari 和 Chrome 中的 Gemini、ChatGPT 设为这台 Mac 的默认发送目标”。之后只需 `/web-handoff 你的问题`。点名某个目标会覆盖本条消息的默认选择。用 `browser_handoff.py defaults` 查看当前目标，`defaults --clear` 清除。默认选择单独保存在本机用户配置里。

插件通过 Antigravity 自己的终端调用 macOS 辅助功能。外部 Chrome 与 Safari 共用这条本机通道。机器需要可运行的 `/usr/bin/swift`，首次使用时请在 macOS「系统设置 → 隐私与安全性 → 辅助功能」核准系统显示的请求方。权限会允许该应用操作其他应用的界面。权限检测须从实际发起任务的 Antigravity 会话运行。首次设置时，可请它运行 `browser_handoff.py doctor --request-permission` 来显示系统授权提示。普通的 `doctor` 仅读取权限状态。

安装目录中的命令示例如下。对指定账号使用已保存的绑定；用户明确选择当前已登录账号时，使用 `--current-accounts`。

```sh
python3 "$SCRIPT" send --repo "$PROJECT" --question '2 加 3 等于几？' \
  --current-accounts --target safari/gemini --target safari/chatgpt \
  --target chrome/gemini --target chrome/chatgpt
```

同一台 Mac 上的前台操作依次执行，消息发出后各站可同时生成回复。按返回的作业 ID 查询状态。重试同一次派单时保留作业 ID。

## 绑定浏览器和账号

| 浏览器 | Gemini | ChatGPT | Grok |
| --- | --- | --- | --- |
| Safari | `safari/gemini` | `safari/chatgpt` | `safari/grok` |
| Chrome | `chrome/gemini` | `chrome/chatgpt` | `chrome/grok` |
| Antigravity 内置 | `antigravity/gemini` | `antigravity/chatgpt` | `antigravity/grok` |

三个站点入口分别是 `https://gemini.google.com/app`、`https://chatgpt.com/` 和 `https://grok.com/`。用户先在需要的浏览器完成登录，再提出 `/web-handoff 绑定 Safari 的 Gemini`。从该站点的账号菜单选取能在日后唯一核对的显示标识，例如邮箱。ChatGPT 若有多个工作区，将账号和工作区一起记录。`safari/gemini` 是目标名称。同一站点的两个浏览器若显示同一个账号及工作区，报告重复绑定。用户指定不同账号时跳过重复目标。独立审阅使用各账号的新聊天。

下文 `SCRIPT` 是已安装技能内 `scripts/browser_handoff.py` 的绝对路径，`PROJECT` 是项目的 Git 工作区。账号显示标识用于本机核对，绑定命令只保存该标识。重新登录或更换账号后，核对身份并更新后续作业的绑定。已有作业沿用原绑定。账号或工作区无法唯一核对时，暂停代发。凭据、验证码和会话信息都留在浏览器。

内置浏览器使用 Antigravity 桌面应用的侧栏子代理，有自己的登录状态。核对时应分别打开用户指定的浏览器和站点。

```sh
python3 "$SCRIPT" bind --repo "$PROJECT" --target safari/gemini --identity 'review-a@example.invalid'
```

## 准备并查看目标

日常问题直接创建网页作业。多行内容走 `--brief "$BRIEF_FILE"`。正文放入用户批准发送的最小上下文，逐项确认哪些私有代码、日志和项目详情可发到所选账号。

```sh
python3 "$SCRIPT" start --repo "$PROJECT" --question '请独立分析 SwiftUI 预览失败的原因。' \
  --target safari/gemini --target chrome/chatgpt
```

已有作业用 `plan` 加载用户指定的目标。如果用户给出一个新 Issue 的链接，先用 `scripts/workflow.py prepare --repo "$PROJECT" --issue-url "$ISSUE_URL" --brief "$BRIEF_FILE"` 固定 Issue、提交和问题，再用返回的作业 ID 运行 `plan`。只有用户要求新建 Issue 时才在目标项目创建 Issue。

```sh
python3 "$SCRIPT" plan --repo "$PROJECT" --job-id "$JOB_ID" \
  --target safari/gemini --target chrome/chatgpt
```

`start` 和 `plan` 只产生本地记录。先展示本次目标、身份标识及待发送的问题。`requested_targets` 是本轮指定的目标，按这份列表派送。`targets` 保存该作业已选过的所有目标，可用于查状态。`/web-handoff 网页试派到 Chrome/ChatGPT` 默认停在本地预览。若用户明确要做一次真实试发，用一条没有项目细节的合成问题，只发到指定的测试目标，并按真实派单记录结果。

## 逐个发送

先处理已登录且可直接提交的目标。每次提交后核对回执，随即处理下一家，让各站并行生成答案。某个目标在等用户登录或手动发送时，可在宿主允许的范围内继续处理独立标签页里的其他目标。共用系统剪贴板或 Safari 前台焦点的操作逐个进行。

1. 外部 Chrome、Safari 的 Gemini 和 ChatGPT 用上述本机 `send` 命令。命令负责领取目标、提交和记录回执。内置浏览器使用侧栏子代理，按下列步骤核对。手动方式见本页末尾。
2. 验证浏览器、站点、实际账号及工作区。优先选用本次新开的聊天，发现现有草稿则保留该草稿并另开聊天。页面跳转、会话过期、工具失去焦点或用户接管后，处理完成再从这一步重新核对。账号限额属于该目标当前状态，切换账号须由用户另行选择。
3. 在实际提交前为该目标运行 `claim`。仅当返回 `claimed: true` 时使用返回的 `prompt`，保留 Job ID 和 Target 行。一次处理一个目标。用户明确指定本次发送的 ChatGPT 目标后，可在经核对的可见聊天界面填入并点击发送。对于 Gemini，只有当前工具和服务允许时才通过受控的可见界面完成用户发起的单次提交，无法确认时留给用户点发送。Grok 普通消费网页用手动方式，官方签名 Webhook 是另一个选用渠道。 [OpenAI 个人条款](https://openai.com/policies/terms-of-use/) · [Google 条款](https://policies.google.com/terms) · [Gemini robots.txt](https://gemini.google.com/robots.txt) · [Grok 可接受使用政策](https://spacexsi.com/legal/acceptable-use-policy) · [Grok Webhook](https://docs.grok.com/grok/automations/webhooks)
4. 发送后只核对本次新出现的己方消息里的 Job ID 和 Target，或用户对该目标的发送确认。回执记录这项证据即可。答案在原网页由用户查看。交互仅使用可见页面，避免读取会话凭据、调用未公开接口或绕过站点限制。

```sh
python3 "$SCRIPT" claim --repo "$PROJECT" --job-id "$JOB_ID" --target chrome/chatgpt
python3 "$SCRIPT" record --repo "$PROJECT" --job-id "$JOB_ID" --target chrome/chatgpt \
  --claim-id "$CLAIM_ID" --outcome sent --receipt '本次聊天已出现匹配 Job ID 和 Target 的己方消息'
```

### 手动发送和中断恢复

`copy` 将一个已选目标的问题写入系统剪贴板。只是复制草稿时可以直接用 `copy`。用于真实发送时，先拿到该目标的 claim。保持正确账号的空白输入框，用户可粘贴、核对并点击发送。在用户确认发完或明确未发之前，保留剪贴板和用户正在使用的前台窗口。用户可以在网页使用站点的正常发送按钮，Gemini 也支持 Chrome 地址栏的 `@gemini` 快捷入口。 [Gemini Chrome 快捷方式](https://support.google.com/chrome/answer/14886647)

```sh
python3 "$SCRIPT" copy --repo "$PROJECT" --job-id "$JOB_ID" --target safari/gemini
python3 "$SCRIPT" status --repo "$PROJECT" --job-id "$JOB_ID"
```

`sent` 表示确认发出，`not-sent` 表示确认未发出，`uncertain` 表示尝试后缺少可靠回执。运行中断后先查 `status`，对 `claimed` 或 `uncertain` 回到准确的目标标签页检查本次己方消息或向用户核实，用原 claim ID 记录结果。只有确认未发出并记为 `not-sent` 后，才可再次领取。最后逐目标报告实际状态，手动草稿、已发提问和收到回复各自代表不同进度。
