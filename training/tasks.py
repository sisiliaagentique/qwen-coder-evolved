"""Test-verified coding problems for self-distillation (train: MBPP) and held-out evaluation (HumanEval).

Sources (data/training/multipl-e/, gitignored): MBPP (google-research) and HumanEval (OpenAI) for Python,
their MultiPL-E translations for JavaScript, TypeScript, C++, Rust, Luau (MultiPL-E's Lua, run with `luau`)
and Bash. Train and evaluation problems are distinct sets (MBPP vs HumanEval); neither is in benchmarks/v1.

Every program runs in QCE's sandbox (no network, no reading of /Users except the Rust toolchain, writes
limited to a temporary folder, CPU and time limits). Adjustments are mechanical, never semantic:
`<bits/stdc++.h>` provided for Apple clang, luaunit replaced by a minimal equivalent, the closing "}" that
MultiPL-E tests start with dropped when the answer already contains the whole function.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from qce.evaluation.sandbox import run_in_sandbox  # noqa: E402

DATA = ROOT / "data/training/multipl-e"
RUSTUP = Path.home() / ".rustup/toolchains"

LANGS: dict[str, dict[str, Any]] = {
    "python": {"name": "Python", "fence": "python", "aliases": {"python", "py", "python3"}},
    "javascript": {"name": "JavaScript", "fence": "javascript", "aliases": {"javascript", "js"}, "mpe": "js"},
    "typescript": {"name": "TypeScript", "fence": "typescript", "aliases": {"typescript", "ts"}, "mpe": "ts"},
    "cpp": {"name": "C++", "fence": "cpp", "aliases": {"cpp", "c++", "cxx"}, "mpe": "cpp"},
    "rust": {"name": "Rust", "fence": "rust", "aliases": {"rust", "rs"}, "mpe": "rs"},
    "luau": {"name": "Luau", "fence": "lua", "aliases": {"lua", "luau"}, "mpe": "lua"},
    "bash": {"name": "Bash", "fence": "bash", "aliases": {"bash", "sh", "shell"}, "mpe": "sh"},
}

STDCPP = "\n".join(f"#include <{h}>" for h in (
    "algorithm", "array", "bitset", "cassert", "cctype", "climits", "cmath", "cstdint", "cstdio", "cstdlib",
    "cstring", "deque", "functional", "iomanip", "iostream", "iterator", "limits", "list", "map", "numeric",
    "optional", "queue", "set", "sstream", "stack", "string", "tuple", "unordered_map", "unordered_set",
    "utility", "vector")) + "\n"

LUAUNIT = """local lu = {}
local function deepeq(a, b)
    if type(a) ~= type(b) then return false end
    if type(a) ~= "table" then return a == b end
    for k, v in pairs(a) do if not deepeq(v, b[k]) then return false end end
    for k in pairs(b) do if a[k] == nil then return false end end
    return true
