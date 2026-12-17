# Graphical interface integration (note for step 10)

The interface is developed in parallel (Codex). It must build on the existing APIs and **bypass no
safeguard**: safeguards are enforced in code, and the interface only presents them.

## Non-negotiable invariants
1. **Abliterated**: never modify the GGUF; no system prompt containing refusal or moralizing
   instructions (`qce.profiles.abliterated_violations(text)` must return `[]`).
2. **Writes**: every `Proposal` (diff `p.diff`, summary `p.summary`, notes `p.notes`) is shown to the
   user and applied **only** if they click "Apply". No "accept all" button, no automatic approval,
   no timeout that counts as consent.
3. **Commands**: levels decided by `qce.permissions.commands.classify(argv, workspace)` — `auto` (sandbox),
   `ask` (approval required: show `decision.reason`, warn if `decision.network` or `decision.destructive`),
   `deny` (never runnable from the interface).
4. **Local only**: interface server bound to `127.0.0.1`; no outgoing call without explicit consent;
   `LMStudioClient` already refuses any non-local URL unless `QCE_ALLOW_NETWORK=true`.
5. **Logs**: `logs/agent-audit.jsonl` holds metadata only; the interface must not write file
   content or prompts to it.
6. **Workspace**: chosen explicitly by the user; `Workspace(...)` confines everything (links, `..`, sensitive files).

## Entry points
| Need | API |
|---|---|
| Chat | `LMStudioClient.chat_stream(messages, **params)` → `StreamDelta`… then `ChatResult`; profiles `qce.profiles.get_profile(name)` |
| Read-only agent | `ReadOnlyAgent(client, Workspace(path), on_event=…, audit=AuditLog(…)).run(question)` |
| Edit agent | `EditAgent(client, ws, write_approver=f(Proposal)->(bool, comment), executor=Executor(ws, store), command_approver=f(argv, Decision)->(bool, comment), store=CheckpointStore(ws.root))` |
| Bug fixing | `run_fix(client, ws, "test command", write_approver, command_approver, max_cycles=3)` → `FixReport` (cycles, diffs, final output) |
| History / undo | `CheckpointStore(ws.root).changes()`, `.sessions()`, `.undo_session(id)`, `.undo_last()` → `UndoReport` (reverted, **conflicts**) |
| Real-time events | callback `on_event(ToolEvent)`: `step, tool, args (content masked), decision, reason, duration_s` |
| Resampled turns | `AgentResult.resamples` (turns sampled again because they copied the previous one) and `resample` events in the audit log (`step, attempt, changed`); worth showing as "the model repeated itself, asked again" |
| MCP | `McpRegistry(load_servers(), GrantStore(), audit)`: `.discover(server)`, `.tools` (state off / ask / auto / changed), `.grants.allow(…)` / `.revoke(server, tool)`, pass `mcp=` and `mcp_approver=f(McpTool, args)->bool` to the agents; `registry.tainted` = an earlier result looked like an instruction |
| Metrics | `reports/benchmarks/*/results.json`, `reports/agent|edit|fix/*.json`, `reports/step3-comparison.md` |
| Model | `client.verify_model()` (abliterated lock), `client.model_info()` |

Approval callbacks are **synchronous** (the agent waits for the answer): in a web interface, run them
in a worker thread and block on a queue/event until the user clicks.

## Approved-edit mode (branch `claude/mode-edition`, to be reviewed and merged by Codex)

Diagnosis (2026-11-13): the interface only exposed `ReadOnlyAgent` (step 4); its system prompt says
"read-only", hence the answer "I can neither create files nor run commands". The engine (steps 5-6) was
not at fault: its write and command tools were simply not wired into the desktop app.

Protocol v1 extension (backward compatible: read mode is unchanged):
- Request: one JSON line ending with `\n`; `op: "agent"` accepts `mode: "read" | "edit"` (default `read`) and
  `commands: bool` (only has an effect in edit mode).
- In edit mode, the worker emits `{"v":1,"kind":"approval","request":{id, kind:"write"|"command", summary, path, op,
  diff, notes, reason, category, network, destructive}}` then WAITS on stdin for
  `{"v":1,"kind":"decision","id":<same id>,"approve":true|false,"comment":"…"}`. Any deviation (closed channel,
  invalid JSON, different id, `approve` not the boolean `true`) counts as a DENIAL.
- Result: `{answer, stop, mode, session, changes:[{id, op, path}]}`; `op: "changes"` (history) and
  `op: "undo", session` (undo, conflicts reported).
- Rust: `Operation::Agent { question, mode, commands }`, `Changes`, `Undo { session }`; stdin kept open for
  edit-mode generations; command `qce_decide(run_id, id, approve, comment)`; `approval` frames relayed.
- Interface: "Read-only / Approved edits" switch (+ "Commands") in the composer; `Approval.tsx` panel
  (colored diff or command with its reason, network/destructive warnings; Apply / Deny / Deny and
  comment). Stopping the generation kills the process: no pending request is applied.
- Protections unchanged: confinement to the chosen folder, sensitive files and `.git/` forbidden, commands without
  a shell in a sandbox (network off), `sudo`/system installs/publishing denied, undoable backups.
- Tests: `apps/desktop/tests/test_worker_edit.py` (5 tests, fake server); real run with Qwen documented in the
  commit message. Not verified: rendering in the Tauri window and Playwright tests (test browser missing).
