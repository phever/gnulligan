import unittest

from gnulligan import cards, stats

A, B, LAND = 1, 2, 3


class FakeDB(cards.CardDB):
    def __init__(self):
        self.cards = {
            A: {"id": A, "name": "A", "set": "", "rarity": "", "colors": "G", "mana": ["G"], "mv": 1,
                "types": ["Creature"], "land": False, "token": False},
            B: {"id": B, "name": "B", "set": "", "rarity": "", "colors": "R", "mana": ["R"], "mv": 1,
                "types": ["Instant"], "land": False, "token": False},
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


if __name__ == "__main__":
    unittest.main()
