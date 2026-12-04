# Local browser handoff prototype

Add a user-invoked browser mode to the existing Antigravity skill. A delivery addresses one service, one local browser and one expected account identity. Three browser environments can hold up to nine such destinations. Dispatch uses existing logged-in UI sessions, with separate accounting for each destination. Keep the public-service UI actions within the available backend and provider rules. A local clipboard handoff supports user-controlled submission as well. Record delivery only from observable evidence or the user's confirmation. Preserve the existing v1 email and webhook flows. Validate state, retries and target separation without transmitting a real prompt.

## External Safari and Chrome from Antigravity

Add a local macOS bridge for the two external browsers using their visible accessibility interfaces. The installed skill can run the bridge directly through Antigravity's terminal tool. Verify the selected origin, account and outgoing message for each destination. Preserve existing drafts and keep uncertain submissions from being retried automatically. Exercise the four external browser/site combinations from the installed Antigravity application before publishing a release.

## Closed-loop subtask splitting, reply collection, follow-ups, and local verification

Extend the browser workflow from send receipts into a complete engineering loop while keeping all state inside `.git/ios-handoff/`:
1. **Per-target subtasks**: Allow decomposing an overall task into distinct per-target briefs (`role`, `question`, repository-scoped `context_files`, and `acceptance`) via `--subtask` or `--tasks-file`.
2. **Lossless Markdown collection without mid-stream truncation**: Locate the originating browser tab (or verified conversation URL), ensure no active Stop button is present, require a completed assistant turn with its turn-level Copy control and stable text across consecutive probes, and restore the system pasteboard after capturing Markdown.
3. **Isolated candidate patches & local verification**: Extract fenced code blocks and unified diffs into per-round candidate directories (checking diffs read-only via `git apply --check`) rather than overwriting tracked files blindly. Run local build/test commands via `verify` and generate concise failure briefs for in-thread `followup` rounds (`Round: 2+`).
