import json
import os
import tempfile
import unittest

from gnulligan import logfile, tracker
from tests.fakelog import (BATTLEFIELD, GRAVE1, HAND1, HAND2, LIB1, LIB2, STACK, FakeLog,
                           card, zones)

# Our deck: 2x Bear (1), 1x Bolt (2), 3x Forest (3); 6 cards keeps the fixture small.
BEAR, BOLT, FOREST = 1001, 1002, 1003
OPP_SPELL, OPP_LAND = 2001, 2002
SIDE = 1004  # one sideboard card
DECK = [BEAR, BEAR, BOLT, FOREST, FOREST, FOREST]
MATCH = "match-1"
INFO = {"matchID": MATCH, "gameNumber": 1, "superFormat": "SuperFormat_Constructed",
        "matchWinCondition": "MatchWinCondition_Best2of3"}


def game_log(mulligan=False, summarize=False, queue_draw=False, duplicate=False, undo=False):
    """One complete game: we are seat 1, on the play, and win on turn 3."""
    log = FakeLog()
    log.courses("Ladder", "deck-1", "Green Stuff")
    log.room(MATCH, "Ladder", "Opponent")
    log.connect(DECK, [SIDE])
    log.state(game_info={**INFO, "stage": "GameStage_Start"})
    # Opening deal: hand of 3 (ids 10-12), library of 3 (13-15).
    log.state(turn={"activePlayer": 1},
              zones=zones({HAND1: [10, 11, 12], LIB1: [13, 14, 15], HAND2: [50], LIB2: [51, 52]}),
              objects=[card(10, BEAR, 1, HAND1), card(11, BOLT, 1, HAND1), card(12, FOREST, 1, HAND1)],
              players=[{"systemSeatNumber": 1, "lifeTotal": 20}, {"systemSeatNumber": 2, "lifeTotal": 20}])
    log.mulligan_req()
    if mulligan:
        log.mulligan_resp(keep=False)
        # New hand: the old ids are deleted; Bear, Forest, Forest are dealt as 20-22.
        log.state(zones=zones({HAND1: [20, 21, 22], LIB1: [23, 24, 25]}),
                  objects=[card(20, BEAR, 1, HAND1), card(21, FOREST, 1, HAND1), card(22, FOREST, 1, HAND1)],
                  deleted=[10, 11, 12, 13, 14, 15])
        log.mulligan_req()
        hand = [20, 21, 22]
    else:
        hand = [10, 11, 12]
    log.mulligan_resp(keep=True)
    if duplicate:
        log.mulligan_req()  # Arena may repeat a request; it's not a decision
    forest, bear = hand[2], hand[0]
    # Turn 1 (ours): play the Forest.
    log.state(turn={"turnNumber": 1, "activePlayer": 1, "phase": "Phase_Beginning"})
    log.state(zones=zones({HAND1: [i for i in hand if i != forest], BATTLEFIELD: [100]}),
              objects=[card(100, FOREST if not mulligan else FOREST, 1, BATTLEFIELD)],
              annotations=log.zone_transfer(forest, 100, HAND1, BATTLEFIELD, "PlayLand"))
    # Turn 2 (theirs): they play a land and cast a spell.
    log.state(turn={"turnNumber": 2, "activePlayer": 2})
    log.state(zones=zones({HAND2: [], BATTLEFIELD: [100, 200]}),
              objects=[card(200, OPP_LAND, 2, BATTLEFIELD)],
              annotations=log.zone_transfer(50, 200, HAND2, BATTLEFIELD, "PlayLand"))
    log.state(objects=[card(201, OPP_SPELL, 2, STACK)],
              annotations=log.zone_transfer(51, 201, LIB2, STACK, "CastSpell"))
    # Turn 3 (ours): draw from the top of the library, cast the Bear held since turn 1.
    log.state(turn={"turnNumber": 3, "activePlayer": 1})
    top = 23 if mulligan else 13
    draw = dict(zones=zones({HAND1: [i for i in hand if i != forest] + [300], LIB1: [24, 25] if mulligan else [14, 15]}),
                objects=[card(300, BOLT if not mulligan else BOLT, 1, HAND1)],
                annotations=log.zone_transfer(top, 300, LIB1, HAND1, "Draw"))
    if summarize:
        log.summarized()  # Arena drops messages over 50 objects/annotations
    log.state(queued=queue_draw, **draw)
    if duplicate:
        log.state(gsid=log.gsid, **draw)  # the same state id again must not draw twice
    if undo:
        # Start casting the drawn Bolt, then take it back with Arena's Undo.
        kept = [i for i in hand if i != forest]
        before = log.gsid
        log.state(zones=zones({HAND1: kept, STACK: [302]}), objects=[card(302, BOLT, 1, STACK)],
                  annotations=log.zone_transfer(300, 302, HAND1, STACK, "CastSpell"))
        log.state(undo_to=before, zones=zones({HAND1: kept + [300], STACK: []}),
                  objects=[card(300, BOLT, 1, HAND1)])
    log.state(zones=zones({HAND1: [i for i in hand if i not in (forest, bear)] + [300], STACK: [301]}),
              objects=[card(301, BEAR, 1, STACK)],
              annotations=log.zone_transfer(bear, 301, HAND1, STACK, "CastSpell"))
    result = {"scope": "MatchScope_Game", "result": "ResultType_WinLoss", "winningTeamId": 1,
              "reason": "ResultReason_Concede"}
    log.state(game_info={**INFO, "stage": "GameStage_GameOver", "results": [result]})
    log.state(game_info={**INFO, "stage": "GameStage_GameOver", "results": [result]})
    log.room(MATCH, "Ladder", "Opponent", completed=[result])
    return log


