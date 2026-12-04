# Integration setup and handoffs

Use [Web Handoff](skills/web-handoff/WEB.md) for direct browser dispatch, or [the optional cloud setup guide](skills/web-handoff/SETUP.md) for Gemini Tasks and Grok Automations. The optional MCP integrations below can also be configured independently. Use a private app repository or workspace for actual handoffs. The optional Xcode bridge and remote MCP entries are disabled by default. Each provider integration needs its own connection, permissions, and account availability.

## Local build and synchronous Codex review

1. Install [MobileBuildMCP](https://github.com/getsentry/MobileBuildMCP) and verify that `mobilebuildmcp tools` can list tools. Merge the entries from [mcp_config.json](examples/mcp_config.json) into your app workspace's `.agents/mcp_config.json` or your global `~/.gemini/config/mcp_config.json`. If the app cannot find the executable, set `command` to the absolute path reported by `command -v mobilebuildmcp`. In Antigravity, refresh MCP and verify that `mobilebuildmcp` connects. [Antigravity MCP configuration](https://antigravity.google/docs/mcp?tab=cli)
2. Run `codex login status` to check the active authentication mode. Run `codex login` to use ChatGPT sign-in if needed. From the app's Git worktree, pass a reviewed brief to the read-only Codex CLI and bring the findings back to Antigravity. [Codex CLI reference](https://learn.chatgpt.com/docs/cli/reference)

```sh
codex exec --sandbox read-only --ephemeral - < /path/to/review-brief.md
```

The original guide uses `codex mcp-server`. OpenAI removed that command on September 5, 2026. Use `codex exec` for terminal handoffs, or the Codex SDK or app server when your integration needs structured events. [Codex changelog](https://learn.chatgpt.com/docs/changelog?date=2026-09-10&index=2) · [Codex SDK](https://learn.chatgpt.com/docs/codex-sdk)

## Optional remote MCP connections

Configure authentication in a local setup kept out of version control. Turn on each entry after setting up its authorization and testing the intended scope.

| Entry | Setup |
| --- | --- |
| Xcode | To use the local bridge, allow external agents in Xcode Intelligence settings, open the target project, and enable the entry in your local configuration. [Apple setup guide](https://developer.apple.com/documentation/Xcode/giving-external-agents-access-to-xcode) |
| GitHub | Use the official read-only endpoint for repository, issue, and PR context. Configure supported OAuth or a narrowly scoped token for your app repository. Use your established GitHub workflow for approved writes. [GitHub MCP server](https://github.com/github/github-mcp-server/blob/main/docs/remote-server.md) |
| Gmail | Enable Gmail MCP for your Cloud project and configure its OAuth client in Antigravity using the official instructions. Gmail MCP provides mailbox tools. Create the Gemini task monitor separately. [Gmail MCP setup](https://developers.google.com/workspace/gmail/api/guides/configure-mcp-server) |
| Slack | Use a supported Slack client or configure an approved OAuth client and the required scopes. Enable only the Slack access needed for the assigned workflow. The Slack MCP connection and each provider's Slack app are separate installations. [Slack MCP setup](https://docs.slack.dev/ai/slack-mcp-server/) |

## Dispatch and collect results

| Route | Trigger and return |
| --- | --- |
| Gemini Tasks | On an eligible account, create a Gmail monitor that matches a designated sender and a subject marker such as `[TASK-RESEARCH]`. Send a reviewed brief to that monitored inbox. Retrieve the result from Gemini Tasks and bring the cited findings into `Plan.md`. [Gemini task schedules](https://support.google.com/gemini/answer/17094710) |
| OpenAI dots | If your account exposes dots, link Slack using the official integration and send the connected dot a brief from a supported Slack conversation. Ask it to return the result in the thread. Use a GitHub PR only where Codex delegation and the intended repository are connected. [Introducing dots](https://openai.com/index/introducing-dots/) |
| Grok Build | Connect the supported Slack or GitHub integration and scope it to the intended repository. In Slack, select the installed app's mention. Grok's docs list `@Cursor` until the December 7, 2026 rename to `@Build`. Ask for a thread summary or draft PR and inspect the result locally. [Slack integration](https://docs.grok.com/build/agents-window/integrations/slack) · [GitHub integration](https://docs.grok.com/build/agents-window/integrations/github) |
| Browser review | For interactive Gemini Canvas, ChatGPT, or Grok tasks, share an approved brief and collect the response by hand. Bring the relevant conclusions back into `Plan.md`. |

Start with one route at a time and a synthetic brief. Assign one owner, record the issue or thread ID with the head commit, and confirm the outcome before retrying. Keep merges manual and route bot replies to the local owner so replies do not restart tasks.

## Brief template

```text
Goal:
Task ID and base commit:
Approved files or redacted logs:
Reproduction and observed behavior:
Constraints (SDK, device, scheme):
Expected response (findings, sources, minimal patch or verification):
Return location (private thread, draft PR, or local Plan.md):
```
