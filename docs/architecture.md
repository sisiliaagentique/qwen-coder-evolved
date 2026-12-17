# Architecture — Qwen Coder Evolved

## 1. Measured inventory (2026-11-10)

### Machine
| Item | Value | Source |
|---|---|---|
| Machine | MacBook Pro, Apple M2 (GPU family Apple8, Metal 4) | llama.cpp logs, LM Studio survey |
| OS | macOS 26.3.1 | LM Studio hardware survey |
| Unified RAM | 16 GB; recommended Metal GPU budget 12.7 GB | Activity Monitor, Metal logs |
| Memory pressure at audit time | 13.96 GB used, 6.11 GB compressed, 1.05 GB swap | Activity Monitor |
| Disk | 461 GB, **28 GB free (95% used)** | `df` |
| Python / Node / Git | to be confirmed by `scripts/audit.py` | — |

### LM Studio
| Item | Value |
|---|---|
| Application | 0.4.12 (`/Applications/LM Studio.app`), update available (not applied) |
| Engines | llama.cpp Metal 2.14.0 (GGUF), MLX 1.14.0 (safetensors) |
| Server | `http://127.0.0.1:1234`, local network **off**, authentication off, CORS off, JIT loading on (TTL 60 min) |
| Advertised endpoints | LM Studio REST v1 (`/api/v1/*`), OpenAI-compatible (`/v1/models`, `/v1/chat/completions`, `/v1/completions`, `/v1/responses`, `/v1/embeddings`), Anthropic-compatible (advertised in the UI) |
| Model loading | 29/29 layers on GPU, flash attention on, `n_ctx=4096`, `n_parallel=4` |
| Other models | Nomic Embed Text v1.5 (Q4_K_M, 80 MB), useful for RAG (step 8) |
| `lms` CLI | binary present in `~/.lmstudio/bin`, not on the PATH |

### Model
See `config/model.lock.json` (hash, size, context, template).
Author's recommendations: temperature 0.6-0.8, top-p 0.9, min-p 0.05-0.1, neutral system prompt,
Q6_K suggested (we keep Q4_K_S: limited RAM and disk).

## 2. Constraints driving the stack
1. **Memory**: 4.46 GB model + KV cache. At 32k tokens the KV (28 layers × 4 KV heads × 128 dim × 2 × fp16) ≈ 1.8 GB per sequence; with `n_parallel=4` the unified cache stays shared. The machine already swaps: aim for 8-16k context, to be measured in step 1.
2. **Disk**: 28 GB free. No weight copies, no Q6_K, no fp16 HF checkpoint (~15 GB) before freeing space. Potential blocker for step 12.
3. **Fine-tuning**: a Q4 GGUF cannot be trained directly. It will need the safetensors checkpoint (abliterated, or base + the same Heretic procedure) and MLX-LM for a LoRA. 16 GB makes a 7B QLoRA possible but tight. To be assessed in step 12, without downloading anything before then.

## 3. Proposed stack (validated step by step)
- **Language**: typed Python 3.11+; `unittest` tests (stdlib). `mypy`/`ruff`/`pytest` to be added later with consent (download).
- **LLM client**: standard library (`urllib`) against LM Studio's OpenAI-compatible API, LM Studio REST v1 for model management. Step 1 choice: zero dependencies to download; `httpx` remains an option if a measured need appears.
- **Config**: `.env` + `config/*.toml`.
- **Sandbox**: dedicated workspace `~/Developer/qwen-coder-evolved/workspace/`, resolved and confined paths; execution through an allowlisted subprocess (step 6).
- **Storage**: SQLite (memory, FTS5), lightweight vectors later.

