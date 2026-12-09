#!/usr/bin/env python3
"""Évaluation de l'étape 8 : RAG sur 3 dépôts locaux volumineux (Python, C, JavaScript), avec/sans RAG.

- Recherche (sans modèle) : rappel@5 et MRR du fichier de référence, modes lexical / vectoriel / hybride /
  hybride + reclassement.
- Réponses : livre fermé (sans RAG) vs RAG ; exactitude (motifs attendus), citations valides, citation du bon fichier.
- Chaque question est validée AVANT l'évaluation : le fichier de référence existe et contient la preuve attendue.

Usage : python3 scripts/rag_eval.py [--retrieval-only]
Rapports : reports/rag/<date>-rag-eval.{json,md}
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
CORPORA = {
    "python-stdlib": (Path(sysconfig.get_paths()["stdlib"]), STDLIB_EXCLUDE),
    "c-headers": (Path(sysconfig.get_paths()["include"]), []),
    "npm-js": (Path("/opt/homebrew/lib/node_modules/npm/lib"), []),
}

# (corpus, id, question, fichier de référence, motifs attendus dans la réponse, preuve dans le fichier)
QUESTIONS: list[tuple[str, str, str, str, list[str], str]] = [
    ("python-stdlib", "py-http-maxline", "Dans le client HTTP de la bibliothèque standard Python (http.client), quelle est la "
     "longueur maximale d'une ligne (_MAXLINE) et le nombre maximal d'en-têtes (_MAXHEADERS) ?", "http/client.py",
     [r"65536", r"\b100\b"], r"_MAXLINE = 65536"),
    ("python-stdlib", "py-tar-record", "Dans le module tarfile, que valent BLOCKSIZE et RECORDSIZE ?", "tarfile.py",
     [r"\b512\b", r"10240|BLOCKSIZE\s*\*\s*20|\b20\b"], r"RECORDSIZE = BLOCKSIZE \* 20"),
    ("python-stdlib", "py-lru-maxsize", "Quelle est la taille maximale par défaut du cache de functools.lru_cache ?",
     "functools.py", [r"\b128\b"], r"def lru_cache\(maxsize=128"),
    ("python-stdlib", "py-shutil-bufsize", "Quelle taille de tampon (COPY_BUFSIZE) le module shutil utilise-t-il pour copier "
     "des fichiers, sous Windows et sur les autres systèmes ?", "shutil.py",
     [r"1024\s*\*\s*1024|1048576|1\s*(?:Mi|M)[oB]", r"256\s*\*\s*1024|262144|256\s*(?:Ki|K)[oB]"], r"COPY_BUFSIZE = 1024 \* 1024 if _WINDOWS else 256 \* 1024"),
    ("python-stdlib", "py-asyncio-run", "Quel message d'erreur exact asyncio.run() lève-t-il lorsqu'il est appelé depuis une "
     "boucle d'événements déjà en cours d'exécution ?", "asyncio/runners.py",
     [r"cannot be called from a running event loop"], r"asyncio.run\(\) cannot be called from a running event loop"),
    ("python-stdlib", "py-logging-basic", "Quelle est la valeur de la constante BASIC_FORMAT du module logging ?",
     "logging/__init__.py", [r"%\(levelname\)s:%\(name\)s:%\(message\)s"], r'BASIC_FORMAT = "%\(levelname\)s:%\(name\)s:%\(message\)s"'),
    ("python-stdlib", "py-asyncio-limit", "Quelle est la limite par défaut (_DEFAULT_LIMIT) de la taille de tampon des flux "
     "asyncio (StreamReader) ?", "asyncio/streams.py", [r"65536|2\s*\*\*\s*16|64\s*Ki"], r"_DEFAULT_LIMIT = 2 \*\* 16"),
    ("python-stdlib", "py-re-maxcache", "Combien d'expressions régulières compilées le module re garde-t-il au maximum dans son "
     "cache principal (_MAXCACHE) ?", "re/__init__.py", [r"\b512\b"], r"_MAXCACHE = 512"),
    ("python-stdlib", "py-pickle-default", "Quel est le numéro du protocole pickle par défaut (DEFAULT_PROTOCOL) dans cette "
     "version de Python ?", "pickle.py", [r"\b5\b"], r"DEFAULT_PROTOCOL = 5"),
    ("c-headers", "c-heaptype", "Dans les en-têtes C de CPython, quelle est la valeur du drapeau Py_TPFLAGS_HEAPTYPE ?",
     "object.h", [r"1UL\s*<<\s*9|\b512\b|bit 9"], r"define Py_TPFLAGS_HEAPTYPE \(1UL << 9\)"),
    ("c-headers", "c-basetype", "Dans les en-têtes C de CPython, quelle est la valeur du drapeau Py_TPFLAGS_BASETYPE ?",
     "object.h", [r"1UL\s*<<\s*10|\b1024\b|bit 10"], r"define Py_TPFLAGS_BASETYPE \(1UL << 10\)"),
    ("c-headers", "c-vectorcall", "Dans quel fichier d'en-tête de CPython la macro PY_VECTORCALL_ARGUMENTS_OFFSET est-elle "
     "définie ?", "abstract.h", [r"abstract\.h"], r"define PY_VECTORCALL_ARGUMENTS_OFFSET"),
    ("c-headers", "c-hashbits", "Combien de bits vaut PyHASH_BITS sur une plateforme 64 bits dans les en-têtes de CPython ?",
     "cpython/pyhash.h", [r"\b61\b"], r"define PyHASH_BITS 61"),
    ("c-headers", "c-tuple-freelist", "Quelle est la taille maximale des tuples conservés dans la liste libre de CPython "
     "(PyTuple_MAXSAVESIZE) ?", "internal/pycore_freelist_state.h", [r"\b20\b"], r"define PyTuple_MAXSAVESIZE 20"),
    ("c-headers", "c-ssize-max", "Comment la macro PY_SSIZE_T_MAX est-elle définie dans pyport.h ?", "pyport.h",
     [r"SSIZE_MAX|INTPTR_MAX"], r"define PY_SSIZE_T_MAX"),
    ("npm-js", "js-ping-desc", "Dans le code source de npm, quelle est la description (static description) de la commande "
     "npm ping ?", "commands/ping.js", [r"Ping npm registry"], r"static description = 'Ping npm registry'"),
    ("npm-js", "js-doctor-desc", "Dans le code source de npm, quelle est la description de la commande npm doctor ?",
     "commands/doctor.js", [r"Check the health of your npm environment"], r"Check the health of your npm environment"),
    ("npm-js", "js-format-bytes", "Dans npm, à partir de combien d'octets la fonction formatBytes affiche-t-elle des kB, et "
     "avec combien de décimales ?", "utils/format-bytes.js", [r"\b1000\b", r"toFixed\(1\)|une décimale|1 décimale|\b1\b"],
     r"\(bytes / 1000\)\.toFixed\(1\)"),
    ("npm-js", "js-did-you-mean", "Quel critère npm utilise-t-il pour suggérer une commande proche lorsqu'on se trompe "
     "(did-you-mean) ?", "utils/did-you-mean.js", [r"levenshtein|distance", r"0\.4|40\s*%"], r"distance\(scmd, cmd\) < scmd.length \* 0.4"),
    ("npm-js", "js-log-max", "Combien de messages de log npm écrit-il au maximum par fichier de log par défaut "
     "(maxLogsPerFile) ?", "utils/log-file.js", [r"50[_\s,.]?000"], r"maxLogsPerFile = 50_000"),
    ("npm-js", "js-doctor-params", "Quels paramètres (static params) accepte la commande npm doctor ?", "commands/doctor.js",
     [r"registry"], r"static params = \['registry'\]"),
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
    for name, (path, exclude) in CORPORA.items():
        idx = RagIndex(Workspace(path), embedder=client.embed, exclude=exclude)
        st = idx.stats()
        if st["chunks"] == 0 or st["vectors"] < st["chunks"]:
            print(f"Index {name} incomplet : construction…", flush=True)
            idx.update(progress=lambda m: print("  " + m, flush=True))
            st = idx.stats()
        lines = sum(len((path / r[0]).read_text(errors="replace").splitlines()) for r in idx.db.execute("SELECT path FROM files"))
        corpus_stats[name] = {"files": st["files"], "chunks": st["chunks"], "lines": lines, "languages": st["languages"]}
        indexes[name] = idx
        print(f"{name}: {st['files']} fichiers, {lines} lignes, {st['chunks']} morceaux", flush=True)

    rows: list[dict[str, Any]] = []
    for corpus, qid, q, gold, must, proof in QUESTIONS:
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
            print(f"{qid:<20} livre fermé={'✔' if row['closed']['correct'] else '✖'}  RAG={'✔' if row['rag']['correct'] else '✖'} "
                  f"cite_ref={'✔' if row['rag']['cites_gold'] else '✖'} cit_invalides={len(rag.invalid_citations)}", flush=True)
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
        for c in CORPORA:
            cr = [r for r in ans if r["corpus"] == c]
            summary["by_corpus"][c] = {"n": len(cr), "closed": sum(r["closed"]["correct"] for r in cr),
                                       "rag": sum(r["rag"]["correct"] for r in cr),
                                       "hybrid+rerank@5": sum(r["retrieval"]["hybrid+rerank"]["hit@5"] for r in cr)}
    out = ROOT / "reports" / "rag"
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"{started:%Y%m%d-%H%M%S}-rag-eval"
    meta = {"started_at": started.isoformat(), "model": info.key, "embedding_model": "text-embedding-nomic-embed-text-v1.5",
            "context": info.loaded_context_length, "k": 6, "temperature": 0, "seed": 1, "corpora": corpus_stats}
    stem.with_suffix(".json").write_text(json.dumps({"meta": meta, "summary": summary, "rows": rows}, indent=2, ensure_ascii=False) + "\n")
    md = [f"# Étape 8 — évaluation RAG — {started:%Y-%m-%d %H:%M}", "",
          f"Modèle `{info.key}` (contexte {info.loaded_context_length}), embeddings nomic-embed-text-v1.5, température 0.", "",
          "## Corpus (dépôts locaux réels)", "", "| Corpus | Fichiers | Lignes | Morceaux |", "|---|---|---|---|"]
    md += [f"| {c} | {v['files']} | {v['lines']} | {v['chunks']} |" for c, v in corpus_stats.items()]
    md += ["", f"## Recherche ({len(valid_rows)} questions valides) — le bon fichier est-il dans le top 5 ?", "",
           "| Mode | Rappel@5 | MRR | Temps moyen |", "|---|---|---|---|"]
    md += [f"| {m} | {v['recall@5']:.0%} | {v['mrr']:.2f} | {v['ms_mean']} ms |" for m, v in retrieval.items()]
    if not a.retrieval_only:
        md += ["", "## Réponses : sans RAG vs avec RAG", "",
               f"- **Exactitude sans RAG (livre fermé) : {summary['closed_book_accuracy']:.0%}**",
               f"- **Exactitude avec RAG : {summary['rag_accuracy']:.0%}**",
               f"- Réponses RAG citant le bon fichier : {summary['rag_cites_gold']:.0%} ; avec au moins une citation valide : "
               f"{summary['rag_answers_with_valid_citation']}/{len(ans)} ; avec citation invalide (signalée) : "
               f"{summary['rag_answers_with_invalid_citation']}", "",
               "| Corpus | Questions | Sans RAG | Avec RAG | Bon fichier dans le top 5 |", "|---|---|---|---|---|"]
        md += [f"| {c} | {v['n']} | {v['closed']} | {v['rag']} | {v['hybrid+rerank@5']} |" for c, v in summary["by_corpus"].items()]
        md += ["", "## Détail", "", "| Question | Sans RAG | RAG | Cite la réf. | Rang (hybride+rerank) |", "|---|---|---|---|---|"]
        for r in ans:
            md.append(f"| `{r['id']}` | {'✅' if r['closed']['correct'] else '❌'} | {'✅' if r['rag']['correct'] else '❌'} "
                      f"| {'✅' if r['rag']['cites_gold'] else '❌'} | {r['retrieval']['hybrid+rerank']['rank'] or '—'} |")
        md += ["", "## Réponses (extraits)", ""]
        for r in ans:
            md += [f"### `{r['id']}` — {r['question']}", "", f"Référence : `{r['gold']}`", "",
                   "- Sans RAG : " + r["closed"]["answer"].replace("\n", " ")[:400],
                   "- Avec RAG : " + r["rag"]["answer"].replace("\n", " ")[:500], ""]
    stem.with_suffix(".md").write_text("\n".join(md))
    print(f"\nRecherche : " + ", ".join(f"{m} {v['recall@5']:.0%}" for m, v in retrieval.items()))
    if not a.retrieval_only:
        print(f"Exactitude : sans RAG {summary['closed_book_accuracy']:.0%} → avec RAG {summary['rag_accuracy']:.0%} ; "
              f"cite la référence {summary['rag_cites_gold']:.0%}")
    print(f"Rapports : {stem}.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
