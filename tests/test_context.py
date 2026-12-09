"""Context control tests."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qce.lmstudio import ContextOverflowError, TokenEstimator, fit_messages  # noqa: E402


def msg(role: str, n_bytes: int) -> dict[str, str]:
    return {"role": role, "content": "a" * n_bytes}


class ContextTests(unittest.TestCase):
    def test_fits_untouched(self) -> None:
        msgs = [msg("system", 30), msg("user", 30)]
        r = fit_messages(msgs, 4096, 512, TokenEstimator())
        self.assertEqual(r.messages, msgs)
        self.assertEqual((r.dropped, r.max_tokens), (0, 512))

    def test_drops_oldest_keeps_system_and_last(self) -> None:
        msgs = [msg("system", 30)] + [msg(r, 3000) for r in ("user", "assistant") * 4] + [msg("user", 30)]
        r = fit_messages(msgs, 4096, 512, TokenEstimator())
        self.assertEqual(r.messages[0]["role"], "system")
        self.assertEqual(r.messages[-1], msgs[-1])
        self.assertEqual(r.messages[1]["role"], "user")  # never an orphan assistant message at the top
        self.assertGreater(r.dropped, 0)
        self.assertLessEqual(r.estimated_prompt_tokens + r.max_tokens, int(4096 * 0.95))

    def test_max_tokens_reduced(self) -> None:
        r = fit_messages([msg("user", 9000)], 4096, 2048, TokenEstimator())
        self.assertLess(r.max_tokens, 2048)
        self.assertGreaterEqual(r.max_tokens, 64)

    def test_overflow_raises(self) -> None:
        with self.assertRaises(ContextOverflowError):
            fit_messages([msg("system", 10), msg("user", 20000)], 4096, 512, TokenEstimator())

    def test_calibration_never_below_one(self) -> None:
        e = TokenEstimator()
        m = [msg("user", 300)]
        e.calibrate(m, 10)  # the server counts fewer: stay conservative
        self.assertEqual(e.factor, 1.0)
        e.calibrate(m, e.raw(m) * 2)  # the server counts more: align with it
        self.assertGreaterEqual(e.estimate(m), e.raw(m) * 2)
        e.calibrate(m, e.raw(m) * 50)  # outlier measurement: bounded factor
        self.assertEqual(e.factor, 3.0)

    def test_tools_counted(self) -> None:
        e = TokenEstimator()
        m = [msg("user", 30)]
        tools = [{"type": "function", "function": {"name": "get_time", "parameters": {"type": "object"}}}]
        self.assertGreater(e.raw(m, tools), e.raw(m) + 150)


if __name__ == "__main__":
    unittest.main()
