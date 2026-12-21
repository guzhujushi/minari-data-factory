# private canary: dfcp-canary-e7da86e9383573faf3dd84d23757c505
"""Private behavioral tests derived from public rules, never exported publicly."""
import importlib
import json
import unittest
from pathlib import Path

CASES = json.loads((Path(__file__).with_name("hidden_cases.json")).read_text(encoding="utf-8"))["cases"]
TARGET = getattr(importlib.import_module('behavior_proto.profile'), 'join_type')


class CPHiddenTests(unittest.TestCase):
    def test_hidden_cases(self):
        for case in CASES:
            with self.subTest(case=case["id"]):
                self.assertEqual(TARGET(case["left"], case["right"]), case["expected"])


if __name__ == "__main__":
    unittest.main()