def run(log):
    games = []
    t = tracker.Tracker(on_game=games.append)
    with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
        f.write(log.text())
    try:
        for entry in logfile.read_entries(f.name):
            t.process(entry)
    finally:
        os.unlink(f.name)
    return t, games


class TrackerTest(unittest.TestCase):
    def test_game_record(self):
        t, games = run(game_log())
        self.assertTrue(t.detailed_logs)
        self.assertEqual(len(games), 1, "a repeated game-over state must not record twice")
        g = games[0]
        self.assertEqual(g["event_id"], "Ladder")
        self.assertEqual(g["deck_name"], "Green Stuff")
        self.assertEqual(g["opponent"], "Opponent")
        self.assertIs(g["won"], True)
        self.assertEqual(g["reason"], "ResultReason_Concede")
        self.assertIs(g["on_play"], True)
        self.assertEqual(g["deck"], {str(BEAR): 2, str(BOLT): 1, str(FOREST): 3})
        self.assertEqual(sorted(g["opening_hand"]), sorted([BEAR, BOLT, FOREST]))
        self.assertEqual(g["mull_hands"], [{"hand": [BEAR, BOLT, FOREST], "kept": True}])
        self.assertEqual(g["mulligans"], 0)
        self.assertEqual(g["drawn"], [{"grp": BOLT, "turn": 2}])
        self.assertEqual(g["played"], [
            {"grp": FOREST, "turn": 1, "held": 0, "kind": "land"},
            {"grp": BEAR, "turn": 2, "held": 1, "kind": "spell"},
        ])
        self.assertEqual(g["opp_played"], [
            {"grp": OPP_LAND, "turn": 1, "kind": "land"},
            {"grp": OPP_SPELL, "turn": 1, "kind": "spell"},
        ])
        self.assertEqual({s["grp"] for s in g["opp_seen"]}, {OPP_LAND, OPP_SPELL})
        self.assertEqual(g["turns"], 3)

    def test_mulligan(self):
        _, games = run(game_log(mulligan=True))
        g = games[0]
        self.assertEqual(g["mulligans"], 1)
        self.assertEqual(g["mull_hands"], [
            {"hand": [BEAR, BOLT, FOREST], "kept": False},
            {"hand": [BEAR, FOREST, FOREST], "kept": True},
        ])
        self.assertEqual(sorted(g["opening_hand"]), sorted([BEAR, FOREST, FOREST]))

    def test_remaining_library_follows_new_ids(self):
        # Stop before the game ends and check the live deck counts.
        log = game_log(mulligan=True)
        log.lines = log.lines[: next(i for i, l in enumerate(log.lines) if "GameOver" in l) - 1]
        t, _ = run(log)
        remaining = t.game.remaining()
        # Out of the library: Bear (cast), Forest x2 (one played, one in hand), Bolt (drawn).
        # The first, mulliganed hand went back and must not count.
        self.assertEqual(remaining, {BEAR: 1, BOLT: 0, FOREST: 1})
        self.assertEqual(sum(remaining.values()), t.game.library_size(1))
        live = t.live()["game"]
        self.assertEqual(live["library"], 2)
        self.assertEqual(live["life"], {"me": 20, "opp": 20})
        self.assertEqual(live["format"], "Constructed")

    def test_queued_state_counts(self):
        _, games = run(game_log(queue_draw=True))
        self.assertEqual(games[0]["drawn"], [{"grp": BOLT, "turn": 2}])

    def test_duplicates_ignored(self):
        _, games = run(game_log(duplicate=True))
        g = games[0]
        self.assertEqual(g["drawn"], [{"grp": BOLT, "turn": 2}])
        self.assertEqual(len(g["mull_hands"]), 1)

    def test_undone_cast_is_not_a_play(self):
        _, games = run(game_log(undo=True))
        self.assertEqual(games[0]["played"], [
            {"grp": FOREST, "turn": 1, "held": 0, "kind": "land"},
            {"grp": BEAR, "turn": 2, "held": 1, "kind": "spell"},
        ])

    def test_summarized_message_does_not_break_tracking(self):
        _, games = run(game_log(summarize=True))
        self.assertIs(games[0]["won"], True)

    def test_result_from_match_room_when_game_over_missing(self):
        log = game_log()
        log.lines = [l for l in log.lines if "GameStage_GameOver" not in l]
        _, games = run(log)
        self.assertEqual(len(games), 1)
        self.assertIs(games[0]["won"], True)

    def test_connect_before_room_keeps_deck(self):
        # A second match whose ConnectResp arrives before its room "Playing" event.
        log = game_log()
        log.connect([BOLT, BOLT])
        log.room("match-2", "Ladder", "Second")
        log.state(game_info={"matchID": "match-2", "gameNumber": 1, "stage": "GameStage_Start"})
        t, _ = run(log)
        self.assertEqual(t.game.deck, {BOLT: 2})
        self.assertEqual(t.game.registered["main"], {BOLT: 2})
        self.assertEqual(t.game.seat, 1)


