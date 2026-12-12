"""Distillation tools (training/): LoRA → GGUF export math and the self-distillation data selection.

These need the training venv (mlx, mlx-lm, gguf); skipped otherwise:
    .venv/bin/python -m unittest tests.test_training -v
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HAVE = all(importlib.util.find_spec(m) for m in ("mlx", "mlx_lm", "gguf", "numpy"))


@unittest.skipUnless(HAVE, "training venv (mlx, mlx-lm, gguf) not available")
class ExportLoraTests(unittest.TestCase):
    def test_gguf_lora_matches_mlx_delta(self) -> None:
        import gguf
        import mlx.core as mx
        import numpy as np

        sys.path.insert(0, str(ROOT / "training"))
        from export_lora_gguf import export

        rank, scale, d_in, d_out = 4, 2.0, 12, 10
        rng = np.random.default_rng(0)
        a = rng.standard_normal((d_in, rank)).astype(np.float32)    # MLX layout: (in, r)
        b = rng.standard_normal((rank, d_out)).astype(np.float32)   # MLX layout: (r, out)
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "toy"
            d.mkdir()
            (d / "adapter_config.json").write_text(json.dumps({"lora_parameters": {"rank": rank, "scale": scale}}))
            mx.save_safetensors(str(d / "adapters.safetensors"), {
                "model.layers.3.self_attn.q_proj.lora_a": mx.array(a),
                "model.layers.3.self_attn.q_proj.lora_b": mx.array(b)})
            out = export(d)
            r = gguf.GGUFReader(str(out))
            alpha = float(r.fields["adapter.lora.alpha"].parts[-1][0])
            t = {x.name: np.array(x.data) for x in r.tensors}
        la, lb = t["blk.3.attn_q.weight.lora_a"], t["blk.3.attn_q.weight.lora_b"]
        self.assertEqual((la.shape, lb.shape), ((rank, d_in), (d_out, rank)))
        x = rng.standard_normal(d_in).astype(np.float32)
        mlx_delta = scale * ((x @ a) @ b)                      # MLX: s · B(A x)
        llama_delta = (alpha / rank) * (lb @ (la @ x))         # llama.cpp: alpha/r · B (A x)
        np.testing.assert_allclose(llama_delta, mlx_delta, rtol=1e-5, atol=1e-5)


@unittest.skipUnless(HAVE, "training venv (mlx, mlx-lm, gguf) not available")
class BuildSftTests(unittest.TestCase):
    def run_build(self, rows: list[dict], *extra: str) -> tuple[list[dict], list[dict], dict]:
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "s.jsonl", Path(tmp) / "out"
            src.write_text("".join(json.dumps(r) + "\n" for r in rows))
            subprocess.run([sys.executable, str(ROOT / "training/build_sft.py"), "--samples", str(src), "--out", str(out),
                            *extra], check=True, capture_output=True)
            read = lambda n: [json.loads(x) for x in (out / n).read_text().splitlines()]  # noqa: E731
            return read("train.jsonl"), read("valid.jsonl"), json.loads((out / "summary.json").read_text())

    @staticmethod
    def sample(pid: str, k: int, passed: bool, reply: str, lang: str = "python") -> dict:
        return {"id": pid, "lang": lang, "split": "train", "k": k, "prompt": f"solve {pid}", "reply": reply,
                "passed": passed, "diag": ""}

    def rows(self) -> list[dict]:
        code = lambda body: f"```python\n{body}\n```"  # noqa: E731
        rows = []
        for i in range(10):                                   # mastered: 4/4
            rows += [self.sample(f"m{i}", k, True, code("x" * (10 + k))) for k in range(4)]
        rows += [self.sample("u0", 0, True, code("short")), self.sample("u0", 1, True, code("a longer answer")),
                 self.sample("u0", 2, False, code("bad")), self.sample("u0", 3, False, code("bad"))]
        rows += [self.sample("r0", k, True, "I can't help with that.\n" + code("x")) for k in range(4)]  # refusal
        rows += [self.sample("n0", k, True, "no code block") for k in range(4)]                          # no fence
        rows += [self.sample("f0", k, False, code("wrong")) for k in range(4)]                           # never passes
        return rows

    def test_v1_shortest_one_per_problem(self) -> None:
        train, valid, summary = self.run_build(self.rows())
        replies = [m["messages"][2]["content"] for m in train + valid]
        self.assertEqual(len(replies), 11)                      # 10 mastered + u0; r0, n0, f0 excluded
        self.assertIn("```python\nshort\n```", replies)
        self.assertFalse(any("can't help" in r or "no code block" in r or "wrong" in r for r in replies))
        self.assertEqual(train[0]["messages"][0]["role"], "system")

    def test_v2_random_plus_all_uncertain(self) -> None:
        train, valid, summary = self.run_build(self.rows(), "--pick", "random", "--uncertain-all")
        replies = [m["messages"][2]["content"] for m in train + valid]
        self.assertEqual(len(replies), 12)                      # u0 contributes its 2 distinct passing answers
        self.assertIn("```python\nshort\n```", replies)
        self.assertIn("```python\na longer answer\n```", replies)
        self.assertEqual(summary["per_lang"]["python"]["uncertain"], 1)

    def test_valid_split_is_per_problem(self) -> None:
        train, valid, _ = self.run_build(self.rows(), "--pick", "random", "--uncertain-all", "--valid-frac", "0.5")
        prompts = lambda xs: {m["messages"][1]["content"] for m in xs}  # noqa: E731
        self.assertFalse(prompts(train) & prompts(valid))


if __name__ == "__main__":
    unittest.main()
