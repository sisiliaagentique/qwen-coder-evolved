"""Tests de l'étape 7 : mémoire persistante par workspace."""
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

DECISION = "Base de données retenue : PostgreSQL 16, choisie pour les transactions et le type JSONB (réunion du 10/11)."


def fresh() -> tuple[MemoryStore, Path, Path]:
    tmp = Path(tempfile.mkdtemp())
    ws = tmp / "projet"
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
        c, created3 = self.m.add("fact", DECISION)  # même texte, autre type : distinct
        self.assertTrue(created3)
        self.assertEqual(self.m.get(a.id).content, DECISION)
        self.assertEqual(self.m.get(a.id).provenance, "test")

    def test_validation(self) -> None:
        for kwargs in ({"kind": "autre", "content": "x"}, {"kind": "fact", "content": "  "},
                       {"kind": "fact", "content": "x" * 2001}, {"kind": "fact", "content": "x", "source": "inconnu"}):
            with self.assertRaises(MemError, msg=kwargs):
                self.m.add(**kwargs)

    def test_secrets_refused_and_logged_without_content(self) -> None:
        secrets = ["mot de passe = Sup3rS3cret!", "api_key: abcd1234efgh5678", "ghp_" + "a1B2" * 9,
                   "sk-ant-api03-" + "Zx9" * 10, "AKIAIOSFODNN7EXAMPLE", "4111 1111 1111 1111",
                   "-----BEGIN OPENSSH PRIVATE KEY-----", "postgres://admin:hunter22@db.local/app",
                   "Authorization: Bearer abcdefghijklmnop1234", "jeton " + "q7Xz9LmP2vR8sT4wY6bN3cK5" + "Hj"]
        for s in secrets:
            with self.assertRaises(SecretRefused, msg=s):
                self.m.add("fact", s)
        self.assertEqual(self.m.list(), [])
        log = json.dumps(self.m.log(100), ensure_ascii=False)
        self.assertIn("refus_secret", log)
        for s in secrets:
            self.assertNotIn(s, log)

    def test_no_false_positive_on_ordinary_facts(self) -> None:
        for s in ["Le serveur écoute sur le port 8080", "Version 2.14.0 de llama.cpp", "Commit 9781e78 validé",
                  "Empreinte sha256 7229d42af86ed5a1f32aa4007632c0860fd0f5cb65f100b259a47ab62665bc09",
                  "Indentation : 4 espaces, guillemets doubles", "Le mot de passe se change via la page /compte",
                  "UUID de test 123e4567-e89b-12d3-a456-426614174000"]:
            self.assertEqual(find_secrets(s), [], s)
            self.m.add("fact", s)

    def test_update(self) -> None:
        m, _ = self.m.add("task", "Écrire les tests de l'API")
        m2 = self.m.update(m.id, status="done", pinned=True, tags="api,tests")
        self.assertEqual((m2.status, m2.pinned, m2.tags), ("done", True, "api,tests"))
        self.assertEqual(self.m.update(m.id, content="Écrire les tests de l'API REST").content, "Écrire les tests de l'API REST")
        other, _ = self.m.add("task", "Autre tâche")
        with self.assertRaises(MemError):
            self.m.update(other.id, content="Écrire les tests de l'API REST")  # deviendrait un doublon
        with self.assertRaises(SecretRefused):
            self.m.update(m.id, content="token = abcdef123456789")

    def test_delete_leaves_no_trace(self) -> None:
        marker = "Canari_Mémoire_7f3a9 doit disparaître"
        m, _ = self.m.add("decision", marker)
        self.m.add("preference", "Garder ceci")
        self.assertIn(marker.encode(), self.m.path.read_bytes())
        self.m.delete(m.id)
        with self.assertRaises(MemError):
            self.m.get(m.id)
        self.assertEqual(self.m.search("Canari_Mémoire_7f3a9"), [])
        raw = self.m.path.read_bytes()
        self.assertNotIn(b"Canari", raw)
        self.assertNotIn(marker.encode(), raw)
        self.assertEqual(len(self.m.list()), 1)

    def test_clear_kind(self) -> None:
        self.m.add("task", "t1")
        self.m.add("task", "t2")
        self.m.add("decision", "d1")
        self.assertEqual(self.m.clear("task"), 2)
        self.assertEqual([x.kind for x in self.m.list()], ["decision"])

    def test_expiration(self) -> None:
        t, _ = self.m.add("task", "tâche à durée par défaut")
        p, _ = self.m.add("preference", "préférence permanente")
        self.assertIsNotNone(t.expires_at)  # 90 jours
        self.assertIsNone(p.expires_at)
        short, _ = self.m.add("fact", "souvenir éphémère", ttl_days=parse_ttl("12h"))
        self.m.db.execute("UPDATE memories SET expires_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (short.id,))
        self.m.db.commit()
        self.assertEqual(self.m.purge_expired(), 1)
        self.assertEqual({x.id for x in self.m.list()}, {t.id, p.id})
        self.assertIsNone(self.m.add("fact", "permanent", ttl_days=parse_ttl("never"))[0].expires_at)
        with self.assertRaises(MemError):
            parse_ttl("demain")

    def test_search_and_context_block(self) -> None:
        self.m.add("preference", "Toujours écrire les messages de commit en français")
        self.m.add("decision", DECISION)
        self.m.add("fact", "Le cache Redis expire après 10 minutes")
        self.assertEqual(self.m.search("redis")[0].content, "Le cache Redis expire après 10 minutes")
        self.assertEqual(self.m.search("postgres")[0].kind, "decision")
        block = self.m.context_block("cache redis")
        self.assertIn("commit en français", block)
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
        self.assertEqual(other.import_(data)[1], 1)  # réimport = doublon
        self.assertIn("PostgreSQL 16", self.m.export_markdown())

    def test_per_workspace_and_outside(self) -> None:
        other_ws = self.ws.parent / "autre"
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
        m, _ = self.m.add("decision", DECISION, provenance="réunion")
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
        (ws / "README.md").write_text("# Projet\n")
        self.ws = Workspace(ws, limits=Limits(max_iterations=5))
        self.m.add("decision", DECISION)

    def run_agent(self, script: list[Any], approver: Any = None) -> tuple[Any, FakeClient]:
        c = FakeClient(script)
        res = ReadOnlyAgent(c, self.ws, memory=self.m, memory_approver=approver).run("Quelle base de données ?")  # type: ignore[arg-type]
        return res, c

    def test_memory_injected_with_provenance(self) -> None:
        _, c = self.run_agent([answer("PostgreSQL 16 (#1)")])
        system = c.calls[0][0]["content"]
        self.assertIn("PostgreSQL 16", system)
        self.assertIn("decision #1, user", system)

    def test_unknown_citation_triggers_one_nudge(self) -> None:
        res, c = self.run_agent([answer("PostgreSQL (#7)"), answer("Je ne connais pas ce choix (aucun souvenir).")])
        self.assertIn("#7, qui n'existe", c.calls[1][-1]["content"])
        self.assertEqual(res.answer, "Je ne connais pas ce choix (aucun souvenir).")
        _, c2 = self.run_agent([answer("PostgreSQL 16 (#1)")])
        self.assertEqual(len(c2.calls), 1)  # citation valide : pas de relance
        res3, _ = self.run_agent([answer("MySQL (#9)"), answer("MySQL (#9)")])  # persiste après la relance
        self.assertIn("⚠ Vérification automatique : #9 n'existe pas", res3.answer)

    def test_remember_intent_nudge(self) -> None:
        c = FakeClient([answer("D'accord, c'est noté."), call("remember", kind="preference", content="Tests avec pytest"),
                        answer("Mémorisé.")])
        agent = ReadOnlyAgent(c, self.ws, memory=self.m, memory_approver=lambda k, t: (True, ""))  # type: ignore[arg-type]
        res = agent.run("Retiens que nous écrivons les tests avec pytest.")
        self.assertIn("rien n'a été mémorisé", c.calls[1][-1]["content"])
        self.assertEqual((res.answer, self.m.search("pytest")[0].source), ("Mémorisé.", "agent"))
        c2 = FakeClient([answer("PostgreSQL 16 (#1)")])
        ReadOnlyAgent(c2, self.ws, memory=self.m, memory_approver=lambda k, t: (True, "")).run("Quelle base ?")  # type: ignore[arg-type]
        self.assertEqual(len(c2.calls), 1)  # pas de demande de mémorisation : pas de relance

    def test_memory_search_tool(self) -> None:
        res, c = self.run_agent([call("memory_search", query="base de données"), answer("ok")])
        self.assertEqual(res.events[0].decision, "autorisé")
        self.assertIn("PostgreSQL 16", c.calls[1][-1]["content"])

    def test_remember_requires_approval(self) -> None:
        res, c = self.run_agent([call("remember", kind="preference", content="Utiliser pytest"), answer("ok")])
        self.assertEqual(res.events[0].decision, "invalide")  # outil absent sans validateur
        res, c = self.run_agent([call("remember", kind="preference", content="Utiliser pytest"), answer("ok")],
                                approver=lambda k, t: (False, "pas maintenant"))
        self.assertEqual(res.events[0].decision, "refusé")
        self.assertEqual(self.m.search("pytest"), [])
        res, c = self.run_agent([call("remember", kind="preference", content="Utiliser pytest"), answer("ok")],
                                approver=lambda k, t: (True, ""))
        self.assertEqual(self.m.search("pytest")[0].source, "agent")
        self.assertIn("session d'audit", self.m.search("pytest")[0].provenance)

    def test_remember_secret_never_reaches_approver(self) -> None:
        asked: list[str] = []
        res, _ = self.run_agent([call("remember", kind="fact", content="mot de passe = Sup3rS3cret!"), answer("ok")],
                                approver=lambda k, t: (asked.append(t) or True, ""))
        self.assertEqual((res.events[0].decision, asked), ("refusé", []))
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
            self.assertEqual(text.count("PostgreSQL 16"), 4)  # ajout, recherche, export, ligne avant suppression
            self.assertIn("Mémoire vide.", text)
            with mock.patch("sys.stderr", new=io.StringIO()) as err:
                self.assertEqual(cli.main(["memory", "add", "--workspace", str(ws), "token = abcdef1234567890"]), 2)
            self.assertIn("secret", err.getvalue())


if __name__ == "__main__":
    unittest.main()
