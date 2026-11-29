import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from triviabank import light


class LightCheckTest(unittest.TestCase):
    def test_only_confident_agreement_survives(self):
        rows = [dict(question=f"Test question {i}?", answer="Alder",
                     wrong=["Birch", "Cedar", "Fir"], difficulty="easy") for i in range(4)]

        def reply(prompt, model):
            questions = json.loads(prompt.splitlines()[-1])
            self.assertTrue(all(len(q) == 6 for q in questions))
            answers = ["ABCD"[q[2:].index("Alder")] for q in questions]
            answers[1] = "ABCD"[("ABCD".index(answers[1]) + 1) % 4]
            return "\n".join(f"{i} {a} {certainty} {verdict} nature"
                             for i, (a, certainty, verdict) in enumerate(zip(
                                 answers, ["sure", "sure", "unsure", "sure"],
                                 ["keep", "keep", "keep", "drop"])))

        with tempfile.TemporaryDirectory() as tmp, patch.object(light, "CACHE", Path(tmp)), \
                patch.object(light, "model_reply", side_effect=reply) as call:
            got = light.check_group(rows, "checker")
            self.assertEqual([r["question"] for r in got], ["Test question 0?"])
            self.assertEqual(got, light.check_group(rows, "checker"))
            self.assertEqual(call.call_count, 1)
