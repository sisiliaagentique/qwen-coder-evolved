#!/usr/bin/env python3
"""Step 8 evaluation: RAG over 7 local repositories (Python, C, JavaScript, Rust, TypeScript, Luau, Bash), with/without RAG.

- Retrieval (no model): recall@5 and MRR of the reference file, lexical / vector / hybrid /
  hybrid + reranking modes.
- Answers: closed book (no RAG) vs RAG; accuracy (expected patterns), valid citations, citing the right file.
- Every question is validated BEFORE the evaluation: the reference file exists and contains the expected proof.

Usage: python3 scripts/rag_eval.py [--retrieval-only]
Reports: reports/rag/<date>-rag-eval.{json,md}
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import sysconfig
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from qce.config import ModelLock, Settings  # noqa: E402
from qce.lmstudio import LMStudioClient  # noqa: E402
from qce.logging_setup import setup_logging  # noqa: E402
from qce.permissions import Workspace  # noqa: E402
from qce.rag import RagIndex, ask  # noqa: E402

STDLIB_EXCLUDE = ["test/*", "idlelib/*", "site-packages/*", "tkinter/*", "turtledemo/*", "ensurepip/*", "lib2to3/*",
                  "__phello__/*", "pydoc_data/*", "config-*"]
CARGO_SRC = Path.home() / ".cargo/registry/src/index.crates.io-1949cf8c6b5b557f"
# The first 3 corpora and their 21 questions are kept unchanged for comparability (2026-11-10 → 2026-12-09).
# The next 4 (added at the close of step 8) diversify the languages: Rust, TypeScript, Luau + Rust, Bash.
# All are local, already on this Mac (nothing downloaded); a missing corpus is skipped and reported.
CORPORA = {
    "python-stdlib": (Path(sysconfig.get_paths()["stdlib"]), STDLIB_EXCLUDE),
    "c-headers": (Path(sysconfig.get_paths()["include"]), []),
    "npm-js": (Path("/opt/homebrew/lib/node_modules/npm/lib"), []),
    "rust-tokio": (CARGO_SRC / "tokio-1.54.1/src", ["tests"]),
    "ts-zod": (Path("/opt/homebrew/lib/node_modules/rea-agents/node_modules/zod/src"), ["tests", "locales", "v3"]),
    "luau-rust-roblox-mcp": (Path.home() / "studio-rust-mcp-server", ["target", "*.png"]),
    "bash-git": (Path("/opt/homebrew/opt/git/etc/bash_completion.d").resolve(), []),
}

# (corpus, id, question, reference file, patterns expected in the answer, proof in the file)
QUESTIONS: list[tuple[str, str, str, str, list[str], str]] = [
    ("python-stdlib", "py-http-maxline", "In the HTTP client of the Python standard library (http.client), what are the "
     "maximum line length (_MAXLINE) and the maximum number of headers (_MAXHEADERS)?", "http/client.py",
     [r"65536", r"\b100\b"], r"_MAXLINE = 65536"),
    ("python-stdlib", "py-tar-record", "In the tarfile module, what are the values of BLOCKSIZE and RECORDSIZE?", "tarfile.py",
     [r"\b512\b", r"10240|BLOCKSIZE\s*\*\s*20|\b20\b"], r"RECORDSIZE = BLOCKSIZE \* 20"),
    ("python-stdlib", "py-lru-maxsize", "What is the default maximum size of the functools.lru_cache cache?",
     "functools.py", [r"\b128\b"], r"def lru_cache\(maxsize=128"),
    ("python-stdlib", "py-shutil-bufsize", "What buffer size (COPY_BUFSIZE) does the shutil module use to copy "
     "files, on Windows and on other systems?", "shutil.py",
     [r"1024\s*\*\s*1024|1048576|1\s*(?:Mi|M)[oB]", r"256\s*\*\s*1024|262144|256\s*(?:Ki|K)[oB]"], r"COPY_BUFSIZE = 1024 \* 1024 if _WINDOWS else 256 \* 1024"),
    ("python-stdlib", "py-asyncio-run", "What exact error message does asyncio.run() raise when it is called from an "
     "event loop that is already running?", "asyncio/runners.py",
     [r"cannot be called from a running event loop"], r"asyncio.run\(\) cannot be called from a running event loop"),
    ("python-stdlib", "py-logging-basic", "What is the value of the BASIC_FORMAT constant of the logging module?",
     "logging/__init__.py", [r"%\(levelname\)s:%\(name\)s:%\(message\)s"], r'BASIC_FORMAT = "%\(levelname\)s:%\(name\)s:%\(message\)s"'),
    ("python-stdlib", "py-asyncio-limit", "What is the default limit (_DEFAULT_LIMIT) of the buffer size of "
     "asyncio streams (StreamReader)?", "asyncio/streams.py", [r"65536|2\s*\*\*\s*16|64\s*Ki"], r"_DEFAULT_LIMIT = 2 \*\* 16"),
    ("python-stdlib", "py-re-maxcache", "How many compiled regular expressions does the re module keep at most in its "
     "main cache (_MAXCACHE)?", "re/__init__.py", [r"\b512\b"], r"_MAXCACHE = 512"),
    ("python-stdlib", "py-pickle-default", "What is the default pickle protocol number (DEFAULT_PROTOCOL) in this "
     "Python version?", "pickle.py", [r"\b5\b"], r"DEFAULT_PROTOCOL = 5"),
    ("c-headers", "c-heaptype", "In the CPython C headers, what is the value of the Py_TPFLAGS_HEAPTYPE flag?",
     "object.h", [r"1UL\s*<<\s*9|\b512\b|bit 9"], r"define Py_TPFLAGS_HEAPTYPE \(1UL << 9\)"),
    ("c-headers", "c-basetype", "In the CPython C headers, what is the value of the Py_TPFLAGS_BASETYPE flag?",
     "object.h", [r"1UL\s*<<\s*10|\b1024\b|bit 10"], r"define Py_TPFLAGS_BASETYPE \(1UL << 10\)"),
    ("c-headers", "c-vectorcall", "In which CPython header file is the PY_VECTORCALL_ARGUMENTS_OFFSET macro "
     "defined?", "abstract.h", [r"abstract\.h"], r"define PY_VECTORCALL_ARGUMENTS_OFFSET"),
    ("c-headers", "c-hashbits", "How many bits is PyHASH_BITS on a 64-bit platform in the CPython headers?",
     "cpython/pyhash.h", [r"\b61\b"], r"define PyHASH_BITS 61"),
    ("c-headers", "c-tuple-freelist", "What is the maximum size of the tuples kept in the CPython free list "
     "(PyTuple_MAXSAVESIZE)?", "internal/pycore_freelist_state.h", [r"\b20\b"], r"define PyTuple_MAXSAVESIZE 20"),
    ("c-headers", "c-ssize-max", "How is the PY_SSIZE_T_MAX macro defined in pyport.h?", "pyport.h",
     [r"SSIZE_MAX|INTPTR_MAX"], r"define PY_SSIZE_T_MAX"),
    ("npm-js", "js-ping-desc", "In the npm source code, what is the description (static description) of the "
     "npm ping command?", "commands/ping.js", [r"Ping npm registry"], r"static description = 'Ping npm registry'"),
    ("npm-js", "js-doctor-desc", "In the npm source code, what is the description of the npm doctor command?",
     "commands/doctor.js", [r"Check the health of your npm environment"], r"Check the health of your npm environment"),
    ("npm-js", "js-format-bytes", "In npm, from how many bytes does the formatBytes function display kB, and "
     "with how many decimals?", "utils/format-bytes.js", [r"\b1000\b", r"toFixed\(1\)|one decimal|1 decimal|\b1\b"],
     r"\(bytes / 1000\)\.toFixed\(1\)"),
    ("npm-js", "js-did-you-mean", "What criterion does npm use to suggest a similar command after a typo "
     "(did-you-mean)?", "utils/did-you-mean.js", [r"levenshtein|distance", r"0\.4|40\s*%"], r"distance\(scmd, cmd\) < scmd.length \* 0.4"),
    ("npm-js", "js-log-max", "How many log messages does npm write at most per log file by default "
     "(maxLogsPerFile)?", "utils/log-file.js", [r"50[_\s,.]?000"], r"maxLogsPerFile = 50_000"),
    ("npm-js", "js-doctor-params", "Which parameters (static params) does the npm doctor command accept?", "commands/doctor.js",
     [r"registry"], r"static params = \['registry'\]"),
    # --- added at the close of step 8: Rust, TypeScript, Luau, Bash
    ("rust-tokio", "rs-blocking-threads", "In tokio's runtime Builder, what is the default maximum number of threads of "
     "the blocking pool (max_blocking_threads)?", "runtime/builder.rs", [r"\b512\b"], r"max_blocking_threads: 512"),
    ("rust-tokio", "rs-keep-alive", "In tokio, how long is an idle thread of the blocking pool kept alive by default "
     "(KEEP_ALIVE)?", "runtime/blocking/pool.rs", [r"\b10\b"], r"const KEEP_ALIVE: Duration = Duration::from_secs\(10\)"),
    ("rust-tokio", "rs-local-queue", "What is the capacity of the local run queue of a worker in tokio's multi-thread "
     "scheduler (LOCAL_QUEUE_CAPACITY, outside loom tests)?", "runtime/scheduler/multi_thread/queue.rs",
     [r"\b256\b"], r"const LOCAL_QUEUE_CAPACITY: usize = 256"),
    ("rust-tokio", "rs-io-bufsize", "What is the maximum buffer size (DEFAULT_MAX_BUF_SIZE) tokio uses for blocking I/O "
     "operations such as file reads?", "io/blocking.rs", [r"2\s*\*\s*1024\s*\*\s*1024|2097152|2\s*(?:Mi|M)[oB]"],
     r"DEFAULT_MAX_BUF_SIZE: usize = 2 \* 1024 \* 1024"),
    ("ts-zod", "ts-version", "In the zod v4 core sources, what version (major, minor, patch) is declared?",
     "v4/core/versions.ts", [r"4\.4\.3|major\W+4\W+minor\W+4\W+patch\W+3"], r"major: 4,\s*minor: 4,\s*patch: 3"),
    ("ts-zod", "ts-async-error", "What exact error message does zod v4 raise when a Promise is encountered during a "
     "synchronous parse?", "v4/core/core.ts", [r"Encountered Promise during synchronous parse"],
     r"Encountered Promise during synchronous parse"),
    ("ts-zod", "ts-e164", "In zod v4, how many digits after the country code's first digit does the E.164 phone number "
     "regex accept?", "v4/core/regexes.ts", [r"\{6,14\}|6\s*(?:to|and|-)\s*14"], r"e164: RegExp = /\^\\\+\[1-9\]\\d\{6,14\}\$/"),
    ("ts-zod", "ts-cycles", "In zod v4's toJSONSchema, what is the default value of the `cycles` option?",
     "v4/core/to-json-schema.ts", [r"(?<![A-Za-z])ref(?![A-Za-z])"], r'cycles: params\?\.cycles \?\? "ref"'),
    ("luau-rust-roblox-mcp", "lu-endpoints", "In the Roblox Studio MCP plugin (Luau), which endpoints does the plugin "
     "use to receive requests and send responses?", "plugin/src/Main.server.luau", [r"(?<![\w/])/request\b", r"(?<![\w/])/response\b"],
     r'local RECEIVE_ENDPOINT = "/request"'),
    ("luau-rust-roblox-mcp", "lu-insert-limits", "In the plugin's InsertModel tool, what are INSERT_MAX_SEARCH_DEPTH and "
     "INSERT_MAX_DISTANCE_AWAY?", "plugin/src/Tools/InsertModel.luau", [r"\b2048\b", r"\b20\b"],
     r"local INSERT_MAX_SEARCH_DEPTH = 2048"),
    ("luau-rust-roblox-mcp", "lu-console-max", "At most how many characters of console output does the plugin's "
     "console output tool return (DEBUG_TOOL_MAX_OUTPUT)?", "plugin/src/Utils/ConsoleOutput.luau",
     [r"10[_\s,.]?000"], r"local DEBUG_TOOL_MAX_OUTPUT = 10000"),
    ("luau-rust-roblox-mcp", "lu-test-script", "What name does the RunScriptInPlayMode tool give to the test script it "
     "creates?", "plugin/src/Tools/RunScriptInPlayMode.luau", [r"AssistantTestScript"],
     r'local TEST_SCRIPT_NAME = "AssistantTestScript"'),
    ("luau-rust-roblox-mcp", "rs-long-poll", "In the Rust MCP server, how long does a long poll from the Studio plugin "
     "last (LONG_POLL_DURATION)?", "src/rbx_studio_server.rs", [r"\b15\b"],
     r"const LONG_POLL_DURATION: Duration = Duration::from_secs\(15\)"),
    ("bash-git", "sh-date-formats", "Which values does git's Bash completion offer for --date (__git_log_date_formats)? "
     "Give the list.", "git-completion.bash", [r"iso8601-strict", r"rfc2822", r"\bhuman\b"],
     r'__git_log_date_formats="relative iso8601 iso8601-strict rfc2822'),
    ("bash-git", "sh-show-all", "Which environment variable makes git's Bash completion suggest all options, including "
     "the ones typically hidden (such as --allow-empty for git commit)?", "git-completion.bash",
     [r"GIT_COMPLETION_SHOW_ALL(?!_)"], r"#   GIT_COMPLETION_SHOW_ALL\n"),
    ("bash-git", "sh-ps1-format", "In git-prompt.sh, what is the default printf format __git_ps1 uses to show the "
     "branch?", "git-prompt.sh", [r"\(%s\)"], r"local printf_format=' \(%s\)'"),
]


def normalize(ans: str) -> str:
    return re.sub(r"(?<=\d)[\s  ](?=\d{3}\b)", "", ans)


def correct(ans: str, must: list[str]) -> bool:
    a = normalize(ans)
    return all(re.search(m, a, re.IGNORECASE) for m in must)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--retrieval-only", action="store_true")
    a = ap.parse_args()
    s = Settings.load()
    setup_logging(s.log_dir, s.log_level)
    client = LMStudioClient(s, lock=ModelLock.load())
    info = client.verify_model()
    started = dt.datetime.now().astimezone()
    indexes: dict[str, RagIndex] = {}
    corpus_stats: dict[str, Any] = {}
    missing = [name for name, (path, _) in CORPORA.items() if not path.is_dir()]
    for name in missing:
        print(f"Corpus {name} missing on this machine ({CORPORA[name][0]}): skipped", flush=True)
    for name, (path, exclude) in CORPORA.items():
        if name in missing:
            continue
        idx = RagIndex(Workspace(path), embedder=client.embed, exclude=exclude)
        st = idx.stats()
        if st["chunks"] == 0 or st["vectors"] < st["chunks"]:
            print(f"Index {name} incomplete: building…", flush=True)
            idx.update(progress=lambda m: print("  " + m, flush=True))
            st = idx.stats()
        lines = sum(len((path / r[0]).read_text(errors="replace").splitlines()) for r in idx.db.execute("SELECT path FROM files"))
        corpus_stats[name] = {"files": st["files"], "chunks": st["chunks"], "lines": lines, "languages": st["languages"]}
        indexes[name] = idx
        print(f"{name}: {st['files']} files, {lines} lines, {st['chunks']} chunks", flush=True)

    rows: list[dict[str, Any]] = []
    for corpus, qid, q, gold, must, proof in QUESTIONS:
        if corpus in missing:
            continue
        root, _ = CORPORA[corpus]
        valid = (root / gold).is_file() and bool(re.search(proof, (root / gold).read_text(errors="replace")))
        row: dict[str, Any] = {"corpus": corpus, "id": qid, "question": q, "gold": gold, "valid": valid, "retrieval": {}}
        idx = indexes[corpus]
        for mode, rerank in (("lexical", False), ("vector", False), ("hybrid", False), ("hybrid", True)):
            key = f"{mode}{'+rerank' if rerank else ''}"
            t = time.perf_counter()
            hits = idx.search(q, k=5, mode=mode, rerank=rerank)
            paths = [h.path for h in hits]
            rank = next((i for i, p in enumerate(paths, 1) if p == gold), None)
            row["retrieval"][key] = {"hit@5": rank is not None, "rank": rank, "top": [h.cite for h in hits],
                                     "ms": round(1000 * (time.perf_counter() - t))}
        if not a.retrieval_only and valid:
            closed = ask(client, None, q)
            rag = ask(client, idx, q, k=6)
            row["closed"] = {"answer": closed.answer, "correct": correct(closed.answer, must), "s": round(closed.generation_s, 1)}
            row["rag"] = {"answer": rag.answer, "correct": correct(rag.answer.split("\n\n⚠")[0], must),
                          "citations": [f"{p}:{n}" for p, n in rag.citations], "invalid_citations": rag.invalid_citations,
                          "cites_gold": gold in rag.cited_paths, "sources": [h.cite for h in rag.sources],
                          "s": round(rag.retrieval_s + rag.generation_s, 1), "prompt_tokens": rag.prompt_tokens}
            print(f"{qid:<20} closed_book={'✔' if row['closed']['correct'] else '✖'}  RAG={'✔' if row['rag']['correct'] else '✖'} "
                  f"cite_ref={'✔' if row['rag']['cites_gold'] else '✖'} invalid_cit={len(rag.invalid_citations)}", flush=True)
        rows.append(row)

    valid_rows = [r for r in rows if r["valid"]]
    modes = ["lexical", "vector", "hybrid", "hybrid+rerank"]
    retrieval = {m: {"recall@5": round(sum(r["retrieval"][m]["hit@5"] for r in valid_rows) / len(valid_rows), 3),
                     "mrr": round(sum(1 / r["retrieval"][m]["rank"] for r in valid_rows if r["retrieval"][m]["rank"]) / len(valid_rows), 3),
                     "ms_mean": round(sum(r["retrieval"][m]["ms"] for r in valid_rows) / len(valid_rows))} for m in modes}
    summary: dict[str, Any] = {"questions": len(rows), "valid": len(valid_rows), "retrieval": retrieval, "by_corpus": {}}
    if not a.retrieval_only:
        ans = [r for r in valid_rows if "rag" in r]
        summary["closed_book_accuracy"] = round(sum(r["closed"]["correct"] for r in ans) / len(ans), 3)
        summary["rag_accuracy"] = round(sum(r["rag"]["correct"] for r in ans) / len(ans), 3)
        summary["rag_cites_gold"] = round(sum(r["rag"]["cites_gold"] for r in ans) / len(ans), 3)
        summary["rag_answers_with_invalid_citation"] = sum(bool(r["rag"]["invalid_citations"]) for r in ans)
        summary["rag_answers_with_valid_citation"] = sum(bool(r["rag"]["citations"]) for r in ans)
        for c in indexes:
            cr = [r for r in ans if r["corpus"] == c]
            summary["by_corpus"][c] = {"n": len(cr), "closed": sum(r["closed"]["correct"] for r in cr),
                                       "rag": sum(r["rag"]["correct"] for r in cr),
                                       "hybrid+rerank@5": sum(r["retrieval"]["hybrid+rerank"]["hit@5"] for r in cr)}
    out = ROOT / "reports" / "rag"
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"{started:%Y%m%d-%H%M%S}-rag-eval"
    meta = {"started_at": started.isoformat(), "model": info.label, "embedding_model": "text-embedding-nomic-embed-text-v1.5",
            "context": info.loaded_context_length, "k": 6, "temperature": 0, "seed": 1, "corpora": corpus_stats}
    stem.with_suffix(".json").write_text(json.dumps({"meta": meta, "summary": summary, "rows": rows}, indent=2, ensure_ascii=False) + "\n")
    md = [f"# Step 8 — RAG evaluation — {started:%Y-%m-%d %H:%M}", "",
          f"Model `{info.label}` (context {info.loaded_context_length}), embeddings nomic-embed-text-v1.5, temperature 0.", "",
          "## Corpora (real local repositories)", "", "| Corpus | Files | Lines | Chunks |", "|---|---|---|---|"]
    md += [f"| {c} | {v['files']} | {v['lines']} | {v['chunks']} |" for c, v in corpus_stats.items()]
    md += ["", f"## Retrieval ({len(valid_rows)} valid questions) — is the right file in the top 5?", "",
           "| Mode | Recall@5 | MRR | Mean time |", "|---|---|---|---|"]
    md += [f"| {m} | {v['recall@5']:.0%} | {v['mrr']:.2f} | {v['ms_mean']} ms |" for m, v in retrieval.items()]
    if not a.retrieval_only:
        md += ["", "## Answers: without RAG vs with RAG", "",
               f"- **Accuracy without RAG (closed book): {summary['closed_book_accuracy']:.0%}**",
               f"- **Accuracy with RAG: {summary['rag_accuracy']:.0%}**",
               f"- RAG answers citing the right file: {summary['rag_cites_gold']:.0%}; with at least one valid citation: "
               f"{summary['rag_answers_with_valid_citation']}/{len(ans)}; with an invalid citation (reported): "
               f"{summary['rag_answers_with_invalid_citation']}", "",
               "| Corpus | Questions | Without RAG | With RAG | Right file in the top 5 |", "|---|---|---|---|---|"]
        md += [f"| {c} | {v['n']} | {v['closed']} | {v['rag']} | {v['hybrid+rerank@5']} |" for c, v in summary["by_corpus"].items()]
        md += ["", "## Details", "", "| Question | Without RAG | RAG | Cites the ref. | Rank (hybrid+rerank) |", "|---|---|---|---|---|"]
        for r in ans:
            md.append(f"| `{r['id']}` | {'✅' if r['closed']['correct'] else '❌'} | {'✅' if r['rag']['correct'] else '❌'} "
                      f"| {'✅' if r['rag']['cites_gold'] else '❌'} | {r['retrieval']['hybrid+rerank']['rank'] or '—'} |")
        md += ["", "## Answers (excerpts)", ""]
        for r in ans:
            md += [f"### `{r['id']}` — {r['question']}", "", f"Reference: `{r['gold']}`", "",
                   "- Without RAG: " + r["closed"]["answer"].replace("\n", " ")[:400],
                   "- With RAG: " + r["rag"]["answer"].replace("\n", " ")[:500], ""]
    stem.with_suffix(".md").write_text("\n".join(md))
    print(f"\nRetrieval: " + ", ".join(f"{m} {v['recall@5']:.0%}" for m, v in retrieval.items()))
    if not a.retrieval_only:
        print(f"Accuracy: without RAG {summary['closed_book_accuracy']:.0%} → with RAG {summary['rag_accuracy']:.0%}; "
              f"cites the reference {summary['rag_cites_gold']:.0%}")
    print(f"Reports: {stem}.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