class MatchTest(unittest.TestCase):
    """Best-of-three: game 2 is played with a sideboarded deck."""

    def log(self):
        log = game_log()
        # game_log() ends with the match over; cut that so the match goes on.
        cut = next(i for i, l in enumerate(log.lines) if "MatchCompleted" in l) - 1
        del log.lines[cut:]
        log.submit_deck([BEAR, BEAR, SIDE, FOREST, FOREST, FOREST], [BOLT])
        g1 = {"scope": "MatchScope_Game", "result": "ResultType_WinLoss", "winningTeamId": 1}
        g2 = {**g1, "winningTeamId": 2, "reason": "ResultReason_Game"}
        info = {**INFO, "gameNumber": 2}
        log.state(game_info={**info, "stage": "GameStage_Start", "results": [g1]})
        log.state(turn={"turnNumber": 1, "activePlayer": 2},
                  zones=zones({HAND1: [410, 411], LIB1: [413]}),
                  objects=[card(410, SIDE, 1, HAND1), card(411, FOREST, 1, HAND1)])
        # Arena lists the results of every game so far, oldest first.
        log.state(game_info={**info, "stage": "GameStage_GameOver", "results": [g1, g2]})
        return log

    def test_each_game_gets_its_own_result(self):
        _, games = run(self.log())
        self.assertEqual([(g["game_number"], g["won"]) for g in games], [(1, True), (2, False)])

    def test_sideboarded_game_keeps_registered_deck(self):
        _, games = run(self.log())
        self.assertEqual(games[1]["deck"], {str(BEAR): 2, str(SIDE): 1, str(FOREST): 3})
        for g in games:
            self.assertEqual(g["registered"], {"main": {str(BEAR): 2, str(BOLT): 1, str(FOREST): 3},
                                               "side": {str(SIDE): 1}, "companion": {}})

    def test_companion_is_registered(self):
        log = self.log()
        log.lines = [l.replace('"sideboardCards": [%d]' % SIDE,
                               '"sideboardCards": [%d], "deckMessageFieldFour": %d' % (SIDE, SIDE))
                     for l in log.lines]
        t, games = run(log)
        for g in games:
            self.assertEqual(g["registered"]["side"], {str(SIDE): 1})
            self.assertEqual(g["registered"]["companion"], {str(SIDE): 1})


