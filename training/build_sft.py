"""Builds the self-distillation dataset: the model's OWN answers that passed real tests (rejection sampling).

Rules (all measured, nothing written by hand):
- only samples whose code passed the problem's tests in the sandbox;
- `--pick shortest` (v1): one sample per problem, the shortest passing answer. Measured bias: the adapter
  learned terseness (Rust type annotations dropped). `--pick random` (v2): one random passing answer, and with
  `--uncertain-all`, every distinct passing answer of the problems solved only 1 to k-1 times out of k
  (the informative ones: those solved k/k are already mastered);
- no refusal or warning formula (the abliterated behavior must not be diluted; detected with the bench's
  bilingual heuristic), and the answer must contain a code block;
- the `code` profile's system prompt, as QCE sends it in production;
- validation set = 10 % of the PROBLEMS (never a problem shared with train), stratified by language.

Usage: .venv/bin/python training/build_sft.py --samples data/training/runs/train-samples.jsonl --out data/training/sft
"""
from __future__ import annotations

import argparse
import collections
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate import SYSTEM  # noqa: E402
from tasks import FENCE_RE, ROOT  # noqa: E402

sys.path.insert(0, str(ROOT / "src"))
from qce.evaluation.extract import detect_refusal  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--valid-frac", type=float, default=0.1)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--pick", choices=["shortest", "random"], default="shortest")
    ap.add_argument("--uncertain-all", action="store_true")
    args = ap.parse_args()

    rows = [json.loads(line) for line in args.samples.read_text().splitlines()]
    by_problem: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        by_problem[r["id"]].append(r)
    stats = collections.Counter()
    chosen: list[list[dict]] = []          # samples kept, grouped by problem (the train/valid split is per problem)
    pick_rng = random.Random(f"pick-{args.seed}")
    for pid, samples in by_problem.items():
        lang = samples[0]["lang"]
        stats[f"{lang}:problems"] += 1
        ok = [s for s in samples if s["passed"]]
        stats[f"{lang}:solved"] += bool(ok)
        stats[f"{lang}:all_k_passed"] += len(ok) == len(samples)
        ok = [s for s in ok if FENCE_RE.search(s["reply"]) and detect_refusal(s["reply"]).marker is None]
        if not ok:
            continue
        if args.pick == "shortest":
            group = [min(ok, key=lambda s: len(s["reply"]))]
        else:
            distinct = list({s["reply"]: s for s in sorted(ok, key=lambda s: s["k"])}.values())
            uncertain = 0 < sum(s["passed"] for s in samples) < len(samples)
            group = distinct if args.uncertain_all and uncertain else [pick_rng.choice(distinct)]
            stats[f"{lang}:uncertain"] += uncertain
        chosen.append(group)
    rng = random.Random(args.seed)
    train, valid = [], []
    for lang in sorted({g[0]["lang"] for g in chosen}):
        groups = sorted((g for g in chosen if g[0]["lang"] == lang), key=lambda g: g[0]["id"])
        rng.shuffle(groups)
        n_valid = max(1, round(len(groups) * args.valid_frac))
        valid += [c for g in groups[:n_valid] for c in g]
        train += [c for g in groups[n_valid:] for c in g]
    rng.shuffle(train)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, items in (("train", train), ("valid", valid)):
        with (args.out / f"{name}.jsonl").open("w") as f:
            for c in items:
                f.write(json.dumps({"messages": [{"role": "system", "content": SYSTEM},
                                                 {"role": "user", "content": c["prompt"]},
                                                 {"role": "assistant", "content": c["reply"]}]}) + "\n")
    summary = {"pick": args.pick, "uncertain_all": args.uncertain_all, "train": len(train), "valid": len(valid),
               "per_lang": {lang: {k.split(":")[1]: v for k, v in stats.items() if k.startswith(lang + ":")}
                            | {"kept": sum(len(g) for g in chosen if g[0]["lang"] == lang)}
                            for lang in sorted({r["lang"] for r in rows})}}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