## 3.1 LM Studio client (step 1) — measured findings
| Finding (2026-11-10, LM Studio 0.4.12) | Consequence in the client |
|---|---|
| OpenAI-compatible `/v1/*`, `/api/v1/models` (LM Studio REST), Anthropic `/v1/messages`: all present | Chat through `/v1/chat/completions`; metadata through `/api/v1/models` (fallback `/api/v0`) |
| Unknown endpoint → **HTTP 200** + `{"error": "Unexpected endpoint or method…"}` | Any response carrying an `error` field is an error, whatever the HTTP code |
| `POST {}` on an existing endpoint → validation error | Endpoint detection without triggering a generation |
| **Unknown model id → answer silently served by the loaded model** | Lock: `verify_model()` before chat + rejection of any answer whose `model` ≠ locked id |
| No tokenization endpoint; exact `usage` returned (also when streaming with `include_usage`) | Conservative estimate (3 bytes/token + ChatML/tool overhead), recalibrated on `usage.prompt_tokens`, factor bounded to [1; 3] |
| `seed` + `temperature=0` → identical outputs | Reproducibility usable for the benchmark (step 2) |
| Structured `tool_calls` returned (OpenAI format), `trained_for_tool_use=false` on the LM Studio side | Parsing ready; tool-calling reliability to be measured in step 2 |

Modules: `src/qce/config.py` (Settings, ModelLock, `.env`), `src/qce/lmstudio/{client,context,errors}.py`,
`src/qce/logging_setup.py` (rotating logs `logs/qce.log`, metadata only, token filter),
`src/qce/cli.py` (`qce check | models | chat`), `bin/qce` (launcher, no install needed).

## 3.2 Evaluation (step 2)
`src/qce/evaluation/`: `tasks.py` (TOML loading, SHA-256 manifest), `sandbox.py` (isolated execution with
`sandbox-exec`), `extract.py` (code/answer extraction, refusal detection), `graders.py` (7 grading types),
`runner.py` (execution, validation, reports), `sysinfo.py` (versions, memory). Set `benchmarks/v1/`.
Details: [`benchmark.md`](benchmark.md).

## 3.3 Read-only agent (step 4)
```
question ─► model (tool_calls) ─► validation ─► execution ─► result (marked as "data") ─► model …
                                  │ strict JSON schema (types, enum, bounds, unknown keys)
                                  │ Workspace policy (realpath, confinement, sensitive files)
                                  │ authorization (auto read-only | --ask)
                                  └ anti-repetition, iteration limit, stop after 3 errors
```
- `src/qce/permissions/policy.py`: `Workspace.resolve()` (confinement, links, `..`), sensitive patterns, `Limits`.
- `src/qce/tools/readonly.py`: 4 tools + schemas; Git = closed list of actions, options neutralizing hooks,
  fsmonitor, pager, external diff and textconv, global config ignored, run under `sandbox-exec` with no writes
  and no network; the Git log exposes neither names nor emails.
- `src/qce/agent/`: loop, context compaction (old results removed, the most recent one truncated but
  never deleted), JSONL audit log (metadata and fingerprints only).

## 3.4 Approved, undoable writes (step 5)
```
write tool call ─► Proposal (diff computed, NOTHING is written)
   ─► mandatory human approval (yes / no / no + comment sent back to the model)
   ─► apply: target unchanged since the proposal? → atomic write (tmp + rename, mode kept)
   ─► log + copy of the previous state (data/checkpoints/<workspace fingerprint>/, outside the workspace)
qce changes undo: reverse order, refused if the file was modified since (conflict) unless --force
```
- `src/qce/tools/write.py`: `create_directory`, `create_file`, `edit_file` (unique exact → whitespace-tolerant if
  unique → error listing the lines of each occurrence), `insert_lines`; forbidden: outside the workspace, sensitive files, `.git/`,
  writing through a link, > 100 KB; "file with the same name" suggestions when a path is not found.
- `src/qce/permissions/checkpoints.py`: append-only JSONL log, content-addressed blobs, undo with conflicts.
- `src/qce/agent/edit_agent.py`: language-agnostic prompt; a failed write blocks later writes to the same
  file in the same turn; a single retry if the model writes a diff as text instead of calling the tool; ≤ 30 writes.
- Logs: never the written content (only its size), even for invalid calls.

## 3.5 Controlled execution and bug fixing (step 6)
```
run_command(command) ─► shlex (no shell) ─► classify: auto | ask (approval) | deny
   ─► source snapshot ─► sandbox-exec (network off*, writes = workspace + tmp, /Users and sensitive files unreadable)
   ─► truncated output + changed files reported and undoable          (* except an approved command that needs it)
qce fix: tests ─► [cycle ≤ 3: source localization + lightweight agent (4 tools) ─► approved diffs ─► tests] ─► stop
```
Modules: `tools/executor.py`, `permissions/commands.py`, `agent/fix_loop.py`; demos in `examples/bugfix/`.

