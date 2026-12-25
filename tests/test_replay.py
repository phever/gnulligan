import unittest

from gnulligan import logfile, tracker
from tests import test_tracker
from tests.fakelog import FakeLog
from tests.test_tracker import (BEAR, BOLT, FOREST, INFO, MATCH, OPP_SPELL, game_log, run)


def replay_of(log):
    """The saved replay of a log's first game."""
    saved = []
    t = tracker.Tracker(on_replay=lambda record, replay: saved.append(replay))
    feed(t, log)
    return saved[0]


def feed(t, log):
    splitter = logfile.EntrySplitter()
    for line in log.text().splitlines(keepends=True):
        entry = splitter.feed(line)
        if entry is not None:
            t.process(entry)
    t.process(splitter.flush())


def events(replay):
    return [e for f in replay["frames"] for e in f["log"]]


class ReplayTest(unittest.TestCase):
    def test_events_and_table(self):
        replay = replay_of(game_log())
        kinds = [(e["k"], e.get("w"), e.get("g")) for e in events(replay)]
        self.assertEqual(kinds, [
            ("keep", "me", None), ("PlayLand", "me", FOREST), ("PlayLand", "opp", 2002),
            ("CastSpell", "opp", OPP_SPELL), ("Draw", "me", BOLT), ("CastSpell", "me", BEAR),
            ("end", None, None)])
        first, last = replay["frames"][0], replay["frames"][-1]
        self.assertEqual([c["g"] for c in first["me"]["hand"]], [BEAR, BOLT, FOREST])
        self.assertEqual((first["opp"]["n"], first["opp"]["hand"]), (1, []), "their hand stays hidden")
        self.assertEqual([c["g"] for c in last["me"]["bf"]], [FOREST])
        self.assertEqual(last["me"]["lib"], 2)

    def test_undo_takes_frames_back(self):
        replay = replay_of(game_log(undo=True))
        casts = [e["g"] for e in events(replay) if e["k"] == "CastSpell" and e["w"] == "me"]
        self.assertEqual(casts, [BEAR])
        self.assertEqual(replay["rev"], 1, "a page following along must know to reload")

    def test_grows_while_the_game_is_played(self):
        log = game_log()
        log.lines = log.lines[: next(i for i, l in enumerate(log.lines) if "GameOver" in l) - 1]
        t, games = run(log)
        self.assertEqual(games, [])
        self.assertEqual(t.game.recorder.frames[-1]["log"][-1]["g"], BEAR)


class ReconnectTest(unittest.TestCase):
    """Arena restarts mid-game and rejoins."""

    def halves(self):
        whole = game_log()
        cut = next(i for i, l in enumerate(whole.lines) if '"turnNumber": 3' in l) - 1
        first, rejoin = FakeLog(), FakeLog()
        first.lines = whole.lines[:cut]
        # Rejoining repeats the match info along with the current state.
        rejoin.gsid = 100
        rejoin.room(MATCH, "Ladder", "Opponent")
        rejoin.connect([BEAR, BEAR, BOLT, FOREST, FOREST, FOREST])
        rejoin.state(game_info={**INFO, "stage": "GameStage_Play"}, turn={"turnNumber": 2, "activePlayer": 2})
        rejoin.lines += whole.lines[cut:]
        return first, rejoin

    def test_game_continues_with_its_opening(self):
        games = []
        t = tracker.Tracker(on_game=games.append)
        first, second = self.halves()
        feed(t, first)
        t.new_session()
        feed(t, second)
        self.assertEqual(len(games), 1)
        self.assertFalse(games[0]["partial"])
        self.assertEqual(sorted(games[0]["opening_hand"]), [BEAR, BOLT, FOREST])
        self.assertIs(games[0]["on_play"], True)

    def test_joined_midway_is_marked(self):
        games = []
        t = tracker.Tracker(on_game=games.append)
        feed(t, self.halves()[1])
        self.assertTrue(games[0]["partial"])
        self.assertEqual(games[0]["opening_hand"], [])
        self.assertIsNone(games[0]["on_play"])


class LiveTest(unittest.TestCase):
    def test_between_games(self):
        log = test_tracker.MatchTest().log()
        cut = next(i for i, l in enumerate(log.lines) if '"gameNumber": 2' in l) - 1
        log.lines = log.lines[:cut]
        t, _ = run(log)
        live = t.live()
        self.assertIsNone(live["game"])
        self.assertEqual((live["between"]["game_number"], live["between"]["score"]), (1, [True]))
        self.assertIn(OPP_SPELL, live["between"]["opp_seen"])
        self.assertEqual(live["between"]["format"], "Constructed")


if __name__ == "__main__":
    unittest.main()
