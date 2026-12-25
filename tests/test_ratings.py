import csv
import gzip
import os
import tempfile
import unittest

from gnulligan import cards, ratings

NAMES = ["Bear", "Bolt, Big", "Rock", "Plains"]


class FakeDB(cards.CardDB):
    def __init__(self):
        def card(grp, name, colors, types, **more):
            return {"id": grp, "name": name, "set": "", "rarity": "", "colors": colors, "mana": [],
                    "mv": 0, "types": types, "land": "Land" in types, "token": False, **more}
        self.cards = {1: card(1, "Bear", "G", ["Creature"]), 2: card(2, "Bolt, Big", "R", ["Instant"]),
                      3: card(3, "Rock", "", ["Artifact"], rock=True), 4: card(4, "Plains", "", ["Land"]),
                      5: card(5, "Brand New", "U", ["Creature"]),
                      6: card(6, "Bear", "G", ["Creature"])}  # another printing


def write(path, header, rows):
    with gzip.open(path, "wt", newline="") as f:
        csv.writer(f).writerows([header, *rows])


class RatingsTest(unittest.TestCase):
    def test_reads_public_files(self):
        with tempfile.TemporaryDirectory() as d:
            draft, game = os.path.join(d, "d.gz"), os.path.join(d, "g.gz")
            write(draft, ["draft_id", "draft_time", "pack_number", "pick_number", "pick",
                          "pick_maindeck_rate", *["pack_card_" + n for n in NAMES],
                          "user_n_games_bucket", "user_game_win_rate_bucket"],
                  [["a", "2025-11-01 10:00:00", 0, 1, "Bolt, Big", 1.0, 1, 1, 0, 0, 100, 0.62]])
            # The games file interleaves its per-card columns.
            write(game, ["draft_id", "main_colors", "won",
                         *[p + n for n in NAMES for p in ("deck_", "opening_hand_", "drawn_")]],
                  [["a", "RG", "True", 1, 1, 0, 1, 0, 1, 0, 0, 0, 17, 3, 2]])
            names, picks = ratings.read(draft, ratings._parse_picks, "pack_card_")
            self.assertEqual(names, NAMES)
            self.assertEqual((picks[0][3], list(picks[0][4]), picks[0][8]), (1, [0, 1], "2025-11-01"))
            names, games = ratings.read(game, ratings._parse_games, "deck_")
            _draft, colors, won, deck, copies, opening, drawn = games[0]
            self.assertEqual((names, colors, won), (NAMES, "RG", True))
            self.assertEqual((list(deck), list(copies)), ([0, 1, 3], [1, 1, 17]))
            self.assertEqual((list(opening), list(drawn)), ([0, 3], [1, 3]))

    def test_first_pick_of_pack_one_is_made_up_for(self):
        # Bear goes first in packs 2 and 3; the data has no pack 1 first picks. Taken third once.
        row = lambda pack, pick: ("a", pack, pick, 0, [0], 1.0, 0.5, 100, "")
        ata, *_ = ratings._pick_order([row(1, 0), row(2, 0), row(0, 2)], 1)[0]
        self.assertEqual(ata, (1.5 * 1 + 1.5 * 1 + 3) / 4)

    def test_wheel_skips_the_card_we_took(self):
        picks = [("a", 0, 1, 0, [0, 1, 2], 1, 0.5, 1, ""), ("a", 0, 9, 1, [1], 1, 0.5, 1, "")]
        wheel = ratings._wheel(picks, 3)
        self.assertEqual([w[1] for w in wheel], [[0, 0], [1, 1], [1, 0]])

    def test_preferred_card_is_stronger(self):
        pick = lambda taken: ("a", 0, 1, taken, [0, 1], 1, 0.6, 100, "")
        strength = ratings._choice_strength([pick(0)] * 30 + [pick(1)] * 10, 2)
        self.assertAlmostEqual(strength[0] / (strength[0] + strength[1]), 0.75, delta=0.02)


def rated():
    t = [1000, 600]
    card = lambda name, ata, strength: {
        "name": name, "ata": ata, "alsa": ata, "picked": 9, "seen": 9, "played": 1, "strength": strength,
        "wheel": [[100, 25]] * 7, "alone": 0.0, "by_colors": {"RG": [500, 300]},
        **{k: t for k in ("gp", "oh", "gd", "gih", "gns")}}
    data = {"from": "", "to": "", "drafts": 1, "games": 1, "strong_drafts": 1,
            "cards": [card("Bear", 5.0, 0.3), card("Bolt, Big", 2.0, 0.1), card("Rock", 1.0, 1.0),
                      card("Plains", 9.0, 0.0)],
            "together": [[], [0.01], [0.02, 0.03], [0, 0, 0]],
            "open": {c: [[0, 1, 0.1]] * 14 for c in "WUBRG"}, "decks": {"RG": t, "R": t},
            "shape": {"lands": {"16": t}, "rocks": {"1": t}, "creatures": {"9": [3, 1]}}}
    return ratings.Ratings(data, FakeDB())


class DraftViewTest(unittest.TestCase):
    def draft(self, **more):
        return {"event": "CubeDraft_Powered_20261215", "pack": [6, 2, 5], "pack_number": 1,
                "pick_number": 2, "picks": [], **more}

    def test_matches_by_name_and_skips_unknown_cards(self):
        view = rated().draft(self.draft())
        self.assertEqual(set(view["cards"]), {6, 2})  # another Bear printing; Brand New has no data
        self.assertAlmostEqual(view["cards"][6]["strong"], 0.75)
        self.assertEqual(view["cards"][6]["wheel"], {"passed": 100, "p": 0.25})
        self.assertIsNone(view["cards"][6]["fit"])

    def test_no_wheel_after_pick_seven(self):
        self.assertIsNone(rated().draft(self.draft(pick_number=8))["cards"][6]["wheel"]["p"])

    def test_other_events_have_no_ratings(self):
        self.assertIsNone(rated().draft(self.draft(event="PremierDraft_TRK_20261101")))
        self.assertIsNone(rated().draft(self.draft(event=None)))

    def test_compare_links_games_to_their_draft(self):
        pick = lambda draft, time, grp, n: {"draft_id": draft, "event": "CubeDraft_Powered_20261215",
                                            "time": time, "pack_number": 1, "pick_number": n, "picked": [grp]}
        game = lambda start, won: {"start": start, "won": won, "event_id": "CubeDraft_Powered_20261215",
                                   "opening_hand": [1], "drawn": []}
        out = rated().compare([pick("a", 100, 1, 1), pick("b", 300, 1, 9)],
                              [game(200, True), game(400, False), {**game(210, False), "event_id": "Ladder"}])
        early, late = out["groups"]["early"], out["groups"]["late"]
        self.assertEqual((early["picks"], early["games"], early["wins"]), (1, 1, 1))
        self.assertEqual((late["picks"], late["games"], late["wins"]), (1, 1, 0))
        self.assertEqual((out["cards"][0]["ahead"], early["usual"]), (0.0, 0.6))


if __name__ == "__main__":
    unittest.main()
