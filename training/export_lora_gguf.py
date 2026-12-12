"""Exports an MLX LoRA adapter to llama.cpp's GGUF LoRA format, to use ON TOP of the untouched locked GGUF.

    llama-server -m <locked GGUF> --lora adapter.gguf [--lora-init-without-apply]   (switchable at runtime)

Mathematics: MLX computes y = W x + s · B_mlx(A_mlx(x)) with A_mlx (in, r), B_mlx (r, out), scale s.
llama.cpp computes y = W x + (alpha / r) · B (A x) with A (r, in), B (out, r).
→ A = A_mlxᵀ, B = B_mlxᵀ, alpha = s · r. Nothing is merged into the base weights.

Usage: .venv/bin/python training/export_lora_gguf.py training/adapters/<name>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import gguf
import mlx.core as mx
import numpy as np

PART = {"self_attn.q_proj": "attn_q", "self_attn.k_proj": "attn_k", "self_attn.v_proj": "attn_v",
        "self_attn.o_proj": "attn_output", "mlp.gate_proj": "ffn_gate", "mlp.up_proj": "ffn_up",
        "mlp.down_proj": "ffn_down"}


def gguf_name(module: str) -> str:
    _, _, n, part = module.split(".", 3)                 # model.layers.N.<part>
    return f"blk.{n}.{PART[part]}.weight"


def export(adapter_dir: Path) -> Path:
    cfg = json.loads((adapter_dir / "adapter_config.json").read_text())
    lp = cfg["lora_parameters"]
    rank, scale = int(lp["rank"]), float(lp["scale"])
    weights = mx.load(str(adapter_dir / "adapters.safetensors"))
    out = adapter_dir / "adapter.gguf"
    w = gguf.GGUFWriter(str(out), arch="qwen2")
    w.add_type(gguf.GGUFType.ADAPTER)
    w.add_string(gguf.Keys.Adapter.TYPE, "lora")
    w.add_float32(gguf.Keys.Adapter.LORA_ALPHA, scale * rank)
    w.add_name(adapter_dir.name)
    modules = sorted({k.rsplit(".", 1)[0] for k in weights if k.endswith(".lora_a")})
    for m in modules:
        a = np.array(weights[f"{m}.lora_a"].astype(mx.float32))   # (in, r)
        b = np.array(weights[f"{m}.lora_b"].astype(mx.float32))   # (r, out)
        assert a.shape[1] == rank and b.shape[0] == rank, (m, a.shape, b.shape)
        name = gguf_name(m)
        w.add_tensor(f"{name}.lora_a", np.ascontiguousarray(a.T))  # (r, in)
        w.add_tensor(f"{name}.lora_b", np.ascontiguousarray(b.T))  # (out, r)
    w.write_header_to_file()
    w.write_kv_data_to_file()
    w.write_tensors_to_file()
    w.close()
    print(f"OK: {len(modules)} LoRA modules, rank {rank}, alpha {scale * rank:g} → {out}")
    return out


if __name__ == "__main__":
    export(Path(sys.argv[1]))
