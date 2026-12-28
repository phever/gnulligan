import csv
import gzip
import os
import tempfile
import unittest
from unittest import mock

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
            self.assertEqual(names, sorted(NAMES))
            self.assertEqual((picks[0][3], list(picks[0][4]), picks[0][8]), ((1,), [0, 1], "2025-11-01"))
            names, games = ratings.read(game, ratings._parse_games, "deck_")
            _draft, colors, won, deck, copies, opening, drawn = games[0]
            self.assertEqual((names, colors, won), (sorted(NAMES), "RG", True))
            self.assertEqual((list(deck), list(copies)), ([0, 1, 2], [1, 1, 17]))
            self.assertEqual((list(opening), list(drawn)), ([0, 2], [1, 2]))

    def test_reads_old_files(self):
        # A tar archive, match win rates, counts like "1.0", cards out of order.
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "d.gz")
            with gzip.open(path, "wt", newline="") as f:
                f.write("d.csv" + "\0" * 507 + "user_match_win_rate_bucket,user_n_matches_bucket,draft_id,"
                        "draft_time,pack_number,pick_number,pick,pick_maindeck_rate,"
                        "pack_card_Rock,pack_card_Bear,pack_card_Bolt\n"
                        "0.62,100,a,2021-05-01 10:00:00,0,0,Bear,1.0,0.0,1.0,1.0\n" + "\0" * 512)
            names, picks = ratings.read(path, ratings._parse_picks, "pack_card_")
        self.assertEqual(names, ["Bear", "Bolt", "Rock"])
        self.assertEqual([(p[3], list(p[4]), p[6], p[7]) for p in picks], [((0,), [0, 1], 0.62, 100)])

    def test_first_pick_of_pack_one_is_made_up_for(self):
        # Bear goes first in packs 2 and 3; the data has no pack 1 first picks. Taken third once.
        row = lambda pack, pick: ("a", pack, pick, (0,), [0], (1.0,), 0.5, 100, "")
        weight, total = ratings._pick_order([row(1, 0), row(2, 0), row(0, 2)], 1, 1.5)["ata"][0]
        self.assertEqual(total / weight, (1.5 * 1 + 1.5 * 1 + 3) / 4)

    def test_wheel_skips_the_card_we_took(self):
        picks = [("a", 0, 1, (0,), [0, 1, 2], (1,), 0.5, 1, ""), ("a", 0, 9, (1,), [1], (1,), 0.5, 1, "")]
        wheel = ratings._wheel(picks, 3, 8, 15)
        self.assertEqual([w[1] for w in wheel], [[0, 0], [1, 1], [1, 0]])

    def test_preferred_card_is_stronger(self):
        strength = ratings._choice_strength([(0, [0, 1])] * 30 + [(1, [0, 1])] * 10, 2)
        self.assertAlmostEqual(strength[0] / (strength[0] + strength[1]), 0.75, delta=0.02)

    def test_two_cards_per_pick(self):
        pick = ("a", 0, 0, (0, 2), [0, 1, 2], (1, 1), 0.5, 1, "")
        self.assertEqual(list(ratings._choices(pick)), [(0, [0, 1, 2]), (2, [1, 2])])

    def test_events(self):
        for event, key in {
            "PremierDraft_TRK_20261110": ("TRK", "Premier"), "QuickDraft_FRA_20261001": ("FRA", "Premier"),
            "TradDraft_TRK_20261110": ("TRK", "Premier"), "PickTwoDraft_TRK_20261110": ("TRK", "PickTwo"),
            "CubeDraft_Powered_20261215": ("Powered Cube", "Premier"), "CubeDraft_Arena_20261215": None,
            "ArenaDirect_TRK_Play_Draft_20261225": ("Powered Cube", "Premier"),
            "Traditional_Ladder": None, None: None,
        }.items():
            self.assertEqual(ratings.dataset_of(event), key, event)

    def test_levels(self):
        self.assertEqual(ratings._band(0.58, 100), ratings.LEVELS.index(0.58))
        self.assertEqual(ratings._band(0.7, 10), 0)  # too few games to say
        self.assertEqual(ratings._add({"a": [1, 2]}, {"a": [3, 4], "b": 1}), {"a": [4, 6], "b": 1})


