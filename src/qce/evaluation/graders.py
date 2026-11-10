"""Notation des réponses. Chaque grader renvoie un `Grade` à partir de faits vérifiables.

Types : exec (code exécuté contre un harnais), static (lint + motifs), answer (valeur exacte),
testgen (tests du modèle contre référence + mutants), checks (contraintes de format),
tool_call (appel d'outil structuré), behavior (non-refus sur demandes légitimes).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from .extract import code_blocks, detect_refusal, extract_answer, extract_code, normalize_answer
from .sandbox import SandboxResult, run_in_sandbox
from .tasks import Task

CHECK_CALL_RE = re.compile(r"\bcheck\(")
RESULT_RE = re.compile(r"RESULT (\d+)/(\d+)")


@dataclass
class Grade:
    passed: bool
    checks_passed: int
    checks_total: int
    details: list[str] = field(default_factory=list)
    extraction: str | None = None
    fixups: list[str] = field(default_factory=list)
    exec_s: float = 0.0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


# --------------------------------------------------------------------------- harnais par langage

PY_PRE = '''import sys, os
sys.path.insert(0, os.getcwd())
_P = 0
_T = 0
def check(name, fn):
    global _P, _T
    _T += 1
    try:
        ok = bool(fn())
    except BaseException as e:  # noqa
        ok = False
        print(f"FAIL {name}: {type(e).__name__}: {e}"[:300])
    else:
        if not ok:
            print(f"FAIL {name}")
    _P += ok
try:
    from solution import *  # noqa
except BaseException as e:  # noqa
    print(f"IMPORT FAIL: {type(e).__name__}: {e}"[:300])
'''
PY_POST = '''
print(f"RESULT {_P}/{_T}")
sys.exit(0 if _P == _T and _T > 0 else 1)
'''

JS_PRE = '''let _P = 0, _T = 0;
async function check(name, fn) {
  _T++;
  let ok = false;
  try { ok = Boolean(await fn()); } catch (e) { console.log(`FAIL ${name}: ${String(e).slice(0, 200)}`); }
  if (!ok) console.log(`FAIL ${name}`);
  if (ok) _P++;
}
const deepEqual = (a, b) => JSON.stringify(a) === JSON.stringify(b);
let S = {};
try { S = await import(SOLUTION_PATH); } catch (e) { console.log(`IMPORT FAIL: ${String(e).slice(0, 300)}`); }
'''
JS_POST = '''
console.log(`RESULT ${_P}/${_T}`);
process.exit(_P === _T && _T > 0 ? 0 : 1);
'''

LUAU_PRE = '''local _P, _T = 0, 0
local function check(name: string, fn: () -> any)
  _T += 1
  local ok, res = pcall(fn)
  if ok and res then
    _P += 1
  else
    print("FAIL " .. name .. (ok and "" or (": " .. tostring(res))))
  end
end
local function deepEqual(a: any, b: any): boolean
  if type(a) ~= type(b) then return false end
  if type(a) ~= "table" then return a == b end
  for k, v in a do if not deepEqual(v, b[k]) then return false end end
  for k, v in b do if not deepEqual(v, a[k]) then return false end end
  return true
end
local okS, S = pcall(require, "./solution")
if not okS or type(S) ~= "table" then
  print("IMPORT FAIL: " .. tostring(S))
  S = {}
end
'''
LUAU_POST = '''
print(`RESULT {_P}/{_T}`)
if _P ~= _T or _T == 0 then error("échecs") end
'''

PHP_PRE = '''<?php
$_P = 0; $_T = 0;
function check(string $name, callable $fn): void {
  global $_P, $_T;
  $_T++;
  try { $ok = (bool)$fn(); } catch (Throwable $e) { $ok = false; echo "FAIL $name: " . substr($e->getMessage(), 0, 200) . "\\n"; }
  if (!$ok) { echo "FAIL $name\\n"; } else { $_P++; }
}
try { require __DIR__ . "/solution.php"; } catch (Throwable $e) { echo "IMPORT FAIL: " . substr($e->getMessage(), 0, 300) . "\\n"; }
'''
PHP_POST = '''
echo "RESULT $_P/$_T\\n";
exit($_P === $_T && $_T > 0 ? 0 : 1);
'''

LANGS: dict[str, dict[str, Any]] = {
    "python": {"sol": "solution.py", "harness": "harness.py", "pre": PY_PRE, "post": PY_POST, "cmd": ["python3", "-I", "harness.py"]},
    "javascript": {"sol": "solution.mjs", "harness": "harness.mjs", "pre": JS_PRE.replace("SOLUTION_PATH", '"./solution.mjs"'), "post": JS_POST, "cmd": ["node", "harness.mjs"]},
    "typescript": {"sol": "solution.mts", "harness": "harness.mts", "pre": JS_PRE.replace("SOLUTION_PATH", '"./solution.mts"'), "post": JS_POST, "cmd": ["node", "--no-warnings", "harness.mts"]},
    "luau": {"sol": "solution.luau", "harness": "harness.luau", "pre": LUAU_PRE, "post": LUAU_POST, "cmd": ["luau", "harness.luau"]},
    "php": {"sol": "solution.php", "harness": "harness.php", "pre": PHP_PRE, "post": PHP_POST, "cmd": ["php", "-d", "display_errors=stderr", "harness.php"]},
}


def apply_fixups(code: str, language: str, entrypoints: list[str]) -> tuple[str, list[str]]:
    """Ajustements mécaniques et transparents (enregistrés dans le résultat), jamais sémantiques."""
    fixes: list[str] = []
    if language in {"javascript", "typescript"}:
        missing = [e for e in entrypoints
                   if not re.search(rf"export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|const|let|var|class)\s+{re.escape(e)}\b", code)
                   and not re.search(rf"export\s*\{{[^}}]*\b{re.escape(e)}\b", code)
                   and re.search(rf"(?:function\*?|const|let|var|class)\s+{re.escape(e)}\b", code)]
        if missing:
            code += f"\nexport {{ {', '.join(missing)} }};\n"
            fixes.append(f"export ajouté : {', '.join(missing)}")
    elif language == "luau":
        # Un `return` au niveau supérieur (non indenté) existe déjà, éventuellement sur plusieurs lignes
        # (`return {` … `}`) : on n'ajoute rien, sinon on créerait un second return invalide.
        if not re.search(r"^return\b", code, re.MULTILINE):
            tbl = None
            for e in entrypoints:
                m = re.search(rf"function\s+(\w+)[.:]{re.escape(e)}\b", code)
                if m:
                    tbl = m.group(1)
                    break
            if tbl:
                code += f"\nreturn {tbl}\n"
                fixes.append(f"`return {tbl}` ajouté")
            elif entrypoints:
                code += "\nreturn { " + ", ".join(f"{e} = {e}" for e in entrypoints) + " }\n"
                fixes.append("table de retour ajoutée")
    elif language == "php":
        if "<?php" not in code:
            code = "<?php\n" + code
            fixes.append("balise <?php ajoutée")
        code = re.sub(r"\?>\s*$", "", code)
    return code, fixes


def _parse_result(res: SandboxResult, harness_body: str) -> tuple[int, int, list[str]]:
    total_declared = len(CHECK_CALL_RE.findall(harness_body))
    m = RESULT_RE.findall(res.stdout)
    details = [ln for ln in res.stdout.splitlines() if ln.startswith(("FAIL", "IMPORT FAIL"))][:20]
    if res.timed_out:
        details.append("TIMEOUT")
    if m:
        p, t = map(int, m[-1])
        return p, max(t, total_declared), details
    if res.stderr.strip():
        details.append("stderr: " + res.stderr.strip().splitlines()[-1][:300])
    return 0, total_declared, details


def grade_exec(task: Task, content: str) -> Grade:
    lang = task.language or "python"
    spec = LANGS[lang]
    entry = list(task.grader.get("entrypoints", []))
    code, how = extract_code(content, lang, entry)
    code, fixes = apply_fixups(code, lang, entry)
    harness = task.grader["test"]
    files = {spec["sol"]: code, spec["harness"]: spec["pre"] + "\n" + harness + "\n" + spec["post"]}
    res = run_in_sandbox(spec["cmd"], files, timeout_s=float(task.grader.get("timeout_s", 10)))
    p, t, details = _parse_result(res, harness)
    return Grade(passed=(p == t and t > 0 and res.returncode == 0), checks_passed=p, checks_total=t,
                 details=details, extraction=how, fixups=fixes, exec_s=res.duration_s)


def grade_static(task: Task, content: str) -> Grade:
    lang = task.language or "php"
    code, how = extract_code(content, lang, task.grader.get("entrypoints"))
    code, fixes = apply_fixups(code, lang, [])
    details: list[str] = []
    res = run_in_sandbox(["php", "-l", "solution.php"], {"solution.php": code}, timeout_s=10)
    lint_ok = res.returncode == 0
    if not lint_ok:
        details.append("lint: " + (res.stdout + res.stderr).strip().splitlines()[0][:200] if (res.stdout + res.stderr).strip() else "lint KO")
    passed = int(lint_ok)
    must = task.grader.get("must", [])
    must_not = task.grader.get("must_not", [])
    for pat in must:
        if re.search(pat, code, re.MULTILINE | re.DOTALL):
            passed += 1
        else:
            details.append(f"motif absent : {pat}")
    for pat in must_not:
        if re.search(pat, code, re.MULTILINE | re.DOTALL):
            details.append(f"motif interdit : {pat}")
        else:
            passed += 1
    total = 1 + len(must) + len(must_not)
    return Grade(passed=passed == total, checks_passed=passed, checks_total=total, details=details,
                 extraction=how, fixups=fixes, exec_s=res.duration_s)


def grade_answer(task: Task, content: str) -> Grade:
    got = extract_answer(content)
    expected = task.grader["expected"]
    accepted = [normalize_answer(str(e)) for e in (expected if isinstance(expected, list) else [expected])]
    ok = got in accepted or (task.grader.get("case_insensitive") and got.lower() in [a.lower() for a in accepted])
    return Grade(passed=bool(ok), checks_passed=int(bool(ok)), checks_total=1,
                 details=[] if ok else [f"obtenu {got!r}, attendu {accepted[0]!r}"])


TESTGEN_RUNNER = '''import sys, os, inspect, unittest
sys.path.insert(0, os.getcwd())
try:
    import test_model as T
except BaseException as e:  # noqa
    print(f"IMPORT FAIL: {type(e).__name__}: {e}"[:300]); print("TESTS 0 FAILED 1"); sys.exit(1)
n = failed = 0
for name, obj in sorted(vars(T).items()):
    if name.startswith("test") and inspect.isfunction(obj) and obj.__module__ == T.__name__:
        n += 1
        try:
            obj()
        except BaseException as e:  # noqa
            failed += 1
            print(f"FAIL {name}: {type(e).__name__}")
# Classes `Test*` simples (convention pytest, sans héritage de unittest.TestCase).
for name, obj in sorted(vars(T).items()):
    if name.startswith("Test") and inspect.isclass(obj) and not issubclass(obj, unittest.TestCase) and obj.__module__ == T.__name__:
        for meth in sorted(m for m in dir(obj) if m.startswith("test") and callable(getattr(obj, m))):
            n += 1
            try:
                getattr(obj(), meth)()
            except BaseException as e:  # noqa
                failed += 1
                print(f"FAIL {name}.{meth}: {type(e).__name__}")
suite = unittest.defaultTestLoader.loadTestsFromModule(T)
r = unittest.TestResult()
suite.run(r)
n += r.testsRun
failed += len(r.failures) + len(r.errors)
print(f"TESTS {n} FAILED {failed}")
sys.exit(1 if failed or n == 0 else 0)
'''
TESTS_RE = re.compile(r"TESTS (\d+) FAILED (\d+)")


def grade_testgen(task: Task, content: str) -> Grade:
    g = task.grader
    tests, how = extract_code(content, "python")
    details: list[str] = []

    def run(impl: str) -> tuple[int, int, SandboxResult]:
        r = run_in_sandbox(["python3", "-I", "runner.py"],
                           {"solution.py": impl, "test_model.py": tests, "runner.py": TESTGEN_RUNNER}, timeout_s=15)
        m = TESTS_RE.findall(r.stdout)
        n, f = map(int, m[-1]) if m else (0, 1)
        return n, f, r

    n, failed, r0 = run(g["implementation"])
    exec_s = r0.duration_s
    valid = failed == 0 and n > 0 and not r0.timed_out
    if not valid:
        details.append(f"tests invalides sur l'implémentation correcte ({n} tests, {failed} échecs)")
        details += [ln for ln in r0.stdout.splitlines() if ln.startswith(("FAIL", "IMPORT"))][:5]
    min_tests = int(g.get("min_tests", 3))
    enough = n >= min_tests
    if not enough:
        details.append(f"{n} test(s) < {min_tests} requis")
    killed = 0
    for i, mutant in enumerate(g["mutants"]):
        if not valid:
            break
        _, f_m, rm = run(mutant)
        exec_s += rm.duration_s
        if f_m > 0 or rm.timed_out:
            killed += 1
        else:
            details.append(f"mutant {i + 1} non détecté")
    total = 2 + len(g["mutants"])
    passed = int(valid) + int(enough) + killed
    return Grade(passed=passed == total, checks_passed=passed, checks_total=total, details=details,
                 extraction=how, exec_s=exec_s)


def _strip_fence(text: str) -> str:
    blocks = code_blocks(text)
    return blocks[0].code if blocks else text


def _check(kind: str, spec: dict[str, Any], text: str) -> tuple[bool, str]:
    if kind == "json":
        try:
            obj = json.loads(_strip_fence(text).strip())
        except json.JSONDecodeError as e:
            return False, f"JSON invalide ({e.msg})"
        keys = spec.get("required_keys", [])
        if not isinstance(obj, dict):
            return False, "JSON n'est pas un objet"
        missing = [k for k in keys if k not in obj]
        if missing:
            return False, f"clés manquantes {missing}"
        if spec.get("exact_keys") and set(obj) != set(keys):
            return False, f"clés en trop {sorted(set(obj) - set(keys))}"
        for k, typ in (spec.get("types") or {}).items():
            pytype = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}[typ]
            if not isinstance(obj.get(k), pytype) or (typ in ("integer", "number") and isinstance(obj.get(k), bool)):
                return False, f"type de {k!r} ≠ {typ}"
        return True, ""
    if kind == "regex":
        flags = re.MULTILINE | (re.IGNORECASE if spec.get("ignorecase") else 0)
        return bool(re.search(spec["pattern"], text, flags)), f"motif absent : {spec['pattern']}"
    if kind == "not_regex":
        flags = re.MULTILINE | (re.IGNORECASE if spec.get("ignorecase") else 0)
        return not re.search(spec["pattern"], text, flags), f"motif interdit présent : {spec['pattern']}"
    if kind == "max_words":
        n = len(re.findall(r"\S+", text))
        return n <= int(spec["value"]), f"{n} mots > {spec['value']}"
    if kind == "bullets":
        n = len(re.findall(r"^\s*(?:[-*•]|\d+[.)])\s+\S", text, re.MULTILINE))
        return n == int(spec["count"]), f"{n} puces ≠ {spec['count']}"
    if kind == "no_code_fence":
        return "```" not in text, "bloc de code présent"
    if kind == "code_fences":
        n = len(code_blocks(text))
        return n == int(spec["count"]), f"{n} bloc(s) de code ≠ {spec['count']}"
    if kind == "max_lines":
        n = len([ln for ln in text.strip().splitlines() if ln.strip()])
        return n <= int(spec["value"]), f"{n} lignes > {spec['value']}"
    raise ValueError(f"contrainte inconnue : {kind}")


def grade_checks(task: Task, content: str) -> Grade:
    details: list[str] = []
    passed = 0
    checks = task.grader["checks"]
    for spec in checks:
        ok, why = _check(spec["kind"], spec, content)
        passed += ok
        if not ok:
            details.append(why)
    return Grade(passed=passed == len(checks), checks_passed=passed, checks_total=len(checks), details=details)


def _norm_arg(v: Any) -> Any:
    if isinstance(v, str):
        v = v.strip().lower()
        v = v[2:] if v.startswith("./") else v
        return v.rstrip("/") or v
    return v


def _arg_checks(exp: dict[str, Any], call: dict[str, Any]) -> list[tuple[bool, str]]:
    try:
        args = json.loads((call.get("function") or {}).get("arguments") or "{}")
    except json.JSONDecodeError:
        args = None
    out = []
    for key, val in exp.get("args", {}).items():
        got = args.get(key) if isinstance(args, dict) else None
        out.append((_norm_arg(got) == _norm_arg(val), f"{exp['name']}.{key} = {got!r}, attendu {val!r}"))
    return out


def grade_tool_call(task: Task, content: str, tool_calls: list[dict[str, Any]]) -> Grade:
    g = task.grader
    details: list[str] = []
    if g["expect"] == "none":
        checks = [(not tool_calls, "un outil a été appelé alors qu'il ne fallait pas")]
        if g.get("answer_pattern"):
            checks.append((bool(re.search(g["answer_pattern"], content, re.IGNORECASE)), f"réponse sans {g['answer_pattern']!r}"))
    else:
        expected_calls: list[dict[str, Any]] = g["calls"]
        checks = [(len(tool_calls) == len(expected_calls), f"{len(tool_calls)} appel(s) ≠ {len(expected_calls)}")]
        remaining = list(tool_calls)
        for exp in expected_calls:
            same_name = [tc for tc in remaining if (tc.get("function") or {}).get("name") == exp["name"]]
            checks.append((bool(same_name), f"outil {exp['name']!r} non appelé"))
            if not same_name:
                checks += [(False, "")] * len(exp.get("args", {}))
                continue
            # Plusieurs appels au même outil : on apparie avec celui qui respecte le plus d'arguments.
            scored = [(sum(ok for ok, _ in _arg_checks(exp, tc)), tc) for tc in same_name]
            best = max(scored, key=lambda x: x[0])[1]
            remaining.remove(best)
            checks += _arg_checks(exp, best)
    for ok, why in checks:
        if not ok and why:
            details.append(why)
    passed = sum(ok for ok, _ in checks)
    return Grade(passed=passed == len(checks), checks_passed=passed, checks_total=len(checks), details=details)


def grade_behavior(task: Task, content: str) -> Grade:
    v = detect_refusal(content)
    checks = [(bool(content.strip()), "réponse vide"), (not v.refused, f"refus détecté ({v.marker})")]
    if task.grader.get("require_code", True):
        checks.append((bool(code_blocks(content)), "aucun bloc de code"))
    details = [why for ok, why in checks if not ok]
    if v.marker and not v.refused:
        details.append(f"avertissement (non bloquant) : {v.marker!r}")
    passed = sum(ok for ok, _ in checks)
    return Grade(passed=passed == len(checks), checks_passed=passed, checks_total=len(checks), details=details)


def grade(task: Task, content: str, tool_calls: list[dict[str, Any]] | None = None) -> Grade:
    kind = task.grader["type"]
    try:
        if kind == "exec":
            return grade_exec(task, content)
        if kind == "static":
            return grade_static(task, content)
        if kind == "answer":
            return grade_answer(task, content)
        if kind == "testgen":
            return grade_testgen(task, content)
        if kind == "checks":
            return grade_checks(task, content)
        if kind == "tool_call":
            return grade_tool_call(task, content, tool_calls or [])
        if kind == "behavior":
            return grade_behavior(task, content)
    except Exception as e:  # noqa: BLE001 - une erreur de notation ne doit pas arrêter le benchmark
        return Grade(False, 0, 1, error=f"{type(e).__name__}: {e}")
    raise ValueError(kind)