class DroppedTest(unittest.TestCase):
    """The connection fails during turn 3 of a game whose event record was 6-2."""

    def setUp(self):
        self.games, self.matches, self.replays = [], {}, []
        self.t = tracker.Tracker(on_game=self.games.append, on_match=self.matches.__setitem__,
                                 on_replay=lambda record, replay: self.replays.append(replay))
        whole = game_log()
        cut = next(i for i, l in enumerate(whole.lines) if "GameOver" in l) - 1
        self.first, self.rest = FakeLog(), whole.lines[cut:]
        self.first.courses("Ladder", "deck-1", "Green Stuff", CurrentWins=6, CurrentLosses=2)
        self.first.lines += whole.lines[4:cut]  # after the fixture's own course list
        self.heard = whole.ts / 1000 - 3  # the last message before the three left out

    def feed(self, log):
        splitter = logfile.EntrySplitter()
        for line in log.lines:
            entry = splitter.feed(line)
            if entry is not None:
                self.t.process(entry)
        self.t.process(splitter.flush())

    def after(self, **record):
        """Arena is started again: no match to go back to, and this event record."""
        self.t.new_session()
        log = FakeLog()
        log.active_matches()
        log.courses("Ladder", "deck-1", "Green Stuff", **record)
        self.feed(log)

    def test_lost_match_is_recorded(self):
        self.first.disconnect()
        self.feed(self.first)
        dropped = self.t.live()["dropped"]
        self.assertEqual((dropped["opponent"], dropped["turn"], dropped["at"], dropped["settled"]),
                         ("Opponent", 3, self.heard, False))
        self.assertIsNotNone(self.t.live()["game"], "the table stays up while Arena reconnects")
        self.assertEqual(self.games, [])

        self.t.new_session()
        self.assertFalse(self.t.live()["dropped"]["settled"], "Arena may still rejoin it after a restart")
        self.after(CurrentWins=6, CurrentLosses=3)
        (g,) = self.games
        self.assertEqual((g["won"], g["reason"], g["end"]), (False, "Disconnected", self.heard))
        self.assertEqual((g["opponent"], g["event_id"], g["deck_name"]), ("Opponent", "Ladder", "Green Stuff"))
        self.assertEqual(self.matches, {MATCH: False})
        self.assertEqual(len(self.replays), 1)
        live = self.t.live()
        self.assertEqual((live["dropped"]["settled"], live["dropped"]["won"], live["game"]), (True, False, None))
        self.after(CurrentWins=6, CurrentLosses=3)
        self.assertEqual(len(self.games), 1, "settled once")

    def test_arena_closed_without_a_disconnect(self):
        self.feed(self.first)
        self.after(CurrentWins=7, CurrentLosses=2)
        self.assertEqual((self.games[0]["won"], self.games[0]["reason"]), (True, "Disconnected"))

    def test_unknown_result_is_not_guessed(self):
        for record in ({"CurrentWins": 6, "CurrentLosses": 2}, {}, {"CurrentWins": 7, "CurrentLosses": 3}):
            self.setUp()
            self.feed(self.first)
            self.after(**record)
            self.assertEqual((len(self.games), self.games[0]["won"]), (1, None), record)
            self.assertEqual(self.matches, {})

    def test_arena_gives_up_without_a_restart(self):
        self.first.disconnect()
        self.first.active_matches()
        self.first.courses("Ladder", "deck-1", "Green Stuff", CurrentWins=6, CurrentLosses=3)
        self.feed(self.first)
        self.assertIs(self.games[0]["won"], False)
        self.assertIsNone(self.t.live()["game"])

    def test_reconnecting_carries_on(self):
        self.first.disconnect()
        self.feed(self.first)
        back = FakeLog()
        back.lines = self.rest
        self.feed(back)
        self.assertEqual([(g["won"], g["reason"]) for g in self.games], [(True, "ResultReason_Concede")])
        self.assertIsNone(self.t.live()["dropped"])

    def test_match_still_going_is_not_over(self):
        self.feed(self.first)
        self.t.new_session()
        log = FakeLog()
        log.active_matches([{"MatchId": MATCH}])
        log.courses("Ladder", "deck-1", "Green Stuff", CurrentWins=6, CurrentLosses=2)
        self.feed(log)
        self.assertEqual(self.games, [])
        self.assertFalse(self.t.live()["dropped"]["settled"])

    def test_dropped_again_while_rejoining(self):
        self.first.disconnect()
        self.feed(self.first)
        self.t.new_session()
        log = FakeLog()
        log.active_matches([{"MatchId": MATCH}])
        log.room(MATCH, "Ladder", "Opponent")
        log.disconnect()
        self.feed(log)
        self.after(CurrentWins=6, CurrentLosses=3)
        self.assertEqual([(g["won"], g["turns"], g["end"]) for g in self.games], [(False, 3, self.heard)])

    def test_rejoining_only_to_hear_the_result(self):
        self.first.disconnect()
        self.feed(self.first)
        self.t.new_session()
        log = FakeLog()
        log.lines = self.rest[-2:]  # just the room's final result
        self.feed(log)
        self.assertEqual([(g["won"], g["reason"]) for g in self.games], [(True, "ResultReason_Concede")])
        self.assertIsNone(self.t.live()["dropped"])

    def test_next_match_starts_before_the_result_is_known(self):
        self.first.disconnect()
        self.feed(self.first)
        log = FakeLog()
        log.ts = int(self.heard * 1000) + 60000
        log.room("match-2", "Ladder", "Second")
        log.connect(DECK)
        log.state(game_info={"matchID": "match-2", "gameNumber": 1, "stage": "GameStage_Start"})
        self.feed(log)
        self.assertEqual([(g["match_id"], g["won"], g["reason"]) for g in self.games], [(MATCH, None, "Disconnected")])
        live = self.t.live()
        self.assertEqual((live["dropped"], live["game"]["match_id"]), (None, "match-2"))

    def test_reconnecting_between_games(self):
        self.first.lines += [l for l in self.rest if "MatchCompleted" not in l]
        self.first.disconnect()
        self.feed(self.first)
        self.assertIsNotNone(self.t.live()["dropped"])
        back = FakeLog()
        back.gsid = 100
        back.state(game_info={**INFO, "stage": "GameStage_GameOver"})  # game 1 again
        self.feed(back)
        self.assertIsNone(self.t.live()["dropped"])
        self.assertEqual(len(self.games), 1)

    def test_older_log_read_later_says_nothing(self):
        # At start gnulligan reads the running session's archive before Player-prev.log.
        self.feed(self.first)
        self.t.new_session()
        log = FakeLog()
        log.active_matches(hour="1:00:00 AM")
        log.courses("Ladder", "deck-1", "Green Stuff", CurrentWins=6, CurrentLosses=3)
        self.feed(log)
        self.assertEqual(self.games, [])

    def test_disconnect_after_a_finished_match_is_normal(self):
        log = game_log()
        log.disconnect(old="MatchCompleted")
        self.feed(log)
        self.t.new_session()
        self.assertIsNone(self.t.live()["dropped"])

    def test_dropped_between_games(self):
        self.first.lines += [l for l in self.rest if "MatchCompleted" not in l]
        self.first.disconnect()
        self.feed(self.first)
        self.after(CurrentWins=6, CurrentLosses=3)
        self.assertEqual([g["won"] for g in self.games], [True], "game 1 keeps its own result")
        self.assertEqual(self.matches, {MATCH: False})