def rated():
    t = [1000, 600]
    card = lambda ata, strength: {
        "ata": ata, "alsa": ata, "picked": 9, "played": 1, "strength": strength,
        "wheel": [[100, 25]] * 7, "by_colors": {"RG": [500, 300]},
        **{k: t for k in ("gp", "oh", "gd", "gih", "gns")}}
    level = lambda bear: {
        "drafts": 1000, "games": 1, "top1": 0.5, "top3": 0.8,
        "weights": {"1.0": [1, 0, 0, 0], "2.0": [1, 1, -1.3, 0]},
        "cards": [card(5.0, bear), card(2.0, 0.1), card(1.0, 1.0), card(9.0, 0.0)],
        "decks": {"RG": t, "R": t},
        "shape": {"lands": {"16": t}, "rocks": {"1": t}, "creatures": {"9": [3, 1]}}}
    data = {"key": ["Powered Cube", "Premier"], "from": "", "to": "", "seats": 8, "per_pick": 1,
            "names": NAMES[:3] + ["Plains"], "alone": [0.0] * 4, "alsa": [5.0, 2.0, 1.0, 9.0],
            "together": [[], [0.01], [0.02, 0.03], [0, 0, 0]],
            "open": {c: [[0, 1, 0.1]] * 14 for c in "WUBRG"},
            "levels": {"0": level(0.05), "0.6": level(0.3)}}
    return ratings.Ratings(data, FakeDB())


class CardPageTest(unittest.TestCase):
    HEADER = "Name,Color,Rarity,# Seen,ALSA,# Picked,ATA,# GP,% GP,GP WR,# OH,OH WR,# GD,GD WR,# GIH,GIH WR,# GNS,GNS WR,IIH\n"

    def page(self, *names):
        return self.HEADER + "".join(
            '"%s",R,R,100,2.50,50,1.50,900,80.0%%,55.0%%,300,56.0%%,300,54.0%%,1000,58.0%%,300,50.0%%,8.0pp\n' % n for n in names)

    def test_fills_in_missing_cards_only(self):
        page = ratings.read_card_page(self.page("Bear", "Brand New"))
        r = ratings.Ratings(rated().data, FakeDB(), page)
        for least in (0.6, 0):
            r.set_level(least)
            rows = r.rows([6, 5], 2, 1, [2, 2, 5, 5])
            self.assertEqual((rows[6]["imported"], rows[6]["gih"]["wr"]), (False, 0.6))
            self.assertEqual((rows[5]["imported"], rows[5]["ata"], rows[5]["fit"], rows[5]["mates"]), (True, 1.5, None, []))
            self.assertAlmostEqual(rows[5]["gih"]["wr"], 0.58)
            self.assertIsNone(rows[5]["wheel"]["p"])
            self.assertGreater(rows[5]["strong"], 0)
        self.assertEqual(r.info["imported"]["cards"], 1)
        self.assertAlmostEqual(r.info["imported"]["gap"], 0.02)

    def test_time_period_replaces_numbers(self):
        page = ratings.read_card_page(self.page("Bear"))
        fill = ratings.read_card_page(self.page("Brand New"))
        r = ratings.Ratings(rated().data, FakeDB(), fill, page, "LAST_WEEK", {"LAST_WEEK": "2026-12-25"})
        for least in (0.6, 0):  # win rates count everyone, whatever the level
            r.set_level(least)
            rows = r.rows([6, 2, 5], 1, 1, [])
            self.assertAlmostEqual(rows[6]["gih"]["wr"], 0.58)
            self.assertEqual((rows[6]["ata"], rows[6]["wheel"]["p"]), (1.5, 0.25))
            self.assertEqual(rows[2]["ata"], 2.0)  # not on the period's page
            self.assertEqual(rows[5]["ata"], 1.5)  # only on the other page
        # Bear used to go at pick 5 and now goes at 1.5, so it is wanted more.
        before = rated().rows([6, 2], 1, 1, [])[6]["strong"]
        # (Three cards are too few to learn from: say strength falls with average pick.)
        with mock.patch.object(ratings, "_least_squares", return_value=[0, -1, 0, 0, 0]):
            r.set_level(0.6)
        self.assertGreater(r.rows([6, 2], 1, 1, [])[6]["strong"], before)
        self.assertTrue(r.info["shown"])

    def test_names_match_without_accents(self):
        self.assertEqual(ratings._norm("Troll of Khazad-dûm"), ratings._norm("Troll of Khazad-dum"))

    def test_empty_cells(self):
        row = "Odd,,C,5,9.00,1,8.00,3,,,0,,0,,0,,3,,\n"
        self.assertEqual(ratings.read_card_page(self.HEADER + row)["Odd"]["gih"], [0, 0])

    def test_refuses_other_files(self):
        with self.assertRaises(ValueError):
            ratings.read_card_page("a,b\n1,2\n")
        with self.assertRaises(ValueError):
            ratings.import_card_page(rated(), self.page("Bear", "X", "Y"), "LAST_WEEK")

    def test_imported_page_is_as_old_as_its_file(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ratings.paths, "data_dir", return_value=folder):
            r = rated()
            ratings.import_card_page(r, self.page("Bear"), "LAST_WEEK", 1_000_000)
            self.assertEqual(os.path.getmtime(ratings.page_path(r.key, "LAST_WEEK")), 1_000_000)


