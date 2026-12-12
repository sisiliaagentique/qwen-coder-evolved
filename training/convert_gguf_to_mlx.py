"""Builds an MLX training base from the locked GGUF, which is only READ (fingerprint checked before and after).

A Q4 GGUF cannot be trained, and nyan-ame publishes no safetensors. Each tensor is dequantized with
llama.cpp's reference code (gguf-py) and re-quantized for MLX:
- Q4_K tensors → MLX affine 4-bit, groups of 32 (Q4_K stores blocks of 32 as d*q - m: nearly exact);
- Q5_K / Q6_K tensors → MLX 8-bit, groups of 32 (no loss of precision versus the served weights);
- F32 tensors (norms, biases) → bfloat16.
The result is a SEPARATE training base (gitignored, ~4.5 GB): the GGUF stays the served model, and the
LoRA adapter trained on this base is applied on top of it, switchable.

Usage: .venv/bin/python training/convert_gguf_to_mlx.py [--out data/training/base-mlx]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

import gguf
import mlx.core as mx
import numpy as np
from gguf import GGMLQuantizationType as Q

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT / "config/model.lock.json").read_text())
GGUF = Path(LOCK["gguf_path"]).expanduser()
GROUP = 32

LAYER_MAP = {"attn_q": "self_attn.q_proj", "attn_k": "self_attn.k_proj", "attn_v": "self_attn.v_proj",
             "attn_output": "self_attn.o_proj", "ffn_gate": "mlp.gate_proj", "ffn_up": "mlp.up_proj",
             "ffn_down": "mlp.down_proj", "attn_norm": "input_layernorm", "ffn_norm": "post_attention_layernorm"}
TOP_MAP = {"token_embd": "model.embed_tokens", "output_norm": "model.norm", "output": "lm_head"}


def hf_name(name: str) -> str:
    base, kind = name.rsplit(".", 1)                     # kind: weight | bias
    if base.startswith("blk."):
        _, n, part = base.split(".", 2)
        return f"model.layers.{n}.{LAYER_MAP[part]}.{kind}"
    return f"{TOP_MAP[base]}.{kind}"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 24):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "data/training/base-mlx")
    args = ap.parse_args()
    if sha256(GGUF) != LOCK["sha256"]:
        print("STOP: the GGUF does not match config/model.lock.json", file=sys.stderr)
        return 2
    src_dir = GGUF.parent
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    reader = gguf.GGUFReader(str(GGUF), "r")             # read-only memory map
    weights: dict[str, mx.array] = {}
    per_layer: dict[str, dict[str, int]] = {}
    shard, shard_bytes, shards = {}, 0, []
    t0 = time.time()

    def flush() -> None:
        nonlocal shard, shard_bytes
        if shard:
            name = f"model-{len(shards) + 1:05d}.safetensors"
            mx.save_safetensors(str(out / name), shard, metadata={"format": "mlx"})
            shards.append((name, list(shard)))
            shard, shard_bytes = {}, 0

    for t in reader.tensors:
        name = hf_name(t.name)
        arr = np.asarray(t.data) if t.tensor_type in (Q.F32, Q.F16) else gguf.quants.dequantize(t.data, t.tensor_type)
        arr = arr.reshape([int(x) for x in reversed(t.shape)])
        w = mx.array(arr.astype(np.float32))
        if t.tensor_type in (Q.F32, Q.F16) or w.ndim == 1:
            shard[name] = w.astype(mx.bfloat16)
        else:
            bits = 4 if t.tensor_type == Q.Q4_K else 8
            module = name.rsplit(".", 1)[0]
            wq, scales, biases = mx.quantize(w, group_size=GROUP, bits=bits)
            shard[name], shard[f"{module}.scales"], shard[f"{module}.biases"] = wq, scales, biases
            if bits != 4:
                per_layer[module] = {"group_size": GROUP, "bits": bits}
        mx.eval(list(shard.values()))
        shard_bytes += sum(v.nbytes for v in shard.values())
        if shard_bytes > 2_000_000_000:
            flush()
    flush()
    del reader

    index = {"metadata": {"total_size": sum((out / n).stat().st_size for n, _ in shards)},
             "weight_map": {k: n for n, keys in shards for k in keys}}
    (out / "model.safetensors.index.json").write_text(json.dumps(index, indent=1))
    config = json.loads((src_dir / "config.json").read_text())
    config["rope_theta"] = config.get("rope_parameters", {}).get("rope_theta", 1_000_000.0)
    config["quantization"] = {"group_size": GROUP, "bits": 4, **per_layer}
    config["qce_source"] = {"gguf": GGUF.name, "sha256": LOCK["sha256"],
                            "note": "dequantized from the locked GGUF for LoRA training; not a served model"}
    (out / "config.json").write_text(json.dumps(config, indent=2))
    # The tokenizer files are not in LM Studio's folder: taken from the same nyan-ame repository (see README).
    for extra in ("tokenizer.json", "tokenizer_config.json", "generation_config.json"):
        for d in (src_dir, ROOT / "data/training/tokenizer"):
            if (d / extra).exists():
                shutil.copy(d / extra, out / extra)
                break
        else:
            print(f"warning: {extra} missing (download it from the nyan-ame repository)", file=sys.stderr)
    if sha256(GGUF) != LOCK["sha256"]:
        print("ALERT: the GGUF fingerprint changed during conversion", file=sys.stderr)
        return 3
    print(f"OK: {len(index["weight_map"])} tensors, {index['metadata']['total_size'] / 1e9:.2f} GB "
          f"in {out} ({time.time() - t0:.0f} s); GGUF fingerprint unchanged; 8-bit layers: {len(per_layer)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