class SavedDeckTest(unittest.TestCase):
    def test_deck_builder_save(self):
        request = {"Summary": {"DeckId": "deck-1", "Name": "Green Stuff",
                               "Attributes": [{"name": "Format", "value": "Standard"}]},
                   "Deck": {"MainDeck": [{"cardId": BEAR, "quantity": 2}, {"cardId": BEAR, "quantity": 1}],
                            "Sideboard": [{"cardId": SIDE, "quantity": 1}],
                            "Companions": [{"cardId": SIDE, "quantity": 1}]}, "ActionType": "Updated"}
        log = FakeLog()
        log.lines.append("[UnityCrossThreadLogger]==> DeckUpsertDeckV3 %s\n"
                         % json.dumps({"id": "1", "request": json.dumps(request)}))
        decks = []
        t = tracker.Tracker(on_deck=decks.append)
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write(log.text())
        for entry in logfile.read_entries(f.name):
            t.process(entry)
        os.unlink(f.name)
        self.assertEqual(len(decks), 1)
        self.assertEqual((decks[0]["deck_name"], decks[0]["format"]), ("Green Stuff", "Standard"))
        self.assertEqual((decks[0]["main"], decks[0]["side"]), ({str(BEAR): 3}, {str(SIDE): 1}))
        self.assertEqual(decks[0]["companion"], {str(SIDE): 1})


