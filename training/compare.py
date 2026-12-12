"""Compares two greedy evaluation runs (same held-out problems): pass@1 per language and paired changes.

Usage: python3 training/compare.py data/training/runs/eval-base.jsonl data/training/runs/eval-adapter.jsonl
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path


def load(path: Path) -> dict[str, dict]:
    return {r["id"]: r for r in map(json.loads, path.read_text().splitlines()) if r["k"] == 0}


def sign_test_p(wins: int, losses: int) -> float:
    """Two-sided exact sign test on the discordant pairs."""
    n, k = wins + losses, min(wins, losses)
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def main(a_path: str, b_path: str) -> str:
    a, b = load(Path(a_path)), load(Path(b_path))
    ids = sorted(set(a) & set(b))
    langs = sorted({a[i]["lang"] for i in ids})
    lines = [f"| Language | n | {Path(a_path).stem} | {Path(b_path).stem} | gained | lost |", "|---|---|---|---|---|---|"]
    tw = tl = 0
    for lang in langs + ["TOTAL"]:
        sel = [i for i in ids if lang == "TOTAL" or a[i]["lang"] == lang]
        pa, pb = sum(a[i]["passed"] for i in sel), sum(b[i]["passed"] for i in sel)
        w = sum(b[i]["passed"] and not a[i]["passed"] for i in sel)
        lo = sum(a[i]["passed"] and not b[i]["passed"] for i in sel)
        if lang == "TOTAL":
            tw, tl = w, lo
        lines.append(f"| {lang} | {len(sel)} | {pa} ({pa / len(sel):.1%}) | {pb} ({pb / len(sel):.1%}) | +{w} | -{lo} |")
    lines.append(f"\nPaired sign test on the {tw + tl} changed problems: p = {sign_test_p(tw, tl):.3f}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(main(sys.argv[1], sys.argv[2]))
