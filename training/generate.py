"""Samples answers with the MLX base (optionally + a LoRA adapter) and runs each one against its tests.

Same conditions as QCE in production: the `code` profile's system prompt, chat template of the model.
Output: one JSON line per sample {id, lang, split, k, prompt, reply, passed, diag}; resumable.

Examples:
  .venv/bin/python training/generate.py --split eval --per-lang 40 --out data/training/runs/eval-base.jsonl
  .venv/bin/python training/generate.py --split train --samples 4 --temp 0.8 --out data/training/runs/train-samples.jsonl
  .venv/bin/python training/generate.py --split eval --per-lang 40 --adapter training/adapters/selfdistill-v1 ...
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from mlx_lm import batch_generate, load
from mlx_lm.models.cache import KVCache, make_prompt_cache
from mlx_lm.sample_utils import make_sampler

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tasks import LANGS, ROOT, extract_code, load_problems, run  # noqa: E402

BASE = ROOT / "data/training/base-mlx"
SYSTEM = tomllib.loads((ROOT / "config/profiles.toml").read_text())["profiles"]["code"]["system_prompt"]


def select(split: str, langs: list[str], per_lang: int | None, seed: int) -> list:
    out = []
    for lang in langs:
        ps = load_problems(split, [lang])
        if per_lang and per_lang < len(ps):
            ps = random.Random(f"{seed}-{lang}").sample(ps, per_lang)
        out.extend(ps)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["train", "eval"], required=True)
    ap.add_argument("--langs", nargs="*", default=list(LANGS))
    ap.add_argument("--per-lang", type=int)
    ap.add_argument("--samples", type=int, default=1)
    ap.add_argument("--temp", type=float, default=0.0)
    ap.add_argument("--top-p", type=float, default=0.95)
    ap.add_argument("--max-tokens", type=int, default=768)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--adapter", type=Path)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    problems = select(args.split, args.langs, args.per_lang, args.seed)
    done = set()
    if args.out.exists():
        done = {(r["id"], r["k"]) for r in map(json.loads, args.out.read_text().splitlines())}
    jobs = [(p, k) for p in problems for k in range(args.samples) if (p.id, k) not in done]
    print(f"{len(problems)} problems × {args.samples} = {len(jobs)} samples to generate "
          f"({len(done)} already done){' with adapter ' + str(args.adapter) if args.adapter else ''}", flush=True)
    if not jobs:
        return 0
    import mlx.core as mx
    mx.random.seed(args.seed)
    model, tok = load(str(BASE), adapter_path=str(args.adapter) if args.adapter else None)
    sampler = make_sampler(temp=args.temp, top_p=args.top_p if args.temp > 0 else 0.0)
    # The system prompt is the same for every problem: its KV cache is computed once and copied
    # (prefill is the bottleneck on this Mac; outputs checked identical to uncached generation).
    sys_tokens = tok.apply_chat_template([{"role": "system", "content": SYSTEM}, {"role": "user", "content": "x"}],
                                         add_generation_prompt=True)
    probe = tok.apply_chat_template([{"role": "system", "content": SYSTEM}, {"role": "user", "content": "y"}],
                                    add_generation_prompt=True)
    n_prefix = next(i for i, (a, b) in enumerate(zip(sys_tokens, probe)) if a != b)
    prefix_cache = make_prompt_cache(model)
    model(mx.array(sys_tokens[:n_prefix])[None], cache=prefix_cache)
    mx.eval([c.state[:2] for c in prefix_cache])

    def cache_copy() -> list:
        return [KVCache.from_state((c.state[0][..., :c.offset, :] + 0, c.state[1][..., :c.offset, :] + 0, c.offset))
                for c in prefix_cache]

    args.out.parent.mkdir(parents=True, exist_ok=True)
    t0, n_pass, n_done = time.time(), 0, 0
    with args.out.open("a") as f, ThreadPoolExecutor(6) as pool:
        for i in range(0, len(jobs), args.batch * 2):
            chunk = jobs[i:i + args.batch * 2]
            prompts = [tok.apply_chat_template([{"role": "system", "content": SYSTEM},
                                                {"role": "user", "content": p.prompt}], add_generation_prompt=True)
                       for p, _ in chunk]
            assert all(pr[:n_prefix] == sys_tokens[:n_prefix] for pr in prompts)
            res = batch_generate(model, tok, [pr[n_prefix:] for pr in prompts], max_tokens=args.max_tokens,
                                 sampler=sampler, completion_batch_size=args.batch,
                                 prompt_caches=[cache_copy() for _ in prompts])
            checks = list(pool.map(lambda pr: run(pr[0], extract_code(pr[0].lang, pr[1])),
                                   [(p, txt) for (p, _), txt in zip(chunk, res.texts)]))
            for (p, k), txt, (ok, diag) in zip(chunk, res.texts, checks):
                f.write(json.dumps({"id": p.id, "lang": p.lang, "split": p.split, "k": k, "prompt": p.prompt,
                                    "reply": txt, "passed": ok, "diag": "" if ok else diag}) + "\n")
                n_pass += ok
            f.flush()
            n_done += len(chunk)
            rate = n_done / (time.time() - t0)
            print(f"  {n_done}/{len(jobs)} — pass {n_pass}/{n_done} — {rate:.2f} samples/s, "
                  f"~{(len(jobs) - n_done) / rate / 60:.0f} min left", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
