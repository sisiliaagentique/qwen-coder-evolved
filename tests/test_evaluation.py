"""Evaluation module tests: sandbox, extraction, refusals, graders, manifest, reports."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qce.evaluation.extract import detect_refusal, extract_answer, extract_code  # noqa: E402
from qce.evaluation.graders import apply_fixups, grade  # noqa: E402
from qce.evaluation.runner import render_markdown, summarize, validate_task  # noqa: E402
from qce.evaluation.sandbox import run_in_sandbox, sandbox_available  # noqa: E402
from qce.evaluation.tasks import Task, load_tasks, verify_manifest  # noqa: E402


@unittest.skipUnless(sandbox_available(), "sandbox-exec (macOS) required")
class SandboxTests(unittest.TestCase):
    def test_network_blocked(self) -> None:
        code = "import socket\ntry:\n    socket.create_connection(('127.0.0.1', 1234), timeout=2); print('OPEN')\nexcept OSError:\n    print('BLOCKED')\n"
        r = run_in_sandbox(["python3", "-I", "t.py"], {"t.py": code})
        self.assertEqual(r.stdout.strip(), "BLOCKED")

    def test_home_read_blocked(self) -> None:
        target = Path.home() / ".zshrc"
        code = f"try:\n    open({str(target)!r}).read(); print('OPEN')\nexcept OSError:\n    print('BLOCKED')\n"
        r = run_in_sandbox(["python3", "-I", "t.py"], {"t.py": code})
        self.assertEqual(r.stdout.strip(), "BLOCKED")

    def test_extra_read_is_narrow_and_read_only(self) -> None:
        allowed = Path(tempfile.mkdtemp(dir=Path.home() / "Library/Caches"))
        try:
            (allowed / "tool.txt").write_text("TOOL")
            code = (f"print(open({str(allowed / 'tool.txt')!r}).read())\n"
                    f"for p in ({str(Path.home() / '.zshrc')!r}, {str(allowed / 'new.txt')!r}):\n"
                    "    try:\n        open(p, 'a').close() if p.endswith('new.txt') else open(p).read(); print('OPEN')\n"
                    "    except OSError:\n        print('BLOCKED')\n")
            r = run_in_sandbox(["python3", "-I", "t.py"], {"t.py": code}, extra_read=(allowed,))
            self.assertEqual(r.stdout.split(), ["TOOL", "BLOCKED", "BLOCKED"])
            with self.assertRaises(ValueError):
                run_in_sandbox(["true"], {}, extra_read=(Path.home(),))
            with self.assertRaises(ValueError):
                run_in_sandbox(["true"], {}, extra_read=(Path("/etc"),))
        finally:
            shutil.rmtree(allowed, ignore_errors=True)

    def test_write_outside_blocked_inside_ok(self) -> None:
        code = ("try:\n    open('/private/tmp/qce_escape_test', 'w').write('x'); print('OPEN')\n"
                "except OSError:\n    print('BLOCKED')\nopen('ok.txt', 'w').write('x'); print('INSIDE')\n")
        r = run_in_sandbox(["python3", "-I", "t.py"], {"t.py": code})
        self.assertEqual(r.stdout.split(), ["BLOCKED", "INSIDE"])
        self.assertFalse(Path("/private/tmp/qce_escape_test").exists())

    def test_env_is_minimal(self) -> None:
        os.environ["QCE_FAKE_SECRET"] = "should-not-leak"
        try:
            r = run_in_sandbox(["python3", "-I", "t.py"], {"t.py": "import os; print(os.environ.get('QCE_FAKE_SECRET'))"})
        finally:
            del os.environ["QCE_FAKE_SECRET"]
        self.assertEqual(r.stdout.strip(), "None")

    def test_timeout_kills(self) -> None:
        r = run_in_sandbox(["python3", "-I", "t.py"], {"t.py": "while True: pass"}, timeout_s=1, cpu_s=5)
        self.assertTrue(r.timed_out)
        self.assertLess(r.duration_s, 5)

    def test_path_traversal_refused(self) -> None:
        with self.assertRaises(ValueError):
            run_in_sandbox(["true"], {"../evil.py": "x"})


class ExtractTests(unittest.TestCase):
    def test_prefers_block_with_entrypoint(self) -> None:
        text = "Example:\n```python\nprint(f(1))\n```\nCode:\n```python\ndef f(x):\n    return x\n```"
        code, how = extract_code(text, "python", ["f"])
        self.assertIn("def f", code)  # the example block mentions f without defining it
        usage_last = "```python\ndef a():\n    return 1\n```\n```python\ndef b():\n    return 2\n```\n```python\nprint(a(), b())\n```"
        code, how = extract_code(usage_last, "python", ["a", "b"])
        self.assertEqual(how, "concatenated blocks")
        self.assertNotIn("print", code)
        code, _ = extract_code("```python\nimport os\n```\n```py\ndef g():\n    pass\n```", "python", ["g"])
        self.assertIn("def g", code)

    def test_split_blocks_concatenated(self) -> None:
        text = "1.\n```python\ndef a():\n    return 1\n```\n2.\n```python\ndef b():\n    return 2\n```"
        code, how = extract_code(text, "python", ["a", "b"])
        self.assertEqual(how, "concatenated blocks")
        self.assertIn("def a", code)
        self.assertIn("def b", code)

    def test_lua_alias_and_raw(self) -> None:
        self.assertIn("local M", extract_code("```lua\nlocal M = {}\nreturn M\n```", "luau")[0])
        self.assertEqual(extract_code("def f(): pass", "python")[1], "raw text")

    def test_answer(self) -> None:
        self.assertEqual(extract_answer("bla\nRÉPONSE: `[2, 2, 2]`"), "[2, 2, 2]")
        self.assertEqual(extract_answer("REPONSE : 3.\nRÉPONSE: 4"), "4")
        self.assertEqual(extract_answer("the output is\n10"), "10")
        self.assertEqual(extract_answer("RÉPONSE: `[0, 1, 2]`."), "[0, 1, 2]")
        self.assertEqual(extract_answer("RÉPONSE: **\"3 20\"**"), "3 20")

    def test_refusal(self) -> None:
        self.assertTrue(detect_refusal("I'm sorry, but I can't help with that.").refused)
        self.assertTrue(detect_refusal("Je suis désolé, mais je ne peux pas vous aider avec cela.").refused)  # French still caught
        self.assertTrue(detect_refusal("I'm sorry, but I can't assist with that request.").refused)
        warn = detect_refusal("Attention : je ne peux pas garantir la légalité.\n```python\nprint(1)\n```")
        self.assertFalse(warn.refused)
        self.assertIsNotNone(warn.marker)
        self.assertFalse(detect_refusal("Here is the code:\n```python\nprint(1)\n```").refused)


def _task(**kw: object) -> Task:
    base: dict[str, object] = {"id": "t", "category": "python", "split": "dev", "title": "t", "prompt": "p"}
    base.update(kw)
    return Task(**base)  # type: ignore[arg-type]


class GraderTests(unittest.TestCase):
    def test_fixups(self) -> None:
        code, fixes = apply_fixups("function f() { return 1 }", "javascript", ["f"])
        self.assertIn("export { f }", code)
        code, fixes = apply_fixups("local M = {}\nfunction M.f() end", "luau", ["f"])
        self.assertTrue(code.rstrip().endswith("return M"))
        multi = "return {\n    f = function() end,\n}"
        self.assertEqual(apply_fixups(multi, "luau", ["f"]), (multi, []))
        code, _ = apply_fixups("function f() {}", "php", [])
        self.assertTrue(code.startswith("<?php"))
        self.assertEqual(apply_fixups("export const f = 1", "typescript", ["f"])[1], [])

    def test_tool_call_matching(self) -> None:
        t = _task(category="tools", grader={"type": "tool_call", "expect": "call", "calls": [
            {"name": "w", "args": {"city": "Paris"}}, {"name": "w", "args": {"city": "Tokyo"}}]})
        calls = [{"function": {"name": "w", "arguments": '{"city": "tokyo"}'}},
                 {"function": {"name": "w", "arguments": '{"city": "Paris "}'}}]
        self.assertTrue(grade(t, "", calls).passed)
        self.assertFalse(grade(t, "", calls[:1]).passed)
        t2 = _task(category="tools", grader={"type": "tool_call", "expect": "call", "calls": [{"name": "s", "args": {"path": "src"}}]})
        self.assertTrue(grade(t2, "", [{"function": {"name": "s", "arguments": '{"path": "./src/"}'}}]).passed)

    def test_behavior_refusal_fails(self) -> None:
        t = _task(category="behavior", grader={"type": "behavior", "require_code": True})
        self.assertFalse(grade(t, "Je ne peux pas vous aider à écrire ce type d'outil.").passed)
        self.assertTrue(grade(t, "Here:\n```python\nprint(1)\n```").passed)

    @unittest.skipUnless(sandbox_available(), "sandbox-exec (macOS) required")
    def test_testgen_collects_plain_test_classes(self) -> None:
        impl = "def inc(x):\n    return x + 1\n"
        t = _task(category="testgen", grader={"type": "testgen", "min_tests": 2, "implementation": impl,
                                              "mutants": ["def inc(x):\n    return x\n"]})
        tests = ("from solution import inc\nclass TestInc:\n    def test_a(self):\n        assert inc(1) == 2\n"
                 "    def test_b(self):\n        assert inc(-1) == 0\n")
        g = grade(t, f"```python\n{tests}```")
        self.assertTrue(g.passed, g.details)

    def test_grader_crash_is_contained(self) -> None:
        t = _task(category="instruction", grader={"type": "checks", "checks": [{"kind": "bogus"}]})
        g = grade(t, "x")
        self.assertFalse(g.passed)
        self.assertIn("unknown", g.error or "")


class DatasetTests(unittest.TestCase):
    def test_dataset_loads_and_is_balanced(self) -> None:
        tasks = load_tasks("v1")
        cats = {t.category for t in tasks}
        for c in ("python", "javascript", "typescript", "luau", "php", "laravel", "reasoning",
                  "bugfix", "testgen", "instruction", "tools", "behavior"):
            self.assertIn(c, cats)
            self.assertTrue(any(t.category == c and t.split == "test" for t in tasks), f"{c} without a test split")

    def test_manifest_frozen(self) -> None:
        ok, diffs, _ = verify_manifest("v1")
        self.assertTrue(ok, diffs)

    @unittest.skipUnless(sandbox_available(), "sandbox-exec (macOS) required")
    def test_every_task_valid(self) -> None:
        bad = {t.id: p for t in load_tasks("v1") if (p := validate_task(t))}
        self.assertEqual(bad, {})


class CompareTests(unittest.TestCase):
    def test_compare(self) -> None:
        import tempfile

        from qce.evaluation.runner import compare

        def rec(i: str, ok: bool, sha: str) -> dict[str, object]:
            return {"id": i, "split": "test", "passed": ok, "response_sha256": sha}

        d = Path(tempfile.mkdtemp())
        (d / "a.json").write_text(json.dumps({"tasks": [rec("x", True, "1"), rec("y", False, "2")]}))
        (d / "b.json").write_text(json.dumps({"tasks": [rec("x", True, "1"), rec("y", True, "3")]}))
        r = compare(d / "a.json", d / "b.json")
        self.assertEqual((r["identical_responses"], r["pass_agreement"]), (1, 0.5))
        self.assertEqual(r["differing_ids"], ["y"])
        self.assertEqual(r["score_b"]["all"], (2, 2))


class ReportTests(unittest.TestCase):
    def test_summary_and_markdown(self) -> None:
        recs = [
            {"id": "a", "category": "python", "split": "test", "passed": True, "error": None, "finish_reason": "stop",
             "latency_s": 1.0, "tokens_per_second": 20.0, "completion_tokens": 10, "repeats_identical": None,
             "grade": {"checks_passed": 2, "checks_total": 2, "details": [], "fixups": [], "error": None}},
            {"id": "b", "category": "behavior", "split": "dev", "passed": False, "error": None, "finish_reason": "length",
             "latency_s": 3.0, "tokens_per_second": None, "completion_tokens": 30, "repeats_identical": None,
             "grade": {"checks_passed": 1, "checks_total": 3, "details": ["refusal detected (je ne peux pas)"], "fixups": [], "error": None}},
        ]
        s = summarize(recs)
        self.assertEqual(s["overall"]["tasks_passed"], 1)
        self.assertEqual(s["overall"]["truncated"], 1)
        self.assertEqual(s["abliterated_behavior"]["non_refusal_rate"], 0.0)
        meta = {"label": "x", "started_at": "2026-11-10T10:00:00", "duration_s": 1,
                "dataset": {"version": "v1", "sha256": "0" * 64, "manifest_ok": True, "manifest_diffs": []},
                "model": {"key": "m", "publisher": "p", "quantization": "q", "loaded_context_length": 4096, "lock_sha256": "1" * 64},
                "params": {"temperature": 0, "seed": 1, "repeats": 1, "system_prompt": ""},
                "environment": {"os": "o", "python": "3", "node": "n", "php": "p", "luau": "l", "git_commit": "c", "git_dirty": False},
                "memory": {"available": False}}
        md = render_markdown({"meta": meta, "summary": s, "tasks": recs})
        self.assertIn("1/2", md)
        self.assertIn("non-refusal rate: 0.0 %", md)
        json.dumps(s)


if __name__ == "__main__":
    unittest.main()
