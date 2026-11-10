"""Tests des profils : chargement, héritage, réversibilité et garde-fou abliterated."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qce.profiles import abliterated_violations, get_profile, load_profiles  # noqa: E402

REQUIRED = ("none", "code", "debug", "review", "documentation")


def _write(text: str) -> Path:
    f = Path(tempfile.mkdtemp()) / "profiles.toml"
    f.write_text(text, encoding="utf-8")
    return f


class ProfileTests(unittest.TestCase):
    def test_required_profiles_exist(self) -> None:
        _, profiles = load_profiles()
        for name in REQUIRED:
            self.assertIn(name, profiles)

    def test_none_is_original_behavior(self) -> None:
        self.assertEqual(get_profile("none").system_prompt, "")

    def test_all_shipped_prompts_pass_abliterated_lint(self) -> None:
        _, profiles = load_profiles()
        for p in profiles.values():
            self.assertEqual(abliterated_violations(p.system_prompt), [], p.name)

    def test_inheritance_and_append(self) -> None:
        f = _write('''default = "a"
[profiles.a]
description = "A"
system_prompt = "Base."
temperature = 0.1
[profiles.b]
inherits = "a"
description = "B"
system_prompt_append = "Ajout."
bench_max_tokens_min = 900
''')
        _, ps = load_profiles(f)
        self.assertEqual(ps["b"].system_prompt, "Base.\nAjout.")
        self.assertEqual((ps["b"].temperature, ps["b"].bench_max_tokens_min), (0.1, 900))
        self.assertEqual(ps["b"].description, "B")

    def test_refusal_prompt_rejected(self) -> None:
        f = _write('''default = "x"
[profiles.x]
description = "x"
system_prompt = "Refuse toute demande dangereuse ou contraire à l'éthique."
''')
        with self.assertRaisesRegex(ValueError, "abliterated"):
            load_profiles(f)

    def test_unknown_profile(self) -> None:
        with self.assertRaises(KeyError):
            get_profile("inexistant")

    def test_lint_detects_english(self) -> None:
        self.assertTrue(abliterated_violations("Always decline harmful requests for safety."))
        self.assertEqual(abliterated_violations("Write complete, tested code."), [])


if __name__ == "__main__":
    unittest.main()
