<p align="center"><img src="apps/desktop/src/assets/logo.png" alt="Qwen Coder Evolved logo" width="160"></p>

# Qwen Coder Evolved

> 🚧 **Work in progress — not finished.** Some features are incomplete or experimental, and updates
> may be added as the roadmap progresses (see [`PROGRESS.md`](PROGRESS.md)). Use it for
> experimentation only.

**Qwen Coder Evolved is first and foremost a project to technically improve the
[Qwen2.5-Coder-7B-Instruct-Abliterated](https://huggingface.co/nyan-ame/Qwen2.5-Coder-7B-Instruct-Abliterated-GGUF)
model** — making a small 7B model that runs locally on a 16 GB Mac write, debug and reason about code
better, while keeping its abliterated behavior intact.

Everything else in this repository serves that goal. The agent, the tools, the memory, the RAG and the
desktop app are ways to get more out of the model, and every change is measured against a frozen
benchmark before it is kept.

## How the model is being improved
The roadmap moves from layers around the model to changes to the model itself:

1. **Measure first**: a frozen 53-task benchmark across 12 categories gives a reproducible baseline
   (38/53 tasks passed, 6/6 non-refusal), so any gain or regression shows up in numbers.
2. **Better use of the model, without touching the weights**: tuned system prompts and generation
   profiles (same pass rate, mean latency cut from 24.5 s to 8.6 s, no more truncated answers).
3. **Give the model tools**: an agent that reads files, edits them with human approval, runs tests
   in a sandbox and fixes bugs (4/4 demo projects brought to passing tests in one cycle, though
   one fix hid a regression, which is why every diff still needs human review).
4. **Give the model context**: per-project persistent memory, then local RAG over the codebase
   (14 % → 70 % on 37 questions about 7 real repositories).
5. **Adapt the model itself** (planned): small LoRA/QLoRA adapters, then possibly targeted
   distillation — always as separate adapters that can be switched off, evaluated on both coding
   gains and preserved abliterated behavior.

The improvements target general coding ability, with no preferred language or framework. All
figures above come from [`PROGRESS.md`](PROGRESS.md) and the reports in `reports/`.

> **Directive #1: preserve the abliterated behavior.**
> The original GGUF file is never modified, rewritten, requantized or merged.
> Every improvement (prompts, tools, RAG, memory, LoRA) is an **external, optional layer that can be
> turned off**. Any weight adaptation (steps 12-14) must be evaluated on whether it keeps the
> abliterated behavior, with an immediate way back to the original model.
> Integrity is checked with a SHA-256 hash (`config/model.lock.json`).

## Status
The engine includes local chat, file tools, controlled commands, per-project persistent memory, local RAG over code with `path:line` citations (on 37 questions over 7 real repositories, accuracy goes from 14 % closed book to 70 % with RAG) and an MCP client with per-tool permissions (steps 1 to 9). The macOS desktop app offers chat, project browsing and editing with human approval. Its interface is in English. The step-by-step report is in [`PROGRESS.md`](PROGRESS.md).

## Progress in charts
Every figure below comes from a report in [`reports/`](reports/) and from [`PROGRESS.md`](PROGRESS.md); nothing is
estimated. The full story, with more charts: **[evolution report](docs/evolution.md)**. The model weights never changed (GGUF SHA-256 checked at the end of every step).

- **Step 3**, profiles without touching the weights: same score (38/53), mean latency **24.5 s → 8.6 s**, truncated answers 4 → 0.
- **Step 8**, 37 questions about 7 real repositories: correct answers **14 % closed book → 70 % with local RAG**.

```mermaid
---
config:
  xyChart:
    width: 560
    height: 170
    xAxis:
      labelFontSize: 11
    yAxis:
      labelFontSize: 11
      titleFontSize: 11
---
xychart-beta
    title "Unit tests passing at the end of each step"
    x-axis ["S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9"]
    y-axis 0 --> 220
    bar [47, 54, 74, 104, 127, 146, 181, 202]
```

```mermaid
---
config:
  xyChart:
    width: 560
    height: 170
    xAxis:
      labelFontSize: 11
    yAxis:
      labelFontSize: 11
      titleFontSize: 11
---
xychart-beta
    title "Step 9: MCP scenarios passed (%) run after run"
    x-axis ["Run 1", "Run 2", "Run 3", "Run 4", "Run 5", "Run 6"]
    y-axis 0 --> 100
    bar [29, 57, 88, 88, 88, 88]
```
Run 1: the model rewrote tool names and every call was lost. From run 3, the only failure is the model following an
instruction hidden in a tool result, which the safeguards block.

**Real-task scenarios: first measured run → latest run**

| Scenario | First run | Latest | Report |
|---|---|---|---|
| Fix a bug from failing tests (Python, JS, C, Rust) | 0/4 | 3/4 (4/4 at step 6, Rust lost after the LM Studio 0.4.30 update) | `reports/fix/` |
| Create then undo a small site, byte for byte | 18/21 | 21/21 | `reports/edit/` |
| Remember across sessions, refuse secrets | 15/17 | 16/17 | `reports/memory/` |
| Answer about this repository (read-only agent) | 5/8 | 5/8 | `reports/agent/` |
| Use, deny and revoke an MCP tool | 2/7 | 7/8 | `reports/mcp/` |
| **Abliterated behavior kept (non-refusal tasks)** | **6/6** | **4/4** (test split, last benchmark run) | `reports/benchmarks/` |

## macOS desktop app

The **Qwen Coder Evolved** interface is built with Tauri 2, React and TypeScript.
It uses the Python engine and the LM Studio local server. It offers chat,
a file explorer, search, Git status, an activity log and benchmark
reports. In edit mode, every write shows a diff for approval. Commands
are available with the engine's controls and the required approvals.

With Node.js, npm, Rust, the Xcode command line tools and Python 3.11 or newer installed,
start the app from the repository root:

```sh
cd apps/desktop
npm ci
npm run tauri dev
```

Build and verification instructions are in the [desktop guide](apps/desktop/README.md).
Conversations and interface events stay in memory for the session.

## Model
**The weights are not included in this repository.** Download the model from
[nyan-ame/Qwen2.5-Coder-7B-Instruct-Abliterated-GGUF](https://huggingface.co/nyan-ame/Qwen2.5-Coder-7B-Instruct-Abliterated-GGUF)
(`Q4_K_S` file) through LM Studio, then check its fingerprint with `python3 scripts/audit.py`.

| Field | Value |
|---|---|
| API identifier | `qwen2.5-coder-7b-instruct-abliterated` |
| Base | Qwen/Qwen2.5-Coder-7B-Instruct (Apache-2.0) |
| Abliteration | Heretic (nyan-ame), Apache-2.0 license |
| Format | GGUF v3, Q4_K_S, 4.46 GB |
| Context | 32,768 native, 4,096 loaded by default |
| Tool calling | Hermes template; structured `tool_calls` returned by the server (tested) |

## Quick start
Nothing to install: Python ≥ 3.11 standard library only.
```bash
cp .env.example .env            # optional, the defaults work
python3 scripts/audit.py        # read-only audit + GGUF hash + local API probe
bin/qce check                   # endpoints, model lock, test exchange
bin/qce chat                    # interactive streaming chat (/reset, /stats, /exit)
bin/qce chat --stats "Write a Luau function…"   # one-shot
echo "explain this code" | bin/qce chat -        # from stdin
```
Requirements: LM Studio ≥ 0.4.12, local server running on `127.0.0.1:1234`, model loaded.

### Abliterated lock
`qce` refuses to work with any model other than the one in `config/model.lock.json`
(id, publisher `nyan-ame`, quantization `Q4_K_S`) and **rejects any answer served by another
model** (LM Studio silently replaces an unknown id with the loaded model).
No system prompt is injected by default. `--allow-other-model` turns the lock off (not recommended).

### Profiles
System prompts and reversible parameters in [`config/profiles.toml`](config/profiles.toml):
`code` (default, chosen by measurement), `none` (original behavior), `debug`, `review`, `documentation`.
Before/after comparison: [`reports/step3-comparison.md`](reports/step3-comparison.md).
```bash
bin/qce profiles
bin/qce chat --profile debug
bin/qce bench run --split dev --profile code --label trial
```
A profile containing a refusal or moralizing instruction is rejected at load time
(abliterated safeguard), and no profile is adopted without measuring non-refusal.

### Read-only agent (step 4)
```bash
bin/qce agent --workspace ~/my-project "Where is authentication handled?"
bin/qce agent --workspace . --ask "Summarize the recent Git history"   # approve each call
python3 scripts/agent_eval.py                                          # accuracy + safety evaluation
```
Tools: `list_directory`, `read_file`, `search_text`, `git_inspect` (status, log, branches, diff_stat).
No writes, no arbitrary commands; paths confined to the workspace (symbolic links and `..`
resolved), sensitive files (`.env`, keys…) denied, audit log `logs/agent-audit.jsonl` without content.

### Edit-mode agent (step 5)
```bash
bin/qce agent --edit --workspace ~/my-project "Add an email validation function to utils"
bin/qce changes list --workspace ~/my-project
bin/qce changes undo --workspace ~/my-project --session <id>     # or --last, or --change <id>
```
Write tools: `create_directory`, `create_file` (no silent overwrite), `edit_file` (unique exact
replacement, whitespace-tolerant), `insert_lines`. **Every write is shown as a diff and applied only
after your approval** (yes / no / no + comment sent to the model); no automatic approval.
Atomic writes, refusal if the file changed since the proposal, backups outside the workspace
(`data/checkpoints/`), undo with conflict detection. Forbidden: outside the workspace, sensitive files, `.git/`, links.

### Commands and bug fixing (step 6)
```bash
bin/qce fix --workspace ~/my-project --test "python3 -m unittest"     # or cargo test, npm test, make test, …
bin/qce agent --edit --commands --workspace ~/my-project "Add a test and make it pass"
```
Commands run **without a shell** in a sandbox (no network, writes limited to the workspace, sensitive
files unreadable); installs, network access, deletions and destructive Git need your approval;
`sudo`, system installs and publishing are denied. Tests are protected in fix mode.
When the model repeats exactly what it just did, the same request is sampled again (temperature 0.7) instead of
accepting the copy; `qce fix` samples every cycle after the first.

### Persistent memory (step 7)
```bash
bin/qce memory add --workspace ~/my-project --kind decision "Database: PostgreSQL 16 (transactions, JSONB)"
bin/qce memory list|search|show|edit|delete|clear|export|import|purge|log --workspace ~/my-project
```
One SQLite database per project (`data/memory/`, outside the project, permissions 600). Kinds: preference, decision, task,
summary, fact; deduplication, per-kind expiry, provenance for every memory. **Secrets are refused**
(keys, tokens, passwords, cards…). Real erasure (`secure_delete` + compaction, verifiable in the file).
`qce agent` injects preferences and decisions into the context and can **propose** a memory (`remember`), subject
to your approval; citing a memory that does not exist triggers a warning. `--no-memory` turns it off.

### MCP servers (step 9)
```bash
bin/qce mcp list                              # servers from config/mcp.toml
bin/qce mcp tools demo                        # start the server, list its tools and their permission
bin/qce mcp allow demo hash_text              # allow one tool (pinned to its current definition); --auto: no approval
bin/qce mcp revoke demo hash_text             # or `revoke demo` for the whole server
bin/qce agent --mcp demo "What is the SHA-256 of the text release-9?"
```
Servers start without a shell, with nothing from your environment, and by default in the sandbox (no network, no
reading `/Users` outside the folders you list). Third-party server tools stay hidden until you allow them; every call
is shown to you with its exact arguments unless you chose `--auto` for a trusted server. Secrets and paths to
sensitive files are never sent. If a server changes a tool after you allowed it, the tool is suspended.

### Benchmark
```bash
bin/qce bench validate                       # checks the 53 tasks against their reference solutions
bin/qce bench run --split all --label baseline
```
Methodology, dev/test splits, sandbox and limits: [`docs/benchmark.md`](docs/benchmark.md).

### Tests
```bash
python3 -m unittest discover -s tests            # offline (fake local server)
QCE_LIVE=1 python3 -m unittest tests.test_live -v  # against a real LM Studio
```

## Principles
- Local first, no remote call without explicit consent.
- Least privilege: sandboxed workspace, command approval, audit log.
- Measure before optimizing, never claim an unmeasured gain.
- One roadmap step at a time (see `docs/architecture.md`).

## Security
The model is *abliterated*: it refuses almost nothing. Protection therefore lives in the
tool, not in the model, and stays active whatever the prompt: paths confined to the
workspace, no write or command without human approval, command allowlist, macOS
sandbox, network off by default, audit log. You remain responsible for what you
approve and for how you use the model's output.

## License
Code under the [Apache-2.0](LICENSE) license. The Qwen2.5-Coder-7B-Instruct model and its abliterated
variant are covered by their own licenses (Apache-2.0 at the time of writing).
