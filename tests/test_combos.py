import io
import json
import unittest

from gnulligan import combos


def variant(*names, status="OK", requires=(), commander=False, produces=("Infinite mana",)):
    return {"status": status, "requires": list(requires), "produces": [{"feature": {"name": p}} for p in produces],
            "uses": [{"card": {"name": n}, "quantity": 1, "mustBeCommander": commander} for n in names]}


class ExportTest(unittest.TestCase):
    def test_reads_the_export_one_by_one(self):
        # More than one chunk, so that a combo is cut in the middle.
        listed = [variant("Card %d" % i, "x" * 500) for i in range(400)]
        text = json.dumps({"timestamp": "", "variants": listed, "aliases": []})
        self.assertEqual(list(combos._variants(io.StringIO(text))), listed)

    def test_a_cut_off_download_is_an_error(self):
        text = json.dumps({"variants": [variant("A", "B")]})[:-20]
        with self.assertRaises(ValueError):
            list(combos._variants(io.StringIO(text)))

    def test_keeps_combos_that_need_only_our_cards(self):
        known = {"a", "b", "c", "d"}
        self.assertEqual(combos.pick([
            variant("B", "A // Back", produces=("Infinite scry", "Win the game")), variant("A", "Unknown"),
            variant("A", "C", status="E"), variant("A", "C", requires=[{}]), variant("A", "C", commander=True),
            variant("A", "B", "C", "D"), variant("A"),
        ], known), [[["a", "b"], "Win the game"]])


if __name__ == "__main__":
    unittest.main()