class DraftTest(unittest.TestCase):
    def test_picks_with_pack_and_duplicates(self):
        log = FakeLog()
        req = '{\\"EventName\\":\\"CubeDraft_X_20260101\\"}'
        log.lines.append('[UnityCrossThreadLogger]==> EventJoin {"id":"1","request":"%s"}\n' % req)
        for _ in range(2):  # Arena sometimes logs a pack twice
            log.lines.append('[UnityCrossThreadLogger]Draft.Notify {"draftId":"d1","SelfPick":1,"SelfPack":1,"PackCards":"5,6,7"}\n')
        pick = '{\\"DraftId\\":\\"d1\\",\\"GrpIds\\":[6],\\"Pack\\":1,\\"Pick\\":1}'
        for _ in range(2):
            log.lines.append('[UnityCrossThreadLogger]==> EventPlayerDraftMakePick {"id":"2","request":"%s"}\n' % pick)
        picks = []
        t = tracker.Tracker(on_pick=picks.append)
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write(log.text())
        for entry in logfile.read_entries(f.name):
            t.process(entry)
        os.unlink(f.name)
        self.assertEqual(len(picks), 1)
        self.assertEqual(picks[0]["picked"], [6])
        self.assertEqual(picks[0]["pack"], [5, 6, 7])
        self.assertEqual(picks[0]["event"], "CubeDraft_X_20260101")

    def test_resent_card_of_the_last_pick_is_skipped(self):
        # A double click sends the last card again as the next pick, before the real one.
        log = FakeLog()
        pick = ('[UnityCrossThreadLogger]==> EventPlayerDraftMakePick {"id":"2","request":'
                '"{\\"DraftId\\":\\"d1\\",\\"GrpIds\\":[%d],\\"Pack\\":1,\\"Pick\\":%d}"}\n')
        show = ('[UnityCrossThreadLogger]Draft.Notify {"draftId":"d1","SelfPick":%d,"SelfPack":1,'
                '"PackCards":"%s"}\n')
        log.lines += [show % (1, "5,6,7"), pick % (6, 1), show % (2, "8,9"), pick % (6, 2), pick % (9, 2)]
        self.assertEqual([p["picked"] for p in run_picks(log)], [[6], [9]])


def bot_status(log, pack, pick, cards, minute=0):
    log.lines.append("[UnityCrossThreadLogger]12/21/2026 1:%02d:00 PM\n" % minute)
    log.lines.append("<== BotDraftDraftStatus(x)\n")
    log.lines.append(json.dumps({"EventName": "QuickDraft_X", "DraftStatus": "PickNext",
                                 "PackNumber": pack, "PickNumber": pick,
                                 "DraftPack": [str(c) for c in cards]}) + "\n")


def bot_pick(log, pack, pick, card):
    info = {"EventName": "QuickDraft_X", "PackNumber": pack, "PickNumber": pick, "CardIds": [str(card)]}
    log.lines.append("[UnityCrossThreadLogger]==> BotDraftDraftPick %s\n"
                     % json.dumps({"id": "1", "request": json.dumps({"PickInfo": info})}))


def run_picks(log):
    picks = []
    t = tracker.Tracker(on_pick=picks.append)
    with tempfile.NamedTemporaryFile("w", delete=False) as f:
        f.write(log.text())
    for entry in logfile.read_entries(f.name):
        t.process(entry)
    os.unlink(f.name)
    return picks


