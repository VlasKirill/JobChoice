import json
from collections import Counter
from pathlib import Path
from unittest import TestCase

from .engine import evaluate


class MatrixTests(TestCase):
    def test_balanced_coverage_and_role_profiles(self):
        root = Path(__file__).parent
        catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
        seen_roles = set()
        for filename in ("questions_data.json", "ai_questions.json"):
            bank = json.loads((root / filename).read_text(encoding="utf-8"))
            questions = bank["questions"]
            self.assertGreaterEqual(len(questions), 10)
            self.assertEqual(len({q["id"] for q in questions}), len(questions))
            coverage = Counter()
            for question in questions:
                choices = question["answers"]
                self.assertEqual(sum(not a["scores"] for a in choices), 1)
                roles = [role for a in choices for role, weight in a["scores"].items() if weight == 2]
                self.assertEqual(len(set(roles)), len(choices) - 1)
                coverage.update(roles)
            self.assertEqual(coverage, {role: 6 for role in bank["directions"]})
            neutral = [next(i for i, a in enumerate(q["answers"]) if not a["scores"]) for q in questions]
            self.assertEqual(evaluate(bank, neutral)[0], "explore")
            for role in coverage:
                choices = [next((i for i, a in enumerate(q["answers"]) if role in a["scores"]), skip)
                           for q, skip in zip(questions, neutral)]
                mode, leaders, evidence = evaluate(bank, choices)
                self.assertEqual((mode, leaders), ("winner", [role]))
                self.assertEqual(len(evidence[role]), 6)
            seen_roles.update(coverage)
        self.assertEqual(seen_roles, set(catalog["roles"]))

    def test_one_signal_and_close_results(self):
        bank = {"directions": {"a": "A", "b": "B"}, "questions": [
            {"answers": [{"text": r, "scores": {r: 2}} for r in ("a", "b")]}
            for _ in range(4)]}
        self.assertEqual(evaluate(bank, [0])[0], "explore")
        for choices in ([0, 1, 0], [0, 1, 0, 1]):
            self.assertEqual(evaluate(bank, choices)[:2], ("compare", ["a", "b"]))
