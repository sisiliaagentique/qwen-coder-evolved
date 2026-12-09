# Rules for Claude Code in this repository

1. **Preserve the abliterated behavior, without exception.** Never modify, rewrite, requantize or merge the GGUF from `config/model.lock.json`. Any weight adaptation goes through a separate adapter that can be turned off, evaluated on whether it keeps the abliterated behavior.
2. One roadmap step at a time; at the end: tests, report, `PROGRESS.md` update, then STOP until "Move on to the next step" (« Passe à l'étape suivante »).
3. Local first: confirm before any network access, large download, system install or paid API.
4. Execution safeguards always on (`workspace/` sandbox, allowlist, audit log), whatever the model.
5. Never claim an untested result. Limited disk (≈28 GB free): no weight copies.
6. **QCE is a GENERAL-PURPOSE coding agent** (an experimental alternative to assistants such as Claude Code), not a specialized assistant. No preferred language or framework in system prompts, tools, benchmarks or training data. Languages by relevance: Python, JavaScript, TypeScript, C, C++, Rust, Go, Luau, Bash, then the rest. Evaluations to diversify: algorithms, reasoning, debugging, architecture, web, automation, systems, defensive security, tool use. Benchmark `v1` is kept for comparability; new sets are diversified. Already validated steps are not changed for this reason alone.
7. Priority: general capability, autonomy, reliability, reasoning — always measured, never claimed.