class BotDraftTest(unittest.TestCase):
    def numbered(self, base):
        log = FakeLog()
        bot_status(log, base, base, [5, 6, 7])
        bot_status(log, base, base, [5, 6, 7])  # a repeated status is the same pick
        bot_pick(log, base, base, 6)
        bot_pick(log, base, base, 6)  # and so is a repeated pick
        bot_status(log, base, base + 1, [8, 9])
        bot_pick(log, base, base + 1, 9)
        return run_picks(log)

    def test_numbering_from_zero_or_one(self):
        # Whichever way Arena counts, the first pick of a fresh draft is P1p1.
        for base in (0, 1):
            picks = self.numbered(base)
            self.assertEqual([(p["pack_number"], p["pick_number"], p["picked"]) for p in picks],
                             [(1, 1, [6]), (1, 2, [9])], "base %d" % base)
            self.assertEqual(picks[0]["pack"], [5, 6, 7])
            self.assertEqual(len({p["draft_id"] for p in picks}), 1)

    def test_second_draft_of_same_event_is_separate(self):
        log = FakeLog()
        for minute in (0, 30):
            bot_status(log, 0, 0, [5, 6, 7], minute)
            bot_pick(log, 0, 0, 6)
        picks = run_picks(log)
        self.assertEqual(len(picks), 2)
        self.assertNotEqual(picks[0]["draft_id"], picks[1]["draft_id"])


class FollowerTest(unittest.TestCase):
    def test_follow_and_rotation(self):
        d = tempfile.mkdtemp()
        cur, prev = os.path.join(d, "Player.log"), os.path.join(d, "Player-prev.log")
        with open(cur, "w") as f:
            f.write('[UnityCrossThreadLogger]A {"a":1}\n[UnityCrossThreadLogger]B {"b":1}\n')
        fol = logfile.Follower(cur, prev_path=prev)
        entries, restarted = fol.poll()
        self.assertEqual([e.header[24:25] for e in entries], ["A"])
        self.assertFalse(restarted)
        # The last entry is emitted once the file goes quiet.
        fol.last_data -= 10
        entries, _ = fol.poll()
        self.assertEqual([e.json() for e in entries], [{"b": 1}])
        # Arena writes more, then restarts: Player.log becomes Player-prev.log.
        with open(cur, "a") as f:
            f.write('[UnityCrossThreadLogger]C {"c":1}\n')
        os.rename(cur, prev)
        with open(cur, "w") as f:
            f.write('[UnityCrossThreadLogger]D {"d":1}\n')
        entries, restarted = fol.poll()
        self.assertTrue(restarted)
        self.assertEqual([e.json() for e in entries], [{"c": 1}])
        entries, _ = fol.poll()  # reads the new file; D waits for quiet
        self.assertEqual(entries, [])
        fol.last_data -= 10
        entries, _ = fol.poll()
        self.assertEqual([e.json() for e in entries], [{"d": 1}])

    def test_archived_session_log(self):
        # Arena's UTC_Log copies put a "[<ms>] " counter before each header line.
        d = tempfile.mkdtemp()
        path = os.path.join(d, "UTC_Log - 12-21-2026 05.36.20.log")
        with open(path, "w") as f:
            f.write('[0] DETAILED LOGS: ENABLED\n'
                    '[1471] [UnityCrossThreadLogger]A {"a":1}\n'
                    '[1490] [UnityCrossThreadLogger]12/21/2026 1:00:00 PM\n'
                    '<== EventGetCoursesV2(x)\n'
                    '{"Courses":[]}\n'
                    '[1493] [StartupProfiling] Startup.Total: 4153.7 ms\n')
        entries = list(logfile.read_entries(path))
        self.assertEqual([e.header for e in entries][:3], [
            "DETAILED LOGS: ENABLED", '[UnityCrossThreadLogger]A {"a":1}',
            "[UnityCrossThreadLogger]12/21/2026 1:00:00 PM"])
        self.assertEqual(entries[2].json(), {"Courses": []})

    def test_multibyte_split_across_reads(self):
        d = tempfile.mkdtemp()
        cur = os.path.join(d, "Player.log")
        data = '[UnityCrossThreadLogger]X {"name":"Jötun"}\n'.encode()
        cut = data.index("ö".encode()) + 1
        with open(cur, "wb") as f:
            f.write(data[:cut])
        fol = logfile.Follower(cur)
        fol.poll()
        with open(cur, "ab") as f:
            f.write(data[cut:])
        fol.poll()
        fol.last_data -= 10
        entries, _ = fol.poll()
        self.assertEqual(entries[0].json(), {"name": "Jötun"})


if __name__ == "__main__":
    unittest.main()