class DeckNumbersTest(unittest.TestCase):
    def test_colors_come_from_the_main_deck(self):
        # Three red and three green cards to play; the blue ones stay in the sideboard.
        deck = rated().deck([1, 1, 6, 2, 2, 2, 4, 4], [3, 5, 5, 5, 5])
        self.assertEqual(deck["main"], "RG")
        self.assertEqual(sorted(deck["cards"]), [1, 2, 3, 6])  # no numbers for basics and unknown cards
        self.assertEqual(deck["cards"][3]["in_colors"], {"games": 500, "wr": 0.6})
        self.assertEqual((deck["cards"][2]["ata"], deck["cards"][2]["gns"]["games"]), (2.0, 1000))
        self.assertIsNone(rated().deck([1, 1, 6], [])["cards"][1]["in_colors"])  # one color: no pair


class DraftViewTest(unittest.TestCase):
    def draft(self, **more):
        return {"event": "CubeDraft_Powered_20261215", "pack": [6, 2, 5], "pack_number": 1,
                "pick_number": 2, "picks": [], **more}

    def test_matches_by_name_and_skips_unknown_cards(self):
        view = rated().draft(self.draft())
        self.assertEqual(set(view["cards"]), {6, 2})  # another Bear printing; Brand New has no data
        self.assertAlmostEqual(sum(c["strong"] for c in view["cards"].values()), 1)
        self.assertGreater(view["cards"][6]["strong"], view["cards"][2]["strong"])
        self.assertEqual(view["cards"][6]["wheel"], {"passed": 100, "p": 0.25})
        self.assertIsNone(view["cards"][6]["fit"])

    def test_top_picks_lean_to_our_colors(self):
        r = rated()
        self.assertEqual([c["id"] for c in r.top([2, 6, 5], 2, 1, [])], [6, 2])  # Bear is stronger
        # With red and blue picks, green Bear is off-color and Bolt moves up.
        picks = [2, 2, 5, 5, 3]
        share = lambda picks: {c["id"]: c["strong"] for c in r.top([2, 6], 2, 1, picks)}
        self.assertGreater(share(picks)[2], share([])[2])
        self.assertEqual(r.rows([6], 2, 1, picks)[6]["off"], ["G"])

    def test_level_changes_the_ranking(self):
        r = rated()
        best = lambda: r.top([2, 6], 1, 1, [])[0]["id"]
        self.assertEqual((best(), r.info["level"]), (6, 0.6))
        r.set_level(0.55)  # no such level here: the nearest below
        self.assertEqual((best(), r.info["level"]), (2, 0.0))

    def test_no_wheel_against_bots(self):
        self.assertIsNone(rated().rows([6], 1, 2, [], bots=True)[6]["wheel"]["p"])

    def test_no_wheel_after_pick_seven(self):
        self.assertIsNone(rated().draft(self.draft(pick_number=8))["cards"][6]["wheel"]["p"])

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
