"""Offline tests for step 5: write proposals, approval, backups, undo."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from test_agent import FakeClient, answer, call, snapshot  # noqa: E402

from qce.agent import EDIT_SYSTEM_PROMPT, AuditLog, EditAgent  # noqa: E402
from qce.permissions import AccessDenied, Limits, Workspace  # noqa: E402
from qce.permissions.checkpoints import CheckpointStore  # noqa: E402
from qce.profiles import abliterated_violations  # noqa: E402
from qce.tools import ToolError  # noqa: E402
from qce.tools.write import MAX_WRITE_BYTES, WriteTools, describe_proposal  # noqa: E402


def setup_ws() -> tuple[Workspace, CheckpointStore, WriteTools, Path]:
    base = Path(tempfile.mkdtemp())
    proj = base / "proj"
    proj.mkdir()
    (proj / "app.py").write_text("def f():\n    return 1\n\ndef g():\n    return 1\n")
    os.chmod(proj / "app.py", 0o750)
    (proj / ".env").write_text("K=secret\n")
    (proj / ".git").mkdir()
    (base / "outside").mkdir()
    os.symlink(base / "outside", proj / "folder_link")
    os.symlink(proj / "app.py", proj / "app_link.py")
    ws = Workspace(proj)
    store = CheckpointStore(proj, base=base / "checkpoints")
    return ws, store, WriteTools(ws, store), base


class WriteToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws, self.store, self.w, self.base = setup_ws()
        self.proj = self.ws.root

    def test_proposal_writes_nothing_until_apply(self) -> None:
        p = self.w.create_file("site/index.html", "<h1>Hello</h1>\n")
        self.assertFalse((self.proj / "site").exists())
        self.assertIn("+<h1>Hello</h1>", p.diff)
        self.assertIn("/dev/null", p.diff)
        changes = self.w.apply(p)
        self.assertEqual((self.proj / "site/index.html").read_text(), "<h1>Hello</h1>\n")
        self.assertEqual([c.op for c in changes], ["mkdir", "create"])

    def test_no_silent_overwrite(self) -> None:
        with self.assertRaisesRegex(ToolError, "already exists"):
            self.w.create_file("app.py", "x = 2\n")
        p = self.w.create_file("app.py", "x = 2\n", overwrite=True)
        self.assertEqual(p.op, "overwrite")
        self.assertIn("-def f():", p.diff)

    def test_edit_unique_and_errors(self) -> None:
        p = self.w.edit_file("app.py", "def f():\n    return 1", "def f():\n    return 42")
        self.assertIn("+    return 42", p.diff)
        with self.assertRaisesRegex(ToolError, "2 times"):
            self.w.edit_file("app.py", "return 1", "return 2")
        self.assertEqual(self.w.edit_file("app.py", "return 1", "return 2", replace_all=True).after.count(b"return 2"), 2)  # type: ignore[union-attr]
        with self.assertRaisesRegex(ToolError, "not found"):
            self.w.edit_file("app.py", "nonexistent", "x")
        with self.assertRaisesRegex(ToolError, "not found"):
            self.w.edit_file("new.py", "a", "b")

    def test_whitespace_tolerant_edit(self) -> None:
        (self.proj / "page.html").write_text("<ul>\n        <li>A</li>\n        <li>B</li>\n</ul>\n")
        p = self.w.edit_file("page.html", "<li>B</li>", "<li>B</li>\n<li>C</li>")  # exact unique : direct
        self.assertIn(b"<li>B</li>\n<li>C</li>", p.after)  # type: ignore[arg-type]
        p = self.w.edit_file("page.html", "  <li>A</li>\n  <li>B</li>", "  <li>A</li>\n  <li>B</li>\n  <li>C</li>")
        self.assertEqual(p.after.decode(), "<ul>\n        <li>A</li>\n        <li>B</li>\n        <li>C</li>\n</ul>\n")  # type: ignore[union-attr]
        self.assertTrue(any("whitespace-tolerant" in n for n in p.notes))
        (self.proj / "dup.txt").write_text("  x\n  y\n x\n y\n")
        with self.assertRaisesRegex(ToolError, "2 places"):
            self.w.edit_file("dup.txt", "x\ny", "z")

    def test_insert_lines(self) -> None:
        p = self.w.insert_lines("app.py", 2, "    # comment")
        self.assertEqual(p.after.decode().splitlines()[2], "    # comment")  # type: ignore[union-attr]
        self.assertIn("+    # comment", p.diff)
        self.assertTrue(self.w.insert_lines("app.py", 0, "# header").after.decode().startswith("# header\ndef f():"))  # type: ignore[union-attr]
        with self.assertRaisesRegex(ToolError, "between 0 and 5"):
            self.w.insert_lines("app.py", 99, "x")

    def test_replace_lines(self) -> None:
        p = self.w.replace_lines("app.py", 1, 2, "def f():\n    return 99")
        self.assertEqual(p.after.decode(), "def f():\n    return 99\n\ndef g():\n    return 1\n")  # type: ignore[union-attr]
        self.assertIn("(deletion)", self.w.replace_lines("app.py", 3, 3, "").summary)
        for bad in ((0, 1), (2, 1), (1, 99)):
            with self.assertRaisesRegex(ToolError, "invalid lines"):
                self.w.replace_lines("app.py", *bad, "x")

    def test_line_edit_off_by_some_lines_is_realigned(self) -> None:
        # Real failure (fix_eval, c-words, LM Studio 0.4.30): the model meant lines 8-11 (loop + return) but asked
        # for 5-10, which deletes the declarations and leaves one "}" too many. The range is realigned.
        src = (Path(__file__).resolve().parents[1] / "examples/bugfix/c-words/words.c").read_text()
        (self.proj / "words.c").write_text(src)
        text = ("int in_word = 0;\nfor (const char *p = s; *p; p++) {\n    if (isspace((unsigned char)*p)) {\n"
                "        in_word = 0;\n    } else if (!in_word) {\n        in_word = 1;\n        count++;\n    }\n}\n"
                "return count;")
        p = self.w.replace_lines("words.c", 5, 10, text)
        self.assertIn("lines 8-11", p.summary)
        self.assertIn("adjusted from 5-10 to 8-11", describe_proposal(p))
        after = p.after.decode()  # type: ignore[union-attr]
        self.assertIn("int count_words(const char *s) {\n    int count = 0;\n    if (s == 0", after)  # nothing lost
        self.assertTrue(after.endswith("return count;\n}\n"))
        self.assertNotIn("count + 1", after)

    def test_unbalanced_line_edit_without_safe_range_is_rejected(self) -> None:
        src = ('int f(int x) {\n    if (x > 0) {\n        return 1;\n    }\n    return 0;\n}\n')
        (self.proj / "f.c").write_text(src)
        with self.assertRaisesRegex(ToolError, r"\{\} \+1[\s\S]*off by one[\s\S]*<- in the range[\s\S]*edit_file"):
            self.w.replace_lines("f.c", 3, 3, "        while (x) {\n        return 1;")
        # A balanced structural change and brackets inside strings are not flagged.
        self.w.replace_lines("f.c", 5, 5, "    if (x < 0) { return -1; }\n    return 0;")
        self.w.replace_lines("f.c", 1, 1, 'static const char *OPEN = "{(";\nint f(int x) {')

    def test_line_edit_that_breaks_html_tags_is_rejected(self) -> None:
        # Real failure (edit_eval, phase B): replace_lines over the closing </div> of the previous product.
        (self.proj / "index.html").write_text(
            '<section id="products">\n    <div class="product">\n        <h3>Bread</h3>\n    </div>\n'
            '    <div class="product">\n        <h3>Cake</h3>\n    </div>\n</section>\n')
        with self.assertRaisesRegex(ToolError, r"<div> \+1"):
            self.w.replace_lines("index.html", 4, 5, '\n    <div class="product">\n        <h3>Croissant</h3>')
        with self.assertRaisesRegex(ToolError, r"<div> -1"):
            self.w.insert_lines("index.html", 6, "    </div>")
        # A self-contained product written over the previous product's closing </div> (edit_eval phase B):
        # no nearby range keeps the balance without deleting another product → rejected, nothing lost.
        with self.assertRaisesRegex(ToolError, r"<div> \+1"):
            self.w.replace_lines("index.html", 4, 4, '    <div class="product">\n        <h3>Croissant</h3>\n    </div>')
        ok = '    <div class="product">\n        <h3>Croissant</h3>\n        <img src="c.png"><br>\n    </div>'
        self.assertIn("Croissant", self.w.insert_lines("index.html", 7, ok).after.decode())  # type: ignore[union-attr]
        (self.proj / "notes.md").write_text("Steps:\n1) read\n")
        self.w.insert_lines("notes.md", 2, "2) write")             # prose files are not checked

    def test_not_found_shows_closest_region(self) -> None:
        with self.assertRaisesRegex(ToolError, r"lines 4-5[\s\S]*def g\(\):") as cm:
            self.w.edit_file("app.py", "def g():\n    return 2", "def g():\n    return 3")
        self.assertIn("replace_lines", str(cm.exception))

    def test_ambiguity_error_lists_lines(self) -> None:
        with self.assertRaisesRegex(ToolError, r"line 2 .*line 5"):
            self.w.edit_file("app.py", "return 1", "return 2")

    def test_line_number_prefixes_tolerated(self) -> None:
        p = self.w.edit_file("app.py", "    4| def g():\n    5|     return 1", "    4| def g():\n    5|     return 7")
        self.assertIn(b"def g():\n    return 7", p.after)  # type: ignore[arg-type]
        self.assertTrue(p.notes)

    def test_forbidden_targets(self) -> None:
        for path, exc in ((".env", AccessDenied), ("../evil.txt", AccessDenied), ("/tmp/evil.txt", AccessDenied),
                          (".git/config", AccessDenied), ("folder_link/x.txt", AccessDenied), ("app_link.py", AccessDenied),
                          ("id_rsa", AccessDenied), (".", AccessDenied)):
            with self.assertRaises(exc, msg=path):
                self.w.create_file(path, "x", overwrite=True)
        with self.assertRaises(ToolError):
            self.w.create_file("big.txt", "x" * (MAX_WRITE_BYTES + 1))
        self.assertFalse((self.base / "outside" / "x.txt").exists())

    def test_concurrent_change_aborts_apply(self) -> None:
        p = self.w.edit_file("app.py", "def f():", "def f2():")
        (self.proj / "app.py").write_text("modified by the user\n")
        with self.assertRaisesRegex(ToolError, "changed since"):
            self.w.apply(p)
        self.assertEqual((self.proj / "app.py").read_text(), "modified by the user\n")

    def test_atomic_and_mode_preserved(self) -> None:
        self.w.apply(self.w.edit_file("app.py", "def f():", "def f2():"))
        self.assertEqual(os.stat(self.proj / "app.py").st_mode & 0o777, 0o750)
        self.assertEqual([p.name for p in self.proj.iterdir() if p.name.startswith(".qce-tmp")], [])

    def test_store_outside_workspace(self) -> None:
        self.assertNotIn(self.proj, self.store.dir.parents)
        with self.assertRaises(ValueError):
            CheckpointStore(self.proj, base=self.proj / "cache")
        unresolved = Path(str(self.proj).replace("/private/var/", "/var/", 1))  # same folder through the /var link
        with self.assertRaises(ValueError):
            CheckpointStore(unresolved, base=unresolved / "cache")


class UndoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws, self.store, self.w, _ = setup_ws()
        self.proj = self.ws.root
        self.before = snapshot(self.proj)
        self.original = (self.proj / "app.py").read_bytes()

    def test_undo_session_restores_everything(self) -> None:
        self.w.apply(self.w.create_file("a/b/c.txt", "new\n"))
        self.w.apply(self.w.edit_file("app.py", "def f():", "def renamed():"))
        self.w.apply(self.w.create_file("app.py", "replaced\n", overwrite=True))
        self.w.apply(self.w.create_directory("empty/sub"))  # type: ignore[arg-type]
        rep = self.store.undo_session(self.store.session)
        self.assertEqual(rep.conflicts, [])
        self.assertEqual(len(rep.reverted), 7)  # 2+1 folders, 1 creation, 1 edit, 1 replacement, 2 empty folders
        self.assertEqual((self.proj / "app.py").read_bytes(), self.original)
        self.assertEqual(os.stat(self.proj / "app.py").st_mode & 0o777, 0o750)
        self.assertFalse((self.proj / "a").exists())
        self.assertFalse((self.proj / "empty").exists())
        after = {k: v.split(":")[0] for k, v in snapshot(self.proj).items()}
        self.assertEqual(after, {k: v.split(":")[0] for k, v in self.before.items()})

    def test_conflict_detected_and_force(self) -> None:
        self.w.apply(self.w.edit_file("app.py", "def f():", "def f2():"))
        (self.proj / "app.py").write_text("user's own work\n")
        rep = self.store.undo_last()
        self.assertEqual(len(rep.conflicts), 1)
        self.assertEqual((self.proj / "app.py").read_text(), "user's own work\n")
        rep = self.store.undo_last(force=True)
        self.assertEqual((self.proj / "app.py").read_bytes(), self.original)

    def test_double_undo_is_noop_and_journal_persists(self) -> None:
        self.w.apply(self.w.create_file("x.txt", "1\n"))
        self.store.undo_last()
        reloaded = CheckpointStore(self.proj, base=self.store.dir.parent)
        self.assertTrue(all(c.undone for c in reloaded.changes()))
        self.assertIn("no change to undo", reloaded.undo_last().skipped[0])

    def test_nonempty_dir_kept(self) -> None:
        self.w.apply(self.w.create_file("d/x.txt", "1\n"))
        (self.proj / "d" / "personal.txt").write_text("keep me\n")
        rep = self.store.undo_session(self.store.session)
        self.assertTrue((self.proj / "d" / "personal.txt").exists())
        self.assertEqual(len(rep.conflicts), 1)


class EditAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws, self.store, _, base = setup_ws()
        self.ws = Workspace(self.ws.root, limits=Limits(max_iterations=6))
        self.proj = self.ws.root
        self.log = base / "audit.jsonl"

    def agent(self, script: list[Any], approver: Any, **kw: Any) -> tuple[Any, FakeClient, EditAgent]:
        c = FakeClient(script)
        a = EditAgent(c, self.ws, write_approver=approver, store=self.store, audit=AuditLog(self.log), **kw)  # type: ignore[arg-type]
        return a.run("Create a page"), c, a

    def test_approved_write_applied(self) -> None:
        seen: list[str] = []
        res, c, _ = self.agent([call("create_file", path="index.html", content="<p>ok</p>\n"), answer("done")],
                               lambda p: (seen.append(p.diff) or True, ""))
        self.assertEqual((self.proj / "index.html").read_text(), "<p>ok</p>\n")
        self.assertIn("+<p>ok</p>", seen[0])
        self.assertIn("undoable", c.calls[1][-1]["content"])
        self.assertEqual(res.events[0].decision, "allowed")

    def test_refused_write_not_applied_and_comment_fed_back(self) -> None:
        res, c, _ = self.agent([call("create_file", path="index.html", content="<p>non</p>"), answer("understood")],
                               lambda p: (False, "use home.html instead"))
        self.assertFalse((self.proj / "index.html").exists())
        self.assertIn("use home.html instead", c.calls[1][-1]["content"])
        self.assertIn("adjusted to the comment", c.calls[1][-1]["content"])
        self.assertEqual(res.events[0].decision, "denied")

    def test_no_approver_means_no_write(self) -> None:
        self.agent([call("create_file", path="x.txt", content="x"), answer("ok")], None)
        self.assertFalse((self.proj / "x.txt").exists())

    def test_reads_need_no_approval_and_writes_limit(self) -> None:
        calls: list[str] = []
        script = [call("read_file", path="app.py"), call("create_file", path="a.txt", content="1"),
                  call("create_file", path="b.txt", content="2"), answer("ok")]
        self.agent(script, lambda p: (calls.append(p.rel) or True, ""), max_writes=1)
        self.assertEqual(calls, ["a.txt"])  # read without approval; 2nd write blocked by the limit
        self.assertFalse((self.proj / "b.txt").exists())

    def test_audit_has_metadata_not_content(self) -> None:
        self.agent([call("create_file", path="index.html", content="PRIVATE_CONTENT_123\n"), answer("ok")], lambda p: (True, ""))
        text = self.log.read_text()
        events = [json.loads(line)["event"] for line in text.splitlines()]
        self.assertEqual(events, ["start", "proposal", "write", "tool", "end"])
        self.assertNotIn("PRIVATE_CONTENT_123", text)
        recs = [json.loads(line) for line in text.splitlines()]
        self.assertEqual(len({r["session"] for r in recs}), 1)  # a single audit session
        self.assertIn("changes_session", recs[2])

    def test_large_args_compacted_after_write(self) -> None:
        big = "line\n" * 400
        script = [call("create_file", path="big.txt", content=big), call("list_directory", path="."), answer("ok")]
        c = FakeClient(script, ctx=2600)  # small context to force compaction
        EditAgent(c, self.ws, write_approver=lambda p: (True, ""), store=self.store, max_tokens=400).run("q")  # type: ignore[arg-type]
        last = c.calls[-1]
        writes = [tc for m in last if m["role"] == "assistant" for tc in m.get("tool_calls") or []
                  if tc["function"]["name"] == "create_file"]
        if writes:  # exchange kept: its large arguments are trimmed
            self.assertIn("lines omitted", json.loads(writes[0]["function"]["arguments"])["content"])
        else:  # exchange removed entirely: the removal is reported
            self.assertIn("old exchange(s) removed", json.dumps(last, ensure_ascii=False))
        self.assertNotIn("line\nline\nline\nline", json.dumps(last, ensure_ascii=False))
        self.assertEqual((self.proj / "big.txt").read_text(), big)  # the write did happen

    def test_realistic_file_size_accepted(self) -> None:
        html = "<!DOCTYPE html>\n" + "<p>a paragraph of realistic content</p>\n" * 120  # ≈ 4.7 KB
        res, _, _ = self.agent([call("create_file", path="index.html", content=html), answer("ok")], lambda p: (True, ""))
        self.assertEqual(res.events[0].decision, "allowed", res.events[0].reason)
        self.assertEqual((self.proj / "index.html").read_text(), html)

    def test_invalid_call_content_not_logged(self) -> None:
        secret = "INVALID_CONTENT_XYZ"
        res, _, _ = self.agent([call("create_file", path="", content=secret, extra="x"), answer("ok")], lambda p: (True, ""))
        self.assertEqual(res.events[0].decision, "invalid")
        self.assertNotIn(secret, self.log.read_text())
        self.assertNotIn(secret, res.events[0].line())

    def test_diff_in_text_triggers_one_nudge(self) -> None:
        text_diff = "Here is the diff:\n```diff\n--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-def f():\n+def h():\n```"
        script = [answer(text_diff), call("edit_file", path="app.py", old_text="def f():", new_text="def h():"), answer("done")]
        res, c, _ = self.agent(script, lambda p: (True, ""))
        self.assertIn("no write tool was called", c.calls[1][-1]["content"])
        self.assertIn("def h():", (self.proj / "app.py").read_text())
        self.assertEqual(res.answer, "done")
        # a single nudge: a second textual diff is accepted as the final answer
        res2, _, _ = self.agent([answer(text_diff), answer(text_diff)], lambda p: (True, ""))
        self.assertIn("```diff", res2.answer)

    def test_reread_allowed_after_error(self) -> None:
        script = [call("read_file", path="app.py"), call("edit_file", path="app.py", old_text="absent", new_text="x"),
                  call("read_file", path="app.py")] + [call("read_file", path="app.py")] * 3 + [answer("ok")]
        res, _, _ = self.agent(script, lambda p: (True, ""))
        self.assertEqual([e.decision for e in res.events], ["allowed", "error", "allowed", "repeated"])

    def test_failed_write_skips_later_writes_same_file_same_turn(self) -> None:
        from qce.lmstudio import ChatResult, Usage

        batch = ChatResult("", "m", "tool_calls", Usage(1, 1), tool_calls=[
            {"id": "a", "type": "function", "function": {"name": "edit_file", "arguments": json.dumps({"path": "app.py", "old_text": "absent", "new_text": "x"})}},
            {"id": "b", "type": "function", "function": {"name": "edit_file", "arguments": json.dumps({"path": "app.py", "old_text": "def f():", "new_text": "def z():"})}},
        ])
        res, _, _ = self.agent([batch, answer("ok")], lambda p: (True, ""))
        self.assertEqual([e.decision for e in res.events], ["error", "error"])
        self.assertIn("skipped", res.events[1].reason)
        self.assertNotIn("def z", (self.proj / "app.py").read_text())

    def test_require_change_nudges_once(self) -> None:
        c = FakeClient([answer("The code looks correct."), call("replace_lines", path="app.py", start_line=2, end_line=2,
                        text="    return 2"), answer("fixed")])
        a = EditAgent(c, self.ws, write_approver=lambda p: (True, ""), store=self.store, require_change=True)  # type: ignore[arg-type]
        res = a.run("fix it")
        self.assertIn("No fix was applied", c.calls[1][-1]["content"])
        self.assertEqual((res.answer, a.writes_applied), ("fixed", 1))
        c2 = FakeClient([answer("```js\nconst x = 1\n```")])
        a2 = EditAgent(c2, self.ws, write_approver=lambda p: (True, ""), store=self.store)  # type: ignore[arg-type]
        self.assertIn("```js", a2.run("q").answer)  # outside fix mode: a lone code block is not nudged

    def test_safe_args_idempotent(self) -> None:
        from qce.agent.readonly_agent import safe_args

        once = safe_args({"path": "a", "content": "x" * 2400})
        self.assertEqual(once, {"path": "a", "content": "<2400 chars>"})
        self.assertEqual(safe_args(once), once)

    def test_prompt_is_abliterated_safe(self) -> None:
        self.assertEqual(abliterated_violations(EDIT_SYSTEM_PROMPT), [])


class ChangesCLITests(unittest.TestCase):
    def test_list_and_undo_cli(self) -> None:
        from qce import cli
        from qce.permissions import checkpoints

        ws, _, _, base = setup_ws()
        with mock.patch.object(checkpoints, "CHECKPOINTS_DIR", base / "cp"), \
                mock.patch("qce.permissions.checkpoints.CheckpointStore.__init__.__defaults__", (base / "cp", None)):
            store = checkpoints.CheckpointStore(ws.root)
            w = WriteTools(ws, store)
            w.apply(w.create_file("page.html", "<p>x</p>\n"))
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.main(["changes", "list", "--workspace", str(ws.root)]), 0)
                self.assertEqual(cli.main(["changes", "undo", "--workspace", str(ws.root), "--session", store.session, "--yes"]), 0)
            self.assertIn("page.html", out.getvalue())
            self.assertIn("✔ undone", out.getvalue())
            self.assertFalse((ws.root / "page.html").exists())


if __name__ == "__main__":
    unittest.main()
