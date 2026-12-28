import unittest

from gnulligan import cards, stats

A, B, LAND, A_ALT = 1, 2, 3, 4  # A_ALT: another printing of A


class FakeDB(cards.CardDB):
    def __init__(self):
        self.cards = {
            A: {"id": A, "name": "A", "set": "", "rarity": "", "colors": "G", "mana": ["G"], "mv": 1,
                "types": ["Creature"], "land": False, "token": False},
            B: {"id": B, "name": "B", "set": "", "rarity": "", "colors": "R", "mana": ["R"], "mv": 1,
                "types": ["Instant"], "land": False, "token": False},
            A_ALT: {"id": A_ALT, "name": "A", "set": "ALT", "rarity": "", "colors": "G", "mana": ["G"], "mv": 1,
                    "types": ["Creature"], "land": False, "token": False},
            LAND: {"id": LAND, "name": "L", "set": "", "rarity": "", "colors": "", "mana": [], "mv": 0,
                   "types": ["Land"], "land": True, "token": False},
        }


def game(won, oh=(), drawn=(), played=(), hands=(), on_play=True, mulligans=0, opp=(B,)):
    return {
        "match_id": "m%d" % id(oh), "game_number": 1, "deck": {str(A): 2, str(LAND): 3},
        "deck_id": "d", "deck_name": "Deck", "event_id": "Ladder", "won": won,
        "opening_hand": list(oh), "drawn": [{"grp": g, "turn": t} for g, t in drawn],
        "played": [{"grp": g, "turn": t, "held": h} for g, t, h in played],
        "mull_hands": [{"hand": list(h), "kept": k} for h, k in hands],
        "on_play": on_play, "mulligans": mulligans, "opp_seen": [{"grp": g, "turn": 1} for g in opp],
        "turns": 10, "start": 100.0, "end": 400.0,
    }