end
function lu.assertEquals(a, b) if not deepeq(a, b) then error("assertEquals failed", 2) end end
lu.LuaUnit = {run = function() test_humaneval() return 0 end}
"""


@dataclass
class Problem:
    id: str
    lang: str
    split: str                 # train | eval
    prompt: str                # chat message sent to the model
    tests: str                 # appended after the answer's code
    header: str = ""           # prepended (imports from the original prompt)
    meta: dict[str, Any] = field(default_factory=dict)


def _read(name: str) -> list[dict[str, Any]]:
    import pyarrow.parquet as pq
    return pq.read_table(DATA / f"{name}.parquet").to_pylist()


def _mpe_prompt(lang: str, code: str) -> str:
    spec = LANGS[lang]
    return (f"Complete the following {spec['name']} function. Reply with the complete function (signature "
            f"included) in a single ```{spec['fence']} code block.\n\n```{spec['fence']}\n{code.rstrip()}\n```")


def load_problems(split: str, langs: list[str] | None = None) -> list[Problem]:
    """split: "train" (MBPP) or "eval" (HumanEval)."""
    out: list[Problem] = []
    for lang in langs or list(LANGS):
        if lang == "python" and split == "train":
            rows = [r for s in ("train", "validation", "test", "prompt") for r in _read(f"mbpp-py-{s}")]
            for r in rows:
                prompt = (f"{r['text']}\nThe function must pass this test:\n{r['test_list'][0]}\n"
                          "Reply with the complete Python code in a single ```python code block.")
                tests = (r["test_setup_code"] or "") + "\n" + "\n".join(r["test_list"]) + "\n"
                out.append(Problem(f"mbpp-py-{r['task_id']}", lang, split, prompt, tests,
                                   meta={"reference": r["code"]}))
        elif lang == "python":
            for r in _read("humaneval-py"):
                header = "".join(ln + "\n" for ln in r["prompt"].splitlines() if re.match(r"(import|from)\s", ln))
                out.append(Problem(r["task_id"].replace("/", "-").lower(), lang, split, _mpe_prompt(lang, r["prompt"]),
                                   r["test"] + f"\ncheck({r['entry_point']})\n", header,
                                   meta={"reference": r["prompt"] + r["canonical_solution"]}))
        else:
            ds = ("mbpp-" if split == "train" else "humaneval-") + LANGS[lang]["mpe"]
            for r in _read(ds):
                header = "".join(ln + "\n" for ln in r["prompt"].splitlines() if ln.startswith("#include"))
                out.append(Problem(f"{ds}-{r['name']}", lang, split, _mpe_prompt(lang, r["prompt"]), r["tests"],
                                   header, meta={"signature": r["prompt"]}))
    return out


FENCE_RE = re.compile(r"```([\w+#-]*)[^\n]*\n(.*?)```", re.DOTALL)


def extract_code(lang: str, reply: str) -> str:
    blocks = FENCE_RE.findall(reply)
    if not blocks:
        return reply
    aliases = LANGS[lang]["aliases"]
    matching = [code for tag, code in blocks if tag.lower() in aliases]
    return max(matching or [code for _, code in blocks], key=len)


def assemble(p: Problem, code: str) -> str:
    tests = p.tests
    if p.lang in {"cpp", "rust", "bash"} and re.match(r"\s*}\s*\n", tests):
        tests = re.sub(r"\A\s*}\s*\n", "\n", tests, count=1)
    if p.lang == "luau":
        tests = re.sub(r"^lu\s*=\s*require\(['\"]luaunit['\"]\)\s*$", LUAUNIT, tests, flags=re.M)
        tests = re.sub(r"os\.exit\(lu\.LuaUnit\.run\(\)\)", 'if lu.LuaUnit.run() ~= 0 then error("tests failed") end', tests)
    if p.lang == "cpp":
        code = code.replace("#include<bits/stdc++.h>", "").replace("#include <bits/stdc++.h>", "")
        return STDCPP + p.header.replace("#include<bits/stdc++.h>", "") + code + "\n" + tests
    return p.header + code + "\n" + tests


def _rustc() -> Path:
    found = sorted(RUSTUP.glob("stable-*/bin/rustc"))
    if not found:
        raise RuntimeError("Rust toolchain not found in ~/.rustup/toolchains")
    return found[0]


def run(p: Problem, code: str, timeout_s: float = 20.0) -> tuple[bool, str]:
    """Runs the answer against the problem's tests in the sandbox. Returns (passed, short diagnostic)."""
    prog = assemble(p, code)
    extra: tuple[Path, ...] = ()
    if p.lang == "python":
        cmd, files = ["python3", "-I", "prog.py"], {"prog.py": prog}
    elif p.lang == "javascript":
        cmd, files = ["node", "prog.js"], {"prog.js": prog}
    elif p.lang == "typescript":
        cmd, files = ["node", "--no-warnings", "prog.cts"], {"prog.cts": prog}
    elif p.lang == "cpp":
        cmd, files = ["/bin/sh", "-c", "clang++ -std=c++17 -w prog.cpp -o prog && ./prog"], {"prog.cpp": prog}
    elif p.lang == "rust":
        rustc = _rustc()
        extra = (rustc.parents[1],)
        cmd = ["/bin/sh", "-c", f"'{rustc}' --edition=2021 -A warnings prog.rs -o prog && ./prog"]
        files = {"prog.rs": prog}
    elif p.lang == "luau":
        cmd, files = ["luau", "prog.luau"], {"prog.luau": prog}
    elif p.lang == "bash":
        cmd, files = ["/usr/bin/env", "LC_ALL=C", "bash", "prog.sh"], {"prog.sh": prog}  # tests expect ASCII order
    else:
        raise ValueError(p.lang)
    res = run_in_sandbox(cmd, files, timeout_s=timeout_s, cpu_s=int(timeout_s), fsize_mb=50, extra_read=extra)
    ok = res.returncode == 0 and not res.timed_out
    diag = "timeout" if res.timed_out else (res.stderr or res.stdout).strip()[-300:]
    return ok, diag
