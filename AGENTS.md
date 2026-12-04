# iOS Project Agent Rules (Shared by Antigravity, Codex & RepoPrompt CE)

## 1. Environment & Build Rules
- Target: iOS / iPadOS 26+ (Swift 6 strict concurrency enabled).
- Use `mobilebuildmcp` or the project's `xcodebuild` commands to build and test. Record the scheme, destination, commands, and results.
- Use the Xcode bridge (`xcrun mcpbridge`) for project tools and SwiftUI previews when configured. Check the active target and synchronized groups before editing target membership.
- Never modify legacy `.pbxproj` files with raw regex or text edits.

## 2. Git & Worktree Safety
- Never run parallel writers on the main working tree. Use isolated Git worktrees for background/multi-agent tasks.
- For a new task from `Plan.md`, use a dedicated branch and worktree based on the intended commit. Preserve existing changes in other worktrees.
- Externalize architectural decisions and multi-step specs into root `Plan.md` before coding.

## 3. Multi-AI Escalation Protocol
- **L1 Local (Default)**: Handle routine SwiftUI/ViewModel edits, builds, and unit tests locally.
- **L2 Sync Reasoning (Codex CLI)**. For difficult Swift 6 concurrency (`Sendable`, `@MainActor`) or Metal/Core Image bugs, run `codex exec --sandbox read-only --ephemeral -` with a reviewed brief. Ask for a root cause, minimal patch, and verification steps.
- **L3 Async Handoffs**. Use an account-configured Gemini Tasks Gmail monitor for research, dots in a connected Slack conversation for delegation, or your installed Grok Build integration for timely tooling reports and review.
- **Local browser dispatch**. For an explicit request to send a question to signed-in browser accounts, use the browser mode in [Web Handoff](skills/web-handoff/WEB.md) and invoke `/web-handoff`. Check the requested browser, service and account for each delivery and record its own receipt.
- Keep signing material, tokens, customer data, and unrelated source out of handoff briefs. Record vetted findings in `Plan.md` and review proposed changes before merging.

See [TRIGGER_RULES.md](TRIGGER_RULES.md) for provider setup.
