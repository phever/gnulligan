import io
import json
import tarfile
import unittest
import urllib.error
from datetime import date
from unittest import mock

from gnulligan import archetypes

COLORS = """{"Lands": [{"Name": "Plains", "Color": "W"}, {"Name": "Island", "Color": "U"}, {"Name": "Vents", "Color": "UR"}],
 "NonLands": [{"Name": "Angel", "Color": "W"}, {"Name": "Counter", "Color": "U"}, {"Name": "Bolt", "Color": "R"},
              {"Name": "Pact // Deal", "Color": "WU"},]}"""


def archetype(name, *conditions, colored=False, variants=None):
    return {"Name": name, "IncludeColorInName": colored, "Variants": variants,
            "Conditions": [{"Type": kind, "Cards": list(cards)} for kind, *cards in conditions]}


def rules(*listed, fallbacks=(("Control", ["Counter", "Wrath", "Draw"]),), overrides='{"Lands": null, "NonLands": null}'):
    """What read_rules makes of an archive in MTGOFormatData's layout."""
    files = {"Formats/card_colors.json": COLORS, "Formats/Standard/color_overrides.json": overrides,
             "Formats/Modern/Archetypes/Other.json": "not read", "README.md": "not read"}
    for i, a in enumerate(listed):
        files["Formats/Standard/Archetypes/%d.json" % i] = json.dumps(a)
    for name, cards in fallbacks:
        files["Formats/Standard/Fallbacks/%s.json" % name] = json.dumps(
            {"Name": name, "IncludeColorInName": True, "CommonCards": cards})
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for path, text in files.items():
            info = tarfile.TarInfo("MTGOFormatData-HEAD/" + path)
            info.size = len(text.encode())
            tar.addfile(info, io.BytesIO(text.encode()))
    return archetypes.read_rules(out.getvalue())


def deck(*names, n=4):
    return dict.fromkeys(names, n)


class ClassifyTest(unittest.TestCase):
    def test_every_condition_must_hold(self):
        r = rules(archetype("Pact", ("InMainboard", "Pact"), ("OneorMoreInMainboard", "Angel", "Bolt"),
                            ("DoesNotContain", "Lizard"), ("InSideboard", "Duress")), fallbacks=[("Pile", ["x"])])
        main, side = deck("Pact // Deal", "Bolt"), deck("Duress")
        self.assertEqual(archetypes.classify(main, side, r), "Pact")
        self.assertIsNone(archetypes.classify(deck("Pact // Deal"), side, r))
        self.assertIsNone(archetypes.classify(main, {}, r))
        self.assertIsNone(archetypes.classify(main, deck("Duress", "Lizard"), r))
        self.assertIsNone(archetypes.classify({**main, **side}, {}, r))  # Duress is in the wrong part

    def test_two_or_more_counts_cards_not_copies(self):
        r = rules(archetype("Two", ("TwoOrMoreInMainOrSideboard", "A", "B", "C")), fallbacks=[("Pile", ["x"])])
        self.assertIsNone(archetypes.classify(deck("A"), {}, r))
        self.assertEqual(archetypes.classify(deck("A"), deck("C"), r), "Two")

    def test_fewest_conditions_win_and_variants_name_the_deck(self):
        r = rules(archetype("Narrow", ("InMainboard", "A"), ("InMainboard", "B")),
                  archetype("Wide", ("InMainboard", "A"), variants=[archetype("Wide Tokens", ("InMainboard", "T"))]))
        self.assertEqual(archetypes.classify(deck("A", "B"), {}, r), "Wide")
        self.assertEqual(archetypes.classify(deck("A", "T"), {}, r), "Wide Tokens")

    def test_colors_are_those_of_both_lands_and_spells(self):
        r = rules(archetype("SelfBounce", ("InMainboard", "Angel"), colored=True))
        self.assertEqual(archetypes.classify(deck("Angel", "Plains", "Vents"), {}, r), "Mono White Self Bounce")
        self.assertEqual(archetypes.classify(deck("Angel", "Plains", "Vents"), deck("Counter"), r), "Azorius Self Bounce")
        self.assertEqual(archetypes.classify(deck("Angel"), {}, r), "Self Bounce")
        r = rules(archetype("Fliers", ("InMainboard", "Angel"), colored=True),
                  overrides='{"Lands": [{"Name": "Vents", "Color": "W"}], "NonLands": null}')
        self.assertEqual(archetypes.classify(deck("Angel", "Vents"), {}, r), "Mono White Fliers")

    def test_names_with_their_colors_and_four_colors(self):
        r = rules(archetype("Azorius Fliers", ("InMainboard", "Angel"), colored=True),
                  overrides='{"Lands": [{"Name": "City", "Color": "WUBRG"}], "NonLands": [{"Name": "Gold", "Color": "BR"}]}')
        self.assertEqual(archetypes.classify(deck("Angel", "Counter", "City"), {}, r), "Azorius Fliers")
        self.assertEqual(archetypes.classify(deck("Counter", "Wrath", "Gold", "City", "Pact"), {}, r), "4c Control")

    def test_other_decks_go_to_the_most_similar_fallback(self):
        r = rules(archetype("Pact", ("InMainboard", "Pact")),
                  fallbacks=[("Control", ["Counter", "Wrath", "Draw"]), ("Aggro", ["Bolt", "Angel"])])
        self.assertEqual(archetypes.classify(deck("Counter", "Wrath", "Bolt", "Island"), {}, r), "Mono Blue Control")
        self.assertEqual(archetypes.classify(deck("Bolt", "Counter"), {}, r), "Aggro")  # a tie: the shorter list
        others = ["Card %d" % i for i in range(20)]
        self.assertIsNone(archetypes.classify({**deck(*others), "Bolt": 2}, {}, r))  # too little in common
        self.assertIsNone(archetypes.classify({}, {}, r))

    def test_unknown_conditions_are_an_error(self):
        # Better to keep last week's rules than to name decks by half of a rule.
        with self.assertRaises(AttributeError):
            rules(archetype("New", ("ThreeOrMoreInMainboard", "A")))


