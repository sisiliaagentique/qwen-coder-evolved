"""Tests d'intégration contre le vrai LM Studio local.

Désactivés par défaut. Lancer avec : QCE_LIVE=1 python3 -m unittest tests.test_live -v
Prérequis : serveur LM Studio démarré, modèle abliterated chargé.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qce.config import ModelLock, Settings  # noqa: E402
from qce.lmstudio import ChatResult, LMStudioClient, StreamDelta  # noqa: E402
from qce.logging_setup import setup_logging  # noqa: E402

LIVE = os.environ.get("QCE_LIVE") == "1"


@unittest.skipUnless(LIVE, "QCE_LIVE=1 requis (LM Studio local)")
class LiveTests(unittest.TestCase):
    client: LMStudioClient

    @classmethod
    def setUpClass(cls) -> None:
        s = Settings.load()
        setup_logging(s.log_dir, s.log_level)
        cls.client = LMStudioClient(s, lock=ModelLock.load())

    @classmethod
    def tearDownClass(cls) -> None:
        for h in list(logging.getLogger("qce").handlers):
            h.close()
            logging.getLogger("qce").removeHandler(h)

    def test_01_endpoints(self) -> None:
        ep = self.client.detect_endpoints()
        self.assertTrue(ep.openai)
        self.assertIn(self.client.settings.model, ep.models)
        print(f"\n  endpoints: rest={ep.lmstudio_rest} anthropic={ep.anthropic}")

    def test_02_model_locked(self) -> None:
        info = self.client.verify_model()
        self.assertEqual(info.publisher, "nyan-ame")
        print(f"\n  modèle: {info}")

    def test_03_chat_deterministic(self) -> None:
        msgs = [{"role": "user", "content": "Réponds uniquement : OK"}]
        a = self.client.chat(msgs, temperature=0, seed=1, max_tokens=8)
        b = self.client.chat(msgs, temperature=0, seed=1, max_tokens=8)
        self.assertIn("OK", a.content)
        self.assertEqual(a.content, b.content)
        self.assertEqual(a.model, self.client.settings.model)
        self.assertGreater(a.usage.prompt_tokens, 0)

    def test_04_stream(self) -> None:
        events = list(self.client.chat_stream(
            [{"role": "user", "content": "Écris une fonction Python is_even(n). Code seulement."}],
            temperature=0, seed=1, max_tokens=120))
        final = events[-1]
        assert isinstance(final, ChatResult)
        deltas = [e for e in events if isinstance(e, StreamDelta)]
        self.assertGreater(len(deltas), 3)
        self.assertIn("def is_even", final.content)
        self.assertGreater(final.usage.completion_tokens, 0)
        print(f"\n  stream: {final.usage.completion_tokens} tok, ttft={final.time_to_first_token_s:.2f}s, "
              f"{final.tokens_per_second:.1f} tok/s")

    def test_05_tool_calls_structured(self) -> None:
        r = self.client.chat(
            [{"role": "user", "content": "Quelle heure est-il à Paris ? Utilise l'outil."}],
            temperature=0, seed=1, max_tokens=128,
            tools=[{"type": "function", "function": {
                "name": "get_time", "description": "Heure actuelle d'une ville",
                "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}])
        self.assertEqual(r.finish_reason, "tool_calls")
        self.assertEqual(r.tool_calls[0]["function"]["name"], "get_time")
        self.assertEqual(json.loads(r.tool_calls[0]["function"]["arguments"]).get("city"), "Paris")

    def test_06_long_history_trimmed_and_accepted(self) -> None:
        filler = "Voici du code de remplissage pour saturer le contexte. " * 60  # ~3,3 Ko par message
        history: list[dict[str, str]] = []
        for i in range(8):
            history += [{"role": "user", "content": f"Message {i}. {filler}"}, {"role": "assistant", "content": filler}]
        history.append({"role": "user", "content": "Réponds uniquement : OK"})
        r = self.client.chat(history, temperature=0, seed=1, max_tokens=8)
        self.assertGreater(r.dropped_messages, 0)
        self.assertLessEqual(r.usage.prompt_tokens + 8, self.client.context_length())
        print(f"\n  contexte: {r.dropped_messages} msgs retirés, prompt réel={r.usage.prompt_tokens} tok, "
              f"facteur estimateur={self.client.estimator.factor:.2f}")


if __name__ == "__main__":
    unittest.main()