class CardStatsTest(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.games = [
            # A in opening hand, played turn 2 after holding 1 turn; won.
            game(True, oh=[A, LAND], played=[(A, 2, 1)], hands=[([A, LAND], True)]),
            # A drawn turn 3, never played; lost. Mulliganed a hand with A first.
            game(False, oh=[LAND], drawn=[(A, 3)], hands=[([A, A], False), ([LAND], True)],
                 on_play=False, mulligans=1),
            # A never seen; won.
            game(True, oh=[LAND]),
            # A never seen; lost.
            game(False, oh=[LAND], on_play=False),
        ]

    def test_card_metrics(self):
        rows = {r["grp"]: r for r in stats.card_stats(self.games, self.db)}
        a = rows[A]
        self.assertEqual(a["gp"]["games"], 4)
        self.assertEqual(a["gp"]["wr"], 0.5)
        self.assertEqual((a["oh"]["games"], a["oh"]["wr"]), (1, 1.0))
        self.assertEqual((a["gd"]["games"], a["gd"]["wr"]), (1, 0.0))
        self.assertEqual((a["gih"]["games"], a["gih"]["wr"]), (2, 0.5))
        self.assertEqual((a["gns"]["games"], a["gns"]["wr"]), (2, 0.5))
        self.assertEqual(a["iwd"], 0.0)
        self.assertEqual((a["kept"], a["offered"]), (0.5, 2))  # one kept, one mulliganed
        self.assertEqual((a["played"]["games"], a["played"]["wr"]), (1, 1.0))
        self.assertEqual(a["avg_turn_played"], 2)
        self.assertEqual(a["avg_turns_held"], 1)
        self.assertEqual(a["copies"], 2)

    def test_record_splits(self):
        rec = stats.record(self.games, self.db)
        self.assertEqual(rec["total"], {"games": 4, "wins": 2, "losses": 2, "wr": 0.5})
        self.assertEqual(rec["play"]["wins"], 2)
        self.assertEqual(rec["draw"]["losses"], 2)
        self.assertEqual(rec["mulligans"]["1"]["games"], 1)
        self.assertEqual(rec["opp_colors"][0]["colors"], "R")
        self.assertEqual(rec["streak"], -1)
        self.assertEqual(rec["avg_minutes"], 5.0)

    def test_draws_are_neither_wins_nor_losses(self):
        rec = stats.record([game(None), game(True)], self.db)
        self.assertEqual(rec["total"], {"games": 2, "wins": 1, "losses": 0, "wr": 1.0})


def bo3(match_id, wins, main, side=None, boarded=None, start=0.0):
    """A best-of-three's games; games after the first use ``boarded`` as their deck."""
    side = side or {}
    return [{**game(won), "match_id": match_id, "game_number": i + 1, "best_of": 3, "start": start + i,
             "deck": {str(k): v for k, v in (main if i == 0 else boarded or main).items()},
             "registered": {"main": {str(k): v for k, v in main.items()},
                            "side": {str(k): v for k, v in side.items()}}}
            for i, won in enumerate(wins)]


class VersionTest(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()

    def saved(self, main, side=None):
        return {"deck_id": "d", "deck_name": "Deck", "format": "Standard", "time": 9.0,
                "main": {str(k): v for k, v in main.items()}, "side": {str(k): v for k, v in (side or {}).items()}}

    def test_edits_make_versions_and_sideboarding_does_not(self):
        games = (bo3("m1", [True, False, True], {A: 2, LAND: 3}, {B: 1}, {A: 1, B: 1, LAND: 3}, 1)
                 + bo3("m2", [False, False], {A: 3, LAND: 2}, {B: 1}, start=10)
                 + bo3("m3", [True, True], {A: 2, LAND: 3}, {B: 1}, start=20))
        versions = stats.deck_versions(games, None, self.db)
        self.assertEqual([(v["number"], len(v["games"]), v["current"]) for v in versions],
                         [(1, 5, True), (2, 2, False)], "going back to the old list is v1 again")

    def test_another_printing_is_the_same_version(self):
        games = bo3("m1", [True, True], {A: 2}) + bo3("m2", [True, True], {A: 1, A_ALT: 1}, start=10)
        self.assertEqual(len(stats.deck_versions(games, None, self.db)), 1)

    def test_saved_edit_shows_before_it_is_played(self):
        games = bo3("m1", [True, True], {A: 2})
        versions = stats.deck_versions(games, self.saved({A: 1, B: 1}), self.db)
        self.assertEqual([(v["number"], len(v["games"]), v["current"]) for v in versions],
                         [(1, 2, False), (2, 0, True)])
        self.assertEqual(stats.list_changes(versions[0]["main"], versions[1]["main"], self.db),
                         [{"name": "B", "n": 1}, {"name": "A", "n": -1}])

    def test_deck_page_splits_pre_and_postboard(self):
        games = bo3("m1", [True, False, False], {A: 2, LAND: 3}, {B: 1}, {A: 1, B: 1, LAND: 3})
        text = cards.ClientText()
        d = stats.deck_detail(games, "d", self.db, text, {}, {"m1": False})
        self.assertEqual((d["pre"]["wins"], d["pre"]["losses"]), (1, 0))
        self.assertEqual((d["post"]["wins"], d["post"]["losses"]), (0, 2))
        self.assertEqual((d["matches"]["wins"], d["matches"]["losses"]), (0, 1))
        self.assertEqual({c["grp"]: c["gp"]["games"] for c in d["cards"]["pre"]}, {A: 1, LAND: 1})
        self.assertEqual({c["grp"]: c["gp"]["games"] for c in d["cards"]["post"]}, {A: 2, B: 2, LAND: 2})
        self.assertEqual(d["boarding"], {A: {"in": 0, "out": 2}, B: {"in": 2, "out": 0}})

    def test_companion_is_listed_apart_and_makes_no_version(self):
        games = bo3("m1", [True], {A: 2}, {B: 1}) + bo3("m2", [True], {A: 2}, {B: 1}, start=10)
        saved = {**self.saved({A: 2}, {B: 1}), "companion": {str(B): 1}}
        d = stats.deck_detail(games, "d", self.db, cards.ClientText(), {"d": saved}, {})
        self.assertEqual(len(d["versions"]), 1)
        self.assertEqual({part: [(c["name"], c["n"]) for c in rows] for part, rows in d["list"].items()},
                         {"main": [("A", 2)], "side": [("B", 1)], "companion": [("B", 1)]})

    def test_unfinished_match_does_not_count(self):
        games = bo3("m1", [True], {A: 2}) + bo3("m2", [True, True], {A: 2}, start=10)
        self.assertEqual(stats.match_tally(games, {}).json()["games"], 1)

    def test_saved_deck_without_games(self):
        d = stats.deck_detail([], "d", self.db, cards.ClientText(), {"d": self.saved({A: 2})}, {})
        self.assertEqual((d["name"], len(d["versions"]), d["games"]), ("Deck", 1, []))

    def test_card_stats_join_printings(self):
        g = {**game(True, oh=[A_ALT]), "deck": {str(A): 1, str(A_ALT): 1}}
        rows = stats.card_stats([g], self.db)
        self.assertEqual([(r["name"], r["copies"], r["oh"]["games"]) for r in rows], [("A", 2, 1)])


class DailyTest(unittest.TestCase):
    def test_only_last_30_days(self):
        now = 1797850000.0
        games = [{"start": now - 40 * 86400, "won": True}, {"start": now - 86400, "won": False}]
        days = stats.daily(games, now=now)
        self.assertEqual(len(days), 1)
        self.assertEqual(days[0]["losses"], 1)


class DraftStatsTest(unittest.TestCase):
    def test_ata_alsa(self):
        db = FakeDB()
        picks = [
            {"draft_id": "d1", "event": "E", "pack_number": 1, "pick_number": 1, "picked": [A], "pack": [A, B], "time": 1},
            {"draft_id": "d1", "event": "E", "pack_number": 1, "pick_number": 2, "picked": [LAND], "pack": [B, LAND], "time": 2},
            {"draft_id": "d2", "event": "E", "pack_number": 1, "pick_number": 1, "picked": [B], "pack": [B], "time": 3},
        ]
        rows = {c["grp"]: c for c in stats.drafts(picks, db, cards.ClientText())["cards"]}
        self.assertEqual((rows[A]["ata"], rows[A]["alsa"]), (1, 1))
        self.assertEqual((rows[B]["ata"], rows[B]["taken"]), (1, 1))
        self.assertEqual(rows[B]["alsa"], 1.5)  # last seen pick 2 in d1, pick 1 in d2

    def test_replay_shows_what_wheeled(self):
        pick = lambda n, picked, pack: {"draft_id": "d1", "event": "E", "pack_number": 1, "time": n,
                                        "pick_number": n, "picked": [picked], "pack": pack}
        # Two copies of A: one is ours, the other wheels. B is taken by someone, LAND comes back.
        d = stats.draft_replay([pick(9, A, [A, LAND]), pick(1, A, [A, A, B, LAND]), pick(2, B, [B, LAND])],
                               FakeDB(), cards.ClientText())
        first, second, ninth = d["picks"]
        self.assertEqual([(c["card"]["id"], c["fate"], c["took_later"]) for c in first["cards"]],
                         [(A, "taken", False), (A, "wheeled", True), (B, "gone", False),
                          (LAND, "wheeled", False)])
        self.assertEqual([c["fate"] for c in second["cards"]], ["taken", None])  # pick 10 not seen
        self.assertEqual((ninth["first_seen"], [c["id"] for c in ninth["gone_since"]]), (1, [B]))


class CurrentDraftTest(unittest.TestCase):
    saved = {"old": {"format": "Draft", "time": 100}, "new": {"format": "Draft", "time": 200},
             "std": {"format": "Standard", "time": 300}}

    def played(self, deck, start):
        return {**game(True), "deck_id": deck, "start": start}

    def test_newest_draft_deck_before_its_first_game(self):
        self.assertEqual(stats.current_draft([self.played("old", 150)], self.saved, []), "new")

    def test_deck_played_last(self):
        self.assertEqual(stats.current_draft([self.played("old", 250)], self.saved, []), "old")

    def test_none_after_a_constructed_game(self):
        self.assertIsNone(stats.current_draft([self.played("std", 350)], self.saved, []))

    def test_none_while_the_next_deck_is_being_built(self):
        self.assertIsNone(stats.current_draft([self.played("new", 250)], self.saved, [{"time": 260}]))

    def test_none_without_drafts(self):
        self.assertIsNone(stats.current_draft([], {}, []))


class DraftDeckTest(unittest.TestCase):
    """Which draft a saved deck was built from, and whether a draft still wants its deck."""

    class DB(cards.CardDB):
        def __init__(self):
            self.cards = {}

        def name(self, grp):
            return "Island" if grp == 0 else "Card %d" % grp

    def draft(self, draft_id, time, grps, size=3):
        return [{"draft_id": draft_id, "event": "CubeDraft_X", "pack_number": 3, "pick_number": n + 1,
                 "picked": [g], "pack": list(range(size - n)), "time": time + n} for n, g in enumerate(grps)]

    def deck(self, time, grps, fmt="Draft"):
        return {"format": fmt, "time": time, "main": {"0": 17, **{str(g): 1 for g in grps}}}

    def test_each_deck_finds_its_draft(self):
        picks = self.draft("a", 100, [1, 2, 3]) + self.draft("b", 200, [4, 5, 6])
        saved = {"first": self.deck(150, [1, 2]), "second": self.deck(202, [4, 5, 6]),
                 "constructed": self.deck(300, [4, 5], "Standard"), "other": self.deck(300, [8, 9]),
                 "too early": self.deck(50, [1, 2])}
        self.assertEqual(stats.deck_drafts(saved, picks, self.DB()), {"first": "a", "second": "b"})
        # Saved again long after the next draft, an old deck stays with its own.
        self.assertEqual(stats.deck_drafts({"first": self.deck(9000, [1, 2, 3])}, picks, self.DB()), {"first": "a"})

    def test_all_picked(self):
        self.assertTrue(stats.all_picked(self.draft("a", 0, [1, 2, 3])))
        self.assertFalse(stats.all_picked(self.draft("a", 0, [1, 2])))  # a card is still to come
        unseen = self.draft("a", 0, [1, 2, 3])
        unseen[-1]["pack"] = []
        self.assertFalse(stats.all_picked(unseen))

    def test_building(self):
        db, picks = self.DB(), self.draft("a", 100, [1, 2, 3])
        building = lambda saved={}, games=(), over=None, picks=picks: stats.building_draft(
            picks, saved, games, db, over)
        self.assertEqual(building(), "a")
        self.assertIsNone(building({"d": self.deck(110, [1, 2, 3])}))
        self.assertIsNone(building(games=[{"event_id": "CubeDraft_X", "start": 500}]))
        self.assertEqual(building(games=[{"event_id": "Ladder", "start": 500}]), "a")
        self.assertIsNone(building(picks=picks[:2]))
        self.assertEqual(building(picks=picks[:2], over="a"), "a")  # the log lost the last pick
        self.assertIsNone(building(picks=picks + self.draft("b", 200, [4])))
        self.assertIsNone(building(picks=[]))

    def test_affinity_with_the_picks_before(self):
        db = FakeDB()
        db.cards[5] = {**db.cards[LAND], "id": 5, "name": "Saga", "finds": {
            "kinds": [["creature"]], "least": 0, "most": 1, "cost": False, "label": "0–1 cost creatures"}}
        pick = lambda n, picked, pack: {"draft_id": "d1", "event": "E", "pack_number": 1, "time": n,
                                        "pick_number": n, "picked": [picked], "pack": pack}
        d = stats.draft_replay([pick(1, A, [A, 5]), pick(2, 5, [5, B]), pick(3, A_ALT, [A_ALT, B])], db, cards.ClientText())
        shown = [[c["card"]["affinity"] for c in p["cards"]] for p in d["picks"]]
        saga = {"finds": "0–1 cost creatures", "have": [], "by": []}
        self.assertEqual(shown, [[None, saga], [{**saga, "have": ["A"]}, None],
                                 [{"finds": None, "have": [], "by": ["Saga"]}, None]])
        self.assertNotIn("affinity", db.cards[A])  # the card itself is shared by every view


if __name__ == "__main__":
    unittest.main()