**Anti-copy (2026-12-17).** Measured on 2026-12-12 (`reports/repair/`): with greedy decoding the 7B model answers a
failure report by repeating its previous attempt word for word. Two rules, both off the weights:
- agent loop (`ReadOnlyAgent`, so every mode): a turn whose calls are exactly those of the previous turn is sampled
  again (temperature 0.7, another seed, at most 2 times) before the repetition is accepted; the copy is never shown
  to the model. `ReadOnlyAgent.max_resamples = 0` turns it off. Each resample is audited (`resample` event).
- `qce fix`: cycle 1 is greedy, the next cycles are sampled (0.7, seed = cycle); a greedy cycle that applied no fix
  is followed by a sampled one instead of stopping.
Every write and command still goes through the same validation, approval and sandbox.
Note for the graphical interface: [`ui-integration.md`](ui-integration.md).

## 3.6 Persistent memory (step 7)
- `src/qce/memory/store.py`: SQLite per workspace (`data/memory/<fingerprint>.sqlite`, outside the workspace, 600), `memories`
  table + FTS5 index synced by triggers, `memory_log` (operations without content), `secure_delete` + `VACUUM`.
- `src/qce/memory/secrets.py`: secrets refused (known patterns, assignments, URLs with credentials, Luhn, entropy).
- Agent: "Project memory" block (preferences and decisions, then search; ≤ 1,200 characters, with provenance),
  `memory_search` and `remember` tools (approval required, secrets refused before approval), retry if
  the user asks to remember something without a `remember` call, retry then warning if an `#id` citation does not exist.

## 3.7 MCP client (step 9)
- `src/qce/mcp/client.py`: stdio JSON-RPC 2.0, standard library only; protocol 2025-06-18 (2025-03-26 and 2024-11-05
  accepted); no client capability declared, so requests from the server (sampling, roots, elicitation) are refused.
  Server started without a shell, minimal environment, `sandbox-exec` by default (no network, no reading of `/Users`,
  `/private/tmp`, `/private/var/folders`, `/Volumes` except the configured `read_paths`, writes in a scratch folder).
- `src/qce/mcp/config.py`: `config/mcp.toml`; trust `trusted` | `third-party`; a third-party server cannot leave the
  sandbox; literal `env` only.
- `src/qce/mcp/grants.py`: off / ask / auto per tool in `data/mcp/grants.json`, pinned to a SHA-256 of the definition.
- `src/qce/mcp/registry.py`: tools exposed as `mcp_<server>_<tool>` (single underscores: the 7B model rewrites
  double ones), at most 8; per call: current permission, definition check, schema validation (`schema.py`), outbound
  guard (secrets, sensitive paths, approval for random-looking strings), approval, timeout, truncated and neutralized
  result marked as external data; after a result with instruction-like wording, every later call needs approval.

## 4. Sandbox and rollback
- **Repository**: `~/Developer/qwen-coder-evolved/`. The model stays in `~/.lmstudio/models/`, read-only for the project.
- **Agent workspace**: `workspace/` (ignored by Git), the only folder the agent may write to from step 5 on.
- **Rollback**:
  - Code: Git, one commit per completed step, tag `etape-N`.
  - Model: nothing to restore, it is never touched. `scripts/audit.py` rechecks the SHA-256; if it differs, download the `nyan-ame/Qwen2.5-Coder-7B-Instruct-Abliterated-GGUF` repository again (with your consent).
  - LM Studio: no setting changed by the project. The only action taken in step 0: starting the server and loading the model, both reversible (Status button, Eject).
  - Uninstall: delete the repository folder. Nothing is installed system-wide.

## 5. Target structure (created progressively)
```
qwen-coder-evolved/
  README.md  PROGRESS.md  CLAUDE.md  .env.example  .gitignore
  config/model.lock.json
  docs/architecture.md
  scripts/audit.py
  reports/audit/
  # later: src/{lmstudio,agent,tools,permissions,memory,rag,mcp,evaluation,ui}, tests/, training/
```