class Db:
    def name(self, grp):
        return {1: "Pact // Deal", 2: "Counter", 3: "Pact // Deal"}.get(grp, "#%d" % grp)


class GroupTest(unittest.TestCase):
    def test_standard_decks_by_archetype(self):
        def saved_deck(main, format="Standard"):
            return {"format": format, "main": main, "side": {}}

        def row(key, games, wins, losses):
            return {"key": key, "games": games, "wins": wins, "losses": losses}

        meta = {"rules": rules(archetype("Pact", ("InMainboard", "Pact"))), "counts": {"Pact": 5}, "decks": 200}
        saved = {"brew": saved_deck({"9": 4}), "pact": saved_deck({"1": 4}), "bo3": saved_deck({"3": 4}, "TraditionalStandard"),
                 "control": saved_deck({"2": 4}), "draft": saved_deck({"1": 1}, "Draft")}
        decks = [row("draft", 3, 3, 0), row("brew", 1, 0, 1), row("pact", 5, 3, 1), row("control", 0, 0, 0),
                 row("bo3", 4, 1, 3), row("unsaved", 2, 1, 1)]
        found = archetypes.group(decks, saved, Db(), meta)
        self.assertEqual([(g["name"], g["share"], g["decks"]) for g in found],
                         [("Pact", 0.025, ["pact", "bo3"]), ("Control", 0, ["control"]), (None, None, ["brew"])])
        self.assertEqual(found[0]["tally"], {"games": 9, "wins": 4, "losses": 4, "wr": 0.5})  # one was a draw
        self.assertIsNone(found[1]["tally"]["wr"])
        self.assertIsNone(archetypes.group(decks, saved, Db(), {**meta, "counts": {}, "decks": 0})[0]["share"])


class EventsTest(unittest.TestCase):
    def test_four_weeks_of_events_without_leagues(self):
        asked = []

        def get(url):
            asked.append(url)
            if "2027%2F01" in url:  # no events added yet this month
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO())
            names = ["04", "04/standard-challenge-32-a.json", "05/standard-challenge-32-b.json", "05/standard-league-c.json",
                     "05/modern-challenge-32-d.json", "31/standard-showcase-qualifier-e.json"]
            return io.StringIO(json.dumps({"tree": [{"path": name} for name in names]}))

        folder = "Tournaments/mtgo.com_limited_data/2026/12/"
        with mock.patch.object(archetypes, "_get", get):
            self.assertEqual(list(archetypes._events(date(2027, 1, 2))), [
                ("2026-12-05", folder + "05/standard-challenge-32-b.json"),
                ("2026-12-31", folder + "31/standard-showcase-qualifier-e.json")])
        self.assertEqual(len(asked), 2)

    def test_a_folder_that_is_gone_is_an_error(self):
        error = urllib.error.HTTPError("", 404, "Not Found", {}, io.BytesIO())
        self.addCleanup(error.close)
        with mock.patch.object(archetypes, "_get", side_effect=error), self.assertRaises(urllib.error.HTTPError):
            list(archetypes._events(date(2026, 12, 26)))

    def test_other_errors_are_not_taken_for_an_empty_month(self):
        error = urllib.error.HTTPError("", 403, "rate limit exceeded", {}, io.BytesIO())
        self.addCleanup(error.close)
        with mock.patch.object(archetypes, "_get", side_effect=error), self.assertRaises(urllib.error.HTTPError):
            list(archetypes._events(date(2026, 12, 26)))


if __name__ == "__main__":
    unittest.main()
