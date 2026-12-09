"""Recovery of tool calls written as text (LM Studio 0.4.30 + native Hermes template)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qce.lmstudio.textcalls import MAX_CALLS, extract_text_tool_calls  # noqa: E402

TOOLS = {"create_file", "run_command", "replace_lines"}


def names(calls: list) -> list[str]:
    return [c["function"]["name"] for c in calls]


class TextCallsTests(unittest.TestCase):
    def test_xml_wrapper(self) -> None:
        calls, rest = extract_text_tool_calls('<xml>\n {"name": "create_file", "arguments": {"path": "a.txt", "content": "hi"}}\n</xml>', TOOLS)
        self.assertEqual(names(calls), ["create_file"])
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"path": "a.txt", "content": "hi"})
        self.assertEqual(rest, "")

    def test_several_json_blocks_with_prose(self) -> None:
        text = ("Let's fix it:\n```json\n{\"name\": \"replace_lines\", \"arguments\": {\"path\": \"w.c\", \"start_line\": 5, "
                "\"end_line\": 6, \"text\": \"x\"}}\n```\nThen run the tests:\n```json\n{\"name\": \"run_command\", "
                "\"arguments\": {\"command\": \"make test\"}}\n```")
        calls, rest = extract_text_tool_calls(text, TOOLS)
        self.assertEqual(names(calls), ["replace_lines", "run_command"])
        self.assertIn("Let's fix it", rest)
        self.assertNotIn("```", rest)

    def test_tool_call_tag_and_string_arguments(self) -> None:
        text = '<tool_call>{"name": "run_command", "arguments": "{\\"command\\": \\"ls\\"}"}</tool_call>'
        calls, _ = extract_text_tool_calls(text, TOOLS)
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"command": "ls"})

    def test_raw_newlines_in_content(self) -> None:
        text = '{"name": "create_file", "arguments": {"path": "a.py", "content": "def f():\n    return 1\n"}}'
        calls, _ = extract_text_tool_calls(text, TOOLS)
        self.assertEqual(json.loads(calls[0]["function"]["arguments"])["content"], "def f():\n    return 1\n")

    def test_ignored(self) -> None:
        for text in ('{"name": "rm_everything", "arguments": {}}',                    # tool not exposed
                     '{"name": "create_file", "arguments": [1, 2]}',                   # arguments not an object
                     '{"name": "create_file", "arguments": {}, "extra": 1}',           # not the call shape
                     '{"name": "create_file", "arguments": {"path": "a"',             # truncated JSON
                     'const cfg = {"name": "x"}; // plain code', "no JSON at all"):
            calls, rest = extract_text_tool_calls(text, TOOLS)
            self.assertEqual(calls, [], text)
            self.assertEqual(rest, text)

    def test_limit(self) -> None:
        one = '{"name": "run_command", "arguments": {"command": "ls"}}\n'
        calls, _ = extract_text_tool_calls(one * (MAX_CALLS + 3), TOOLS)
        self.assertEqual(len(calls), MAX_CALLS)


if __name__ == "__main__":
    unittest.main()
