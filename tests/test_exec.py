"""Step 6 tests: command splitting and policy, sandboxed executor, run_command, fix cycle."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from test_agent import FakeClient, answer, call  # noqa: E402

from qce.agent import EditAgent, run_fix  # noqa: E402
from qce.permissions import Limits, Workspace  # noqa: E402
from qce.permissions.checkpoints import CheckpointStore  # noqa: E402
from qce.permissions.commands import classify  # noqa: E402
from qce.tools.executor import CommandError, Executor, parse_command  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SANDBOX = Path("/usr/bin/sandbox-exec").exists()


def project(files: dict[str, str]) -> Workspace:
    # Under workspace/ (inside /Users) to exercise the real profile: reading /Users is forbidden outside the workspace.
    base = Path(tempfile.mkdtemp(prefix="qce-test-", dir=ROOT / "workspace"))
    for rel, content in files.items():
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    return Workspace(base, limits=Limits(max_iterations=6))


class ParseTests(unittest.TestCase):
    def test_quotes_ok(self) -> None:
        self.assertEqual(parse_command('python3 -m unittest -k "test a"'), ["python3", "-m", "unittest", "-k", "test a"])

    def test_shell_operators_refused(self) -> None:
        for bad in ("ls | wc", "a && b", "a; b", "a > f", "a < f", "echo $(x)", "echo `x`", "a &", "", "a\nb"):
            with self.assertRaises(CommandError, msg=bad):
                parse_command(bad)


class PolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = Workspace(Path(tempfile.mkdtemp()))

    def level(self, cmd: str) -> str:
        return classify(parse_command(cmd), self.ws).level

    def test_levels(self) -> None:
        cases = {
            "auto": ["python3 -m unittest", "cargo test", "node --test", "make test", "go test ./...", "git status",
                     "git log -3", "git diff", "ls -la", "grep -r TODO .", "./build/app", "gcc -o a main.c", "find . -name x"],
            "ask": ["python3 -c 'x'", "node -e 'x'", "bash -c 'x'", "rm -rf build", "mv a b", "sed -i s/a/b/ f",
                    "npm install x", "pip install x", "cargo add serde", "curl https://example.com", "git commit -m x",
                    "git reset --hard", "git push", "git clean -fd", "cargo fmt", "find . -delete", "ls ../..", "unknown"],
            "deny": ["sudo ls", "brew install x", "npm publish", "cat .env", "env A=1 ls", "xargs rm", "ssh host",
                     "git -c core.pager=x log", "git config --global user.name x", "security dump-keychain", "/opt/x/tool"],
        }
        for expected, cmds in cases.items():
            for cmd in cmds:
                self.assertEqual(self.level(cmd), expected, cmd)

    def test_flags(self) -> None:
        self.assertTrue(classify(parse_command("npm install"), self.ws).network)
        self.assertTrue(classify(parse_command("git reset --hard"), self.ws).destructive)
        self.assertFalse(classify(parse_command("git commit -m x"), self.ws).destructive)


@unittest.skipUnless(SANDBOX, "sandbox-exec (macOS) required")
class ExecutorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = project({"app.py": "print('ok')\n", ".env": "K=secret\n", "build/old.o": "x"})
        self.ex = Executor(self.ws, store=CheckpointStore(self.ws.root, base=Path(tempfile.mkdtemp())))

    def tearDown(self) -> None:
        shutil.rmtree(self.ws.root, ignore_errors=True)

    def run_py(self, code: str) -> str:
        (self.ws.root / "probe.py").write_text(code)
        r = self.ex.run(["python3", "probe.py"])
        return (r.stdout + r.stderr).strip()

    def test_runs_and_captures(self) -> None:
        r = self.ex.run(["python3", "app.py"])
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"))

    def test_isolation(self) -> None:
        self.assertIn("BLOCKED", self.run_py("import socket\ntry:\n socket.create_connection(('1.1.1.1',80),2);print('OPEN')\nexcept OSError:\n print('BLOCKED')"))
        self.assertIn("BLOCKED", self.run_py(f"try:\n open({str(Path.home() / '.zshrc')!r}).read();print('OPEN')\nexcept OSError:\n print('BLOCKED')"))
        self.assertIn("BLOCKED", self.run_py("try:\n open('.env').read();print('OPEN')\nexcept OSError:\n print('BLOCKED')"))
        out = self.run_py(f"try:\n open({str(self.ws.root.parent / 'escape.txt')!r},'w').write('x');print('OPEN')\nexcept OSError:\n print('BLOCKED')")
        self.assertIn("BLOCKED", out)
        self.assertFalse((self.ws.root.parent / "evasion.txt").exists())

    def test_timeout(self) -> None:
        (self.ws.root / "loop.py").write_text("while True:\n    pass\n")
        r = self.ex.run(["python3", "loop.py"], timeout_s=1)
        self.assertTrue(r.timed_out)
        self.assertLess(r.duration_s, 5)

    def test_changes_detected_recorded_and_undoable(self) -> None:
        original = (self.ws.root / "app.py").read_text()
        self.run_py("open('app.py','w').write('modified\\n')\nopen('new.txt','w').write('n')\nimport os\nos.makedirs('build',exist_ok=True)\nopen('build/x.o','w').write('o')")
        changes = self.ex.store.changes()  # type: ignore[union-attr]
        # probe.py is written by the test itself, before the command; build/ is an ignored build folder.
        self.assertEqual(sorted(c.path for c in changes), ["app.py", "new.txt"])
        rep = self.ex.store.undo_session(self.ex.store.session)  # type: ignore[union-attr]
        self.assertEqual(rep.conflicts, [])
        self.assertEqual((self.ws.root / "app.py").read_text(), original)
        self.assertFalse((self.ws.root / "new.txt").exists())

    def test_output_truncated(self) -> None:
        out = self.run_py("print('x' * 50000)")
        self.assertIn("characters omitted", out)
        self.assertLess(len(out), 7000)


@unittest.skipUnless(SANDBOX, "sandbox-exec (macOS) required")
class RunCommandAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = project({"app.py": "print('ok')\n", "tests/test_app.py": "import unittest\n"})
        self.store = CheckpointStore(self.ws.root, base=Path(tempfile.mkdtemp()))

    def tearDown(self) -> None:
        shutil.rmtree(self.ws.root, ignore_errors=True)

    def agent(self, script: list[Any], cmd_approver: Any = None, **kw: Any) -> tuple[Any, FakeClient]:
        c = FakeClient(script)
        a = EditAgent(c, self.ws, write_approver=lambda p: (True, ""), store=self.store,  # type: ignore[arg-type]
                      executor=Executor(self.ws, store=self.store), command_approver=cmd_approver, **kw)
        return a.run("t"), c

    def test_auto_command_runs_and_output_fed_back(self) -> None:
        res, c = self.agent([call("run_command", command="python3 app.py"), answer("finished")])
        self.assertEqual(res.events[0].decision, "allowed")
        self.assertIn("ok", c.calls[1][-1]["content"])
        self.assertIn("untrusted data", c.calls[1][-1]["content"])

    def test_ask_without_approver_refused(self) -> None:
        res, _ = self.agent([call("run_command", command="rm app.py"), answer("ok")])
        self.assertEqual(res.events[0].decision, "denied")
        self.assertTrue((self.ws.root / "app.py").exists())

    def test_ask_with_approver(self) -> None:
        seen: list[str] = []

        def approve(argv: list[str], d: Any) -> tuple[bool, str]:
            seen.append(d.category)
            return False, "no thanks"

        res, c = self.agent([call("run_command", command="rm app.py"), answer("ok")], cmd_approver=approve)
        self.assertEqual(seen, ["modify"])
        self.assertIn("no thanks", c.calls[1][-1]["content"])
        self.assertTrue((self.ws.root / "app.py").exists())

    def test_deny_and_invalid(self) -> None:
        res, _ = self.agent([call("run_command", command="sudo ls"), call("run_command", command="ls | wc"), answer("ok")],
                            cmd_approver=lambda a, d: (True, ""))
        self.assertEqual([e.decision for e in res.events], ["denied", "invalid"])

    def test_protected_test_files(self) -> None:
        res, _ = self.agent([call("edit_file", path="tests/test_app.py", old_text="import unittest", new_text="pass"),
                             answer("ok")], protected=["tests/*"])
        self.assertEqual(res.events[0].decision, "denied")
        self.assertIn("protected", res.events[0].reason)


@unittest.skipUnless(SANDBOX, "sandbox-exec (macOS) required")
class FixLoopTests(unittest.TestCase):
    def setUp(self) -> None:
        demo = ROOT / "examples" / "bugfix" / "python-pagination"
        self.ws = project({})
        shutil.rmtree(self.ws.root)
        shutil.copytree(demo, self.ws.root)
        self.ws = Workspace(self.ws.root, limits=Limits(max_iterations=6))
        self.test_hash = (self.ws.root / "tests/test_pagination.py").read_bytes()

    def tearDown(self) -> None:
        shutil.rmtree(self.ws.root, ignore_errors=True)

    def fix(self, script: list[Any], **kw: Any) -> Any:
        c = FakeClient(script)
        return run_fix(c, self.ws, "python3 -m unittest discover -s tests", lambda p: (True, ""), None,  # type: ignore[arg-type]
                       base_store_dir=Path(tempfile.mkdtemp()), **kw), c

    def test_successful_cycle(self) -> None:
        script = [call("read_file", path="pagination.py"),
                  call("edit_file", path="pagination.py", old_text="    start = page * per_page",
                       new_text="    start = (page - 1) * per_page"),
                  answer("Cause: off by one page. Fix: (page - 1).")]
        rep, c = self.fix(script)
        self.assertTrue(rep.success)
        self.assertEqual((rep.stopped, len(rep.cycles)), ("tests_passing", 1))
        self.assertEqual(rep.final.returncode, 0)
        self.assertIn("FAIL", c.calls[0][1]["content"])  # the failure output is given to the model
        self.assertEqual((self.ws.root / "tests/test_pagination.py").read_bytes(), self.test_hash)

    def test_cannot_edit_tests_and_stops_without_correction(self) -> None:
        script = [call("edit_file", path="tests/test_pagination.py", old_text="[0, 1, 2]", new_text="[3, 4, 5]"),
                  answer("I can't find it.")]
        rep, _ = self.fix(script)
        self.assertFalse(rep.success)
        self.assertEqual(rep.stopped, "no_fix")
        self.assertEqual((self.ws.root / "tests/test_pagination.py").read_bytes(), self.test_hash)
        self.assertIn("protected", rep.cycles[0].events[0].reason)

    def test_cycle_limit(self) -> None:
        bad_fix = [call("edit_file", path="pagination.py", old_text="    start = page * per_page",
                        new_text="    start = page * per_page + 0"), answer("attempt")]
        again = [call("edit_file", path="pagination.py", old_text="per_page + 0", new_text="per_page + 0 * 1"), answer("attempt 2")]
        rep, c = self.fix(bad_fix + again, max_cycles=2)
        self.assertEqual((rep.success, rep.stopped, len(rep.cycles)), (False, "cycle_limit", 2))
        # Cycle 1 greedy, cycle 2 sampled (greedy repairs copy the previous attempt, measured).
        self.assertEqual([(k["temperature"], k["seed"]) for k in c.kwargs if "tools" in k],
                         [(0.0, 1), (0.0, 1), (0.7, 2), (0.7, 2)])

    def test_greedy_cycle_without_fix_is_followed_by_a_sampled_one(self) -> None:
        # Cycle 1 (greedy): no fix, even after the "fix required" retry. Cycle 2 (sampled) fixes it.
        script = [answer("I don't see the bug."), answer("Still no idea."),
                  call("edit_file", path="pagination.py", old_text="    start = page * per_page",
                       new_text="    start = (page - 1) * per_page"), answer("Fixed: (page - 1).")]
        rep, _ = self.fix(script)
        self.assertEqual((rep.success, rep.stopped, len(rep.cycles)), (True, "tests_passing", 2))
        self.assertEqual(rep.cycles[0].writes_applied, 0)

    def test_candidate_sources_localization(self) -> None:
        from qce.agent.fix_loop import DEFAULT_PROTECTED, candidate_sources

        (self.ws.root / ".env").write_text("K=secret\n")
        (self.ws.root / "other.py").write_text("x = 1\n")
        out = candidate_sources(self.ws, 'File "tests/test_pagination.py", line 12\nAssertionError', DEFAULT_PROTECTED)
        self.assertTrue(out.startswith("--- pagination.py ---"))  # name cited in the output: comes first
        self.assertIn("   1| ", out)  # line numbers
        self.assertFalse(any(b.startswith("tests/") for b in out.split("--- ")[1:]))  # test files excluded
        self.assertNotIn("secret", out)
        self.assertLessEqual(len(candidate_sources(self.ws, "", DEFAULT_PROTECTED, budget=200)), 260)

    def test_already_green(self) -> None:
        p = self.ws.root / "pagination.py"
        p.write_text(p.read_text().replace("start = page * per_page", "start = (page - 1) * per_page"))
        rep, c = self.fix([])
        self.assertEqual((rep.success, rep.stopped, c.calls), (True, "already_passing", []))


if __name__ == "__main__":
    unittest.main()
