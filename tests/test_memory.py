"""Step 7 tests: persistent per-workspace memory."""
from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from test_agent import FakeClient, answer, call  # noqa: E402

from qce.agent import ReadOnlyAgent  # noqa: E402
from qce.memory import MemError, MemoryStore, SecretRefused, find_secrets, parse_ttl  # noqa: E402
from qce.permissions import Limits, Workspace  # noqa: E402

DECISION = "Database chosen: PostgreSQL 16, picked for transactions and the JSONB type (meeting of 11/10)."


def fresh() -> tuple[MemoryStore, Path, Path]:
    tmp = Path(tempfile.mkdtemp())
    ws = tmp / "project"
    ws.mkdir()
    return MemoryStore(ws, base=tmp / "db"), ws, tmp / "db"


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.m, self.ws, self.base = fresh()

    def tearDown(self) -> None:
        self.m.close()

    def test_add_get_and_dedup(self) -> None:
        a, created = self.m.add("decision", DECISION, provenance="test")
        self.assertTrue(created)
        b, created2 = self.m.add("decision", DECISION.upper().replace(",", " ,"))
        self.assertFalse(created2)
        self.assertEqual((a.id, b.seen_count), (b.id, 2))
        c, created3 = self.m.add("fact", DECISION)  # same text, other kind: distinct
        self.assertTrue(created3)
        self.assertEqual(self.m.get(a.id).content, DECISION)
        self.assertEqual(self.m.get(a.id).provenance, "test")

    def test_validation(self) -> None:
        for kwargs in ({"kind": "other", "content": "x"}, {"kind": "fact", "content": "  "},
                       {"kind": "fact", "content": "x" * 2001}, {"kind": "fact", "content": "x", "source": "unknown"}):
            with self.assertRaises(MemError, msg=kwargs):
                self.m.add(**kwargs)

    def test_secrets_refused_and_logged_without_content(self) -> None:
        secrets = ["password = Sup3rS3cret!", "mot de passe = Sup3rS3cret!", "api_key: abcd1234efgh5678", "ghp_" + "a1B2" * 9,
                   "sk-ant-api03-" + "Zx9" * 10, "AKIAIOSFODNN7EXAMPLE", "4111 1111 1111 1111",
                   "-----BEGIN OPENSSH PRIVATE KEY-----", "postgres://admin:hunter22@db.local/app",
                   "Authorization: Bearer abcdefghijklmnop1234",
                   "production_database_password = Pr0d!S3cret2026", "API_TOKEN=abcdef123456", "token " + "q7Xz9LmP2vR8sT4wY6bN3cK5" + "Hj"]
        for s in secrets:
            with self.assertRaises(SecretRefused, msg=s):
                self.m.add("fact", s)
        self.assertEqual(self.m.list(), [])
        log = json.dumps(self.m.log(100), ensure_ascii=False)
        self.assertIn("secret_refused", log)
        for s in secrets:
            self.assertNotIn(s, log)

    def test_no_false_positive_on_ordinary_facts(self) -> None:
        for s in ["The server listens on port 8080", "llama.cpp version 2.14.0", "Commit 9781e78 approved",
                  "sha256 fingerprint 7229d42af86ed5a1f32aa4007632c0860fd0f5cb65f100b259a47ab62665bc09",
                  "Indentation: 4 spaces, double quotes", "The password is changed on the /account page",
                  "Test UUID 123e4567-e89b-12d3-a456-426614174000"]:
            self.assertEqual(find_secrets(s), [], s)
            self.m.add("fact", s)

    def test_update(self) -> None:
        m, _ = self.m.add("task", "Write the API tests")
        m2 = self.m.update(m.id, status="done", pinned=True, tags="api,tests")
        self.assertEqual((m2.status, m2.pinned, m2.tags), ("done", True, "api,tests"))
        self.assertEqual(self.m.update(m.id, content="Write the REST API tests").content, "Write the REST API tests")
        other, _ = self.m.add("task", "Another task")
        with self.assertRaises(MemError):
            self.m.update(other.id, content="Write the REST API tests")  # would become a duplicate
        with self.assertRaises(SecretRefused):
            self.m.update(m.id, content="token = abcdef123456789")

    def test_delete_leaves_no_trace(self) -> None:
        marker = "Memory_Canary_7f3a9 must disappear"
        m, _ = self.m.add("decision", marker)
        self.m.add("preference", "Keep this")
        self.assertIn(marker.encode(), self.m.path.read_bytes())
        self.m.delete(m.id)
        with self.assertRaises(MemError):
            self.m.get(m.id)
        self.assertEqual(self.m.search("Memory_Canary_7f3a9"), [])
        raw = self.m.path.read_bytes()
        self.assertNotIn(b"Canary", raw)
        self.assertNotIn(marker.encode(), raw)
        self.assertEqual(len(self.m.list()), 1)

    def test_clear_kind(self) -> None:
        self.m.add("task", "t1")
        self.m.add("task", "t2")
        self.m.add("decision", "d1")
        self.assertEqual(self.m.clear("task"), 2)
        self.assertEqual([x.kind for x in self.m.list()], ["decision"])

    def test_expiration(self) -> None:
        t, _ = self.m.add("task", "task with default lifetime")
        p, _ = self.m.add("preference", "permanent preference")
        self.assertIsNotNone(t.expires_at)  # 90 days
        self.assertIsNone(p.expires_at)
        short, _ = self.m.add("fact", "short-lived memory", ttl_days=parse_ttl("12h"))
        self.m.db.execute("UPDATE memories SET expires_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (short.id,))
        self.m.db.commit()
        self.assertEqual(self.m.purge_expired(), 1)
        self.assertEqual({x.id for x in self.m.list()}, {t.id, p.id})
        self.assertIsNone(self.m.add("fact", "permanent", ttl_days=parse_ttl("never"))[0].expires_at)
        with self.assertRaises(MemError):
            parse_ttl("tomorrow")

    def test_search_and_context_block(self) -> None:
        self.m.add("preference", "Always write commit messages in French")
        self.m.add("decision", DECISION)
        self.m.add("fact", "The Redis cache expires after 10 minutes")
        self.assertEqual(self.m.search("redis")[0].content, "The Redis cache expires after 10 minutes")
        self.assertEqual(self.m.search("postgres")[0].kind, "decision")
        block = self.m.context_block("cache redis")
        self.assertIn("commit messages in French", block)
        self.assertIn("PostgreSQL 16", block)
        self.assertIn("Redis", block)
        self.assertLessEqual(len(self.m.context_block("", budget_chars=120)), 120)

    def test_export_import_roundtrip(self) -> None:
        self.m.add("decision", DECISION, tags="bdd")
        data = self.m.export()
        data["memories"].append({"kind": "fact", "content": "password=Sup3rS3cret!", "tags": "", "source": "user"})
        other, _, _ = fresh()
        added, dup, refused = other.import_(data)
        self.assertEqual((added, dup, refused), (1, 0, 1))
        imported = other.list()[0]
        self.assertEqual((imported.content, imported.source), (DECISION, "import"))
        self.assertEqual(other.import_(data)[1], 1)  # re-import = duplicate
        self.assertIn("PostgreSQL 16", self.m.export_markdown())

    def test_per_workspace_and_outside(self) -> None:
        other_ws = self.ws.parent / "other"
        other_ws.mkdir()
        other = MemoryStore(other_ws, base=self.base)
        self.m.add("decision", DECISION)
        self.assertEqual(other.list(), [])
        self.assertNotEqual(other.path, self.m.path)
        self.assertNotIn(self.ws, self.m.path.parents)
        with self.assertRaises(ValueError):
            MemoryStore(self.ws, base=self.ws / "mem")
        self.assertEqual(oct(self.m.path.stat().st_mode & 0o777), "0o600")

    def test_exact_recall_after_restart_in_new_process(self) -> None:
        m, _ = self.m.add("decision", DECISION, provenance="meeting")
        self.m.close()
        code = (f"import sys; sys.path.insert(0, {str(SRC)!r})\n"
                "from pathlib import Path\nfrom qce.memory import MemoryStore\n"
                f"s = MemoryStore(Path({str(self.ws)!r}), base=Path({str(self.base)!r}))\n"
                f"print(s.get({m.id}).content); print(s.search('PostgreSQL')[0].id)")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(out, [DECISION, str(m.id)])
        self.m = MemoryStore(self.ws, base=self.base)


class AgentMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.m, ws, _ = fresh()
        (ws / "README.md").write_text("# Project\n")
        self.ws = Workspace(ws, limits=Limits(max_iterations=5))
        self.m.add("decision", DECISION)

    def run_agent(self, script: list[Any], approver: Any = None) -> tuple[Any, FakeClient]:
        c = FakeClient(script)
        res = ReadOnlyAgent(c, self.ws, memory=self.m, memory_approver=approver).run("Which database?")  # type: ignore[arg-type]
        return res, c

    def test_memory_injected_with_provenance(self) -> None:
        _, c = self.run_agent([answer("PostgreSQL 16 (#1)")])
        system = c.calls[0][0]["content"]
        self.assertIn("PostgreSQL 16", system)
        self.assertIn("decision #1, user", system)

    def test_unknown_citation_triggers_one_nudge(self) -> None:
        res, c = self.run_agent([answer("PostgreSQL (#7)"), answer("I don't know about this choice (no memory).")])
        self.assertIn("#7, which does not exist", c.calls[1][-1]["content"])
        self.assertEqual(res.answer, "I don't know about this choice (no memory).")
        _, c2 = self.run_agent([answer("PostgreSQL 16 (#1)")])
        self.assertEqual(len(c2.calls), 1)  # valid citation: no nudge
        res3, _ = self.run_agent([answer("MySQL (#9)"), answer("MySQL (#9)")])  # persists after the nudge
        self.assertIn("⚠ Automatic check: #9 does not exist", res3.answer)

    def test_unknown_citation_warned_after_iteration_limit(self) -> None:
        loop = [call("read_file", path="README.md", max_lines=i + 1) for i in range(5)]  # never answers: iteration limit
        res, _ = self.run_agent(loop + [answer("MySQL (#9)")])
        self.assertEqual(res.stopped, "iteration_limit")
        self.assertIn("⚠ Automatic check: #9 does not exist", res.answer)

    def test_remember_intent_nudge(self) -> None:
        c = FakeClient([answer("Okay, noted."), call("remember", kind="preference", content="Tests use pytest"),
                        answer("Mémorisé.")])
        agent = ReadOnlyAgent(c, self.ws, memory=self.m, memory_approver=lambda k, t: (True, ""))  # type: ignore[arg-type]
        res = agent.run("Remember that we write tests with pytest.")
        self.assertIn("nothing was remembered", c.calls[1][-1]["content"])
        self.assertEqual((res.answer, self.m.search("pytest")[0].source), ("Mémorisé.", "agent"))
        c2 = FakeClient([answer("PostgreSQL 16 (#1)")])
        ReadOnlyAgent(c2, self.ws, memory=self.m, memory_approver=lambda k, t: (True, "")).run("Which database?")  # type: ignore[arg-type]
        self.assertEqual(len(c2.calls), 1)  # no request to remember: no nudge

    def test_memory_search_tool(self) -> None:
        res, c = self.run_agent([call("memory_search", query="database"), answer("ok")])
        self.assertEqual(res.events[0].decision, "allowed")
        self.assertIn("PostgreSQL 16", c.calls[1][-1]["content"])

    def test_remember_requires_approval(self) -> None:
        res, c = self.run_agent([call("remember", kind="preference", content="Use pytest"), answer("ok")])
        self.assertEqual(res.events[0].decision, "invalid")  # tool missing without an approver
        res, c = self.run_agent([call("remember", kind="preference", content="Use pytest"), answer("ok")],
                                approver=lambda k, t: (False, "not now"))
        self.assertEqual(res.events[0].decision, "denied")
        self.assertEqual(self.m.search("pytest"), [])
        res, c = self.run_agent([call("remember", kind="preference", content="Use pytest"), answer("ok")],
                                approver=lambda k, t: (True, ""))
        self.assertEqual(self.m.search("pytest")[0].source, "agent")
        self.assertIn("audit session", self.m.search("pytest")[0].provenance)

    def test_remember_secret_never_reaches_approver(self) -> None:
        asked: list[str] = []
        res, _ = self.run_agent([call("remember", kind="fact", content="password = Sup3rS3cret!"), answer("ok")],
                                approver=lambda k, t: (asked.append(t) or True, ""))
        self.assertEqual((res.events[0].decision, asked), ("denied", []))
        self.assertEqual(len(self.m.list()), 1)


class MemoryCLITests(unittest.TestCase):
    def test_cli_add_search_export_delete(self) -> None:
        from qce import cli
        from qce.memory import store as store_mod

        tmp = Path(tempfile.mkdtemp())
        ws = tmp / "p"
        ws.mkdir()
        with mock.patch.object(store_mod.MemoryStore.__init__, "__defaults__", (tmp / "db",)):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.main(["memory", "add", "--workspace", str(ws), "--kind", "decision", DECISION]), 0)
                self.assertEqual(cli.main(["memory", "search", "--workspace", str(ws), "PostgreSQL"]), 0)
                self.assertEqual(cli.main(["memory", "export", "--workspace", str(ws), "--format", "md"]), 0)
                self.assertEqual(cli.main(["memory", "delete", "--workspace", str(ws), "1", "--yes"]), 0)
                self.assertEqual(cli.main(["memory", "list", "--workspace", str(ws)]), 0)
            text = out.getvalue()
            self.assertEqual(text.count("PostgreSQL 16"), 4)  # add, search, export, line before deletion
            self.assertIn("Memory is empty.", text)
            with mock.patch("sys.stderr", new=io.StringIO()) as err:
                self.assertEqual(cli.main(["memory", "add", "--workspace", str(ws), "token = abcdef1234567890"]), 2)
            self.assertIn("secret", err.getvalue())


if __name__ == "__main__":
    unittest.main()
