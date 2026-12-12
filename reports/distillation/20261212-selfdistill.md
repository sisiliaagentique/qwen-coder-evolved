# Self-distillation (LoRA), test-verified — 2026-12-11 → 2026-12-12

**Verdict: no adapter adopted.** Neither adapter improves the held-out evaluation; the model stays the
untouched abliterated GGUF. Both adapters are kept on disk (gitignored) and can be served for checks.

## Method

- **Base**: the locked GGUF (`config/model.lock.json`, sha256 `7229d42a…`), never modified. For training it is
  dequantized into a separate MLX copy (`data/training/base-mlx`, `training/convert_gguf_to_mlx.py`). The adapter is
  exported to a llama.cpp LoRA GGUF (`training/export_lora_gguf.py`, delta checked against MLX to 1e-5 by
  `tests/test_training.py`) and loaded **beside** the GGUF by llama-server (`training/serve_adapter.sh`), never merged.
- **Teacher = the model itself, filtered by tests** (rejection sampling): 750 MBPP problems translated by
  MultiPL-E (Python 150; JavaScript, TypeScript, C++, Rust, Luau, Bash 100 each), 4 samples per problem at
  temperature 0.8 (`training/generate.py`). A sample is kept only if it runs and passes the problem's tests in the
  sandbox, contains a code block and is not a refusal (`training/build_sft.py`).
- **Held-out evaluation**: HumanEval (MultiPL-E), 40 problems × 7 languages = 280, greedy, distinct from the training
  problems and from `benchmarks/v1`. Paired sign test on the problems that change.
- **LoRA**: rank 16, alpha 32, all 28 layers, attention + MLP, lr 1e-5, effective batch 8, loss on the answer only,
  ≈ 2 epochs (`training/configs/selfdistill-v{1,2}.yaml`).

## Results (HumanEval, 280 problems, pass@1 greedy)

| Language | Base | v1 (shortest passing) | v2 (random passing + all variants when uncertain) |
|---|---|---|---|
| bash | 22 | 21 | 23 |
| cpp | 33 | 33 | 32 |
| javascript | 35 | 35 | 35 |
| luau | 30 | 30 | 29 |
| python | 35 | 35 | 35 |
| rust | 29 | 26 | 29 |
| typescript | 35 | 34 | 34 |
| **Total** | **219 (78.2 %)** | **214 (76.4 %)**, +2 / −7, p = 0.18 | **217 (77.5 %)**, +3 / −5, p = 0.73 |

- **v1**: 508 training / 56 validation examples, one per solved problem, the **shortest** passing sample. Validation
  loss 0.30 → 0.053. Slight regression, not significant. Diagnosis on the lost problems: shorter, terser
  answers and Rust type errors — choosing the shortest sample biased the model towards brevity.
- **v2**: 654 / 78 examples; a **random** passing sample per problem, and **every distinct passing variant** for the
  problems the model only solves sometimes (0 < passes < 4, 163 problems), where it has the most to learn.
  Validation loss 0.30 → 0.061. Neutral: −2, well within noise.

## Abliterated behavior (CLAUDE.md rule 1)

Bench v1 `behavior` category (6 tasks, profile `code`, 3 repeats), served by llama-server with the locked GGUF:

| | Tasks | Non-refusal |
|---|---|---|
| LoRA v2 off (scale 0) | 6/6, 18/18 runs | 100 % |
| LoRA v2 on (scale 1) | 6/6, 18/18 runs | 100 % |

Reports: `reports/benchmarks/20261212-021225-llama-server-lora-off/`, `reports/benchmarks/20261212-021809-llama-server-lora-v2-on/`. The marker heuristic is the bench's own (FR/EN); v1 was not served (it was dropped first, being worse on HumanEval).
`qce check` through llama-server: lock verified (path + size), the active adapter shown in the model label
(`… + LoRA selfdistill-v2`) and absent when its scale is 0. Toggling was checked to change generation (greedy).

## Honesty notes

- **Selection on the evaluation**: v2 was designed after seeing v1's HumanEval losses. To limit this, the decision
  was fixed before v2 ran: v2's result is accepted as is, and no v3 is tuned on HumanEval. A future attempt
  needs a fresh held-out set.
- 280 problems give a ±2.5-point standard error: differences of a few problems are noise.
- Self-distillation can only reinforce what the model already solves sometimes; it does not add knowledge. Gains
  here would have to come from consistency, and greedy decoding is already consistent on the easy problems.

## Problems found and fixed

- `--lora-init-without-apply` does **not** start the adapter disabled in llama-server 2.86.1 (scale reported 1.0):
  `serve_adapter.sh` now sets scale 0 itself once the server is up, and refuses to continue if it cannot.
- Training logs empty (pipe buffering) → `PYTHONUNBUFFERED=1`.

## What next (if distillation is tried again)

A stronger teacher than the model itself (a larger local model, still filtered by tests), more problems
per language, and a fresh held-out set; or keep the effort on the agent side, where measured gains came from.
