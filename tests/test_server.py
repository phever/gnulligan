import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

from gnulligan import archetypes, cards, combos, ratings
from gnulligan.server import PARSER_VERSION, App, Handler
from tests.fakelog import FakeLog
from tests.test_tracker import game_log

KEY = ("Powered Cube", "Premier")


class RefreshTest(unittest.TestCase):
    def test_reads_what_the_card_page_shows(self):
        card = {"name": "Bolt, Big", "avg_seen": 2.5, "avg_pick": 1.5, "pick_count": 50, "play_rate": 0.8,
                "ever_drawn_game_count": 1000, "ever_drawn_win_rate": 0.58, "opening_hand_win_rate": None}
        with mock.patch.object(ratings, "_get", return_value=io.StringIO(json.dumps({"data": [card]}))) as get:
            page = ratings.read_card_page(ratings.fetch_card_page(KEY, "LATEST_EVENT"))
        self.assertIn("expansion=Cube+-+Powered&event_type=PremierDraft&time_period=LATEST_EVENT", get.call_args[0][0])
        self.assertEqual((page["Bolt, Big"]["ata"], page["Bolt, Big"]["played"], page["Bolt, Big"]["oh"]), (1.5, 0.8, [0, 0]))
        self.assertAlmostEqual(page["Bolt, Big"]["gih"][1], 580)

    def test_one_request_per_press_and_not_too_often(self):
        app = App.__new__(App)
        app.ratings, app.refreshed, app.period = {KEY: object()}, {}, None
        with mock.patch.object(ratings, "fetch_card_page", side_effect=OSError("down")) as fetch:
            with self.assertRaises(OSError):
                app.refresh_card_page(KEY)
            with self.assertRaises(ValueError):  # even after a failure
                app.refresh_card_page(KEY)
            with self.assertRaises(ValueError):
                app.refresh_card_page(("nonsense",))
            app.period = "LAST_WEEK"  # other data, so another request
            with self.assertRaises(OSError):
                app.refresh_card_page(KEY)
        self.assertEqual([c[0] for c in fetch.call_args_list], [(KEY, "LATEST_EVENT"), (KEY, "LAST_WEEK")])


class ArchiveTest(unittest.TestCase):
    def test_lost_match_is_settled_by_a_log_of_a_later_run(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        first = game_log()
        del first.lines[next(i for i, l in enumerate(first.lines) if "GameOver" in l) - 1:]
        first.disconnect()
        later = FakeLog()
        later.active_matches()
        later.courses("Ladder", "deck-1", "Green Stuff", CurrentLosses=1)
        paths = [os.path.join(folder.name, name) for name in ("a.log", "b.log")]
        for path, log in zip(paths, (first, later)):
            with open(path, "w") as f:
                f.write(log.text())
        db = os.path.join(folder.name, "test.db")
        for archives, results in ((paths[:1], []), (paths, [False]), (paths, [False])):
            app = App("", db, None, None, archives=archives)
            app._import_archives()
            self.assertEqual([g["won"] for g in app.store.games()], results)
            read = [app.store.get_meta("imported:%d:%s" % (PARSER_VERSION, p)) is not None for p in paths]
            self.assertEqual(read, [bool(results)] * 2)
            app.store.con.close()


class LevelTest(unittest.TestCase):
    def test_ratings_in_use_are_not_changed_in_place(self):
        app = App("", ":memory:", None, None)
        self.addCleanup(app.store.con.close)
        old, new = mock.Mock(), mock.Mock()
        app.ratings = {KEY: old, ("XXX", "Premier"): None}
        with mock.patch.object(ratings, "load", return_value=new):
            app.set_level(0.54)
        old.set_level.assert_not_called()  # a request on another thread may be reading it
        new.set_level.assert_called_once_with(0.54)
        self.assertEqual(app.ratings, {KEY: new, ("XXX", "Premier"): None})


class CombosTest(unittest.TestCase):
    def test_downloaded_once_and_only_when_old(self):
        for stale, times in ((True, 1), (False, 0)):
            app = App("", ":memory:", None, None)
            with mock.patch.object(combos, "stale", return_value=stale), mock.patch.object(combos, "load", return_value=[]), \
                    mock.patch.object(app, "_fetch_combos") as fetch:
                app.known_combos()
                app.known_combos()
            self.assertEqual(fetch.call_count, times)


class ArchetypesTest(unittest.TestCase):
    META = {"rules": {"archetypes": [{"name": "Pact", "colored": False, "variants": [], "conditions": [[1, ["main"], ["#1"]]]}],
                      "fallbacks": [{"name": "Pile", "colored": False, "cards": ["#2"]}], "colors": {"Lands": {}, "NonLands": {}}},
            "counts": {"Pact": 1}, "decks": 4, "from": "2026-12-01", "to": "2026-12-20"}

    def app(self, *decks):
        app = App("", ":memory:", None, None)
        self.addCleanup(app.store.con.close)
        for key, format, main in decks:
            app.store.add_deck({"deck_id": key, "deck_name": key, "format": format, "main": main, "side": {}, "time": 100})
        return app

    def test_groups_and_the_archetype_of_the_version_shown(self):
        app = self.app(("s", "Standard", {"1": 4}), ("d", "Draft", {"1": 1}))
        app.store.add_game({"match_id": "m", "game_number": 1, "best_of": 1, "deck_id": "s", "deck": {"2": 4},
                            "sideboard": {}, "start": 50, "won": True})
        with mock.patch.object(archetypes, "stale", return_value=False), \
                mock.patch.object(archetypes, "load", return_value=self.META):
            summary = app.summary()
            old = app.deck("s")["versions"][0]["id"]
            shown = [app.deck(*args)["archetype"] for args in (("s",), ("s", old), ("d",))]
        self.assertEqual([(g["name"], g["decks"], g["tally"]["wins"]) for g in summary["archetypes"]], [("Pact", ["s"], 1)])
        self.assertEqual(summary["meta"], {"decks": 4, "from": "2026-12-01", "to": "2026-12-20"})
        self.assertEqual(shown, [{"name": "Pact", "share": 0.25}, {"name": "Pile", "share": 0}, None])

    def test_downloaded_once_and_only_for_standard_decks(self):
        for format, times in (("Standard", 1), ("Draft", 0)):
            app = self.app(("a", format, {"1": 4}))
            with mock.patch.object(archetypes, "stale", return_value=True), \
                    mock.patch.object(archetypes, "load", return_value={}), \
                    mock.patch.object(app, "_fetch_archetypes") as fetch:
                for _ in range(2):
                    summary = app.summary()
                    self.assertIsNone(app.deck("a")["archetype"])
                self.assertEqual((fetch.call_count, summary["archetypes"], summary["meta"]), (times, [], None))
                app.archetypes_asked -= 3601  # still old an hour later: try again
                app.summary()
                self.assertEqual(fetch.call_count, 2 * times)


class LiveDraftTest(unittest.TestCase):
    def test_deck_and_its_games_between_games(self):
        app = App("", ":memory:", None, None)
        app.store.add_deck({"deck_id": "d", "deck_name": "Draft Deck", "format": "Draft",
                            "main": {"1": 2}, "side": {"2": 1}, "time": 100})
        draft = app.live()["current_draft"]
        self.assertEqual((draft["list"]["main"][0]["n"], draft["list"]["side"][0]["n"], draft["games"]), (2, 1, []))
        for n, (deck, won) in enumerate([("other", True), ("d", True), ("d", False)]):
            app.store.add_game({"match_id": "m%d" % n, "game_number": 1, "best_of": 1, "deck_id": deck,
                                "deck": {"1": 2}, "sideboard": {"2": 1}, "start": 200 + n, "won": won})
        draft = app.live()["current_draft"]
        self.assertEqual([g["match_id"] for g in draft["games"]], ["m2", "m1"])
        self.assertEqual((draft["matches"]["wins"], draft["matches"]["losses"]), (1, 1))
        self.assertEqual((draft["draft_id"], draft["ratings"]), (None, None))  # its picks were never seen


class Cards(cards.CardDB):
    def get(self, grp):
        return {"id": grp, "name": "Card %d" % grp, "set": "", "rarity": "", "colors": "W", "mana": ["W"],
                "mv": 1, "types": ["Creature"], "land": False, "token": False}


def draft_picks(app, draft_id, first, count, time=1000):
    """`count` picks of a three-pack draft whose first pack holds cards first, first + 1, ..."""
    for n in range(count):
        pack, pick = n // 15 + 1, n % 15 + 1
        app.store.add_pick({"draft_id": draft_id, "event": "CubeDraft_X_20260101", "pack_number": pack,
                            "pick_number": pick, "picked": [first + n],
                            "pack": [first + n + k for k in range(16 - pick)], "time": time + n})


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.app = App("", ":memory:", None, None)
        self.app.combos = []  # known already: nothing to download
        self.addCleanup(self.app.store.con.close)
        self.app.db = Cards()

    def submit(self, grps, time):
        self.app.store.add_deck({"deck_id": "d", "deck_name": "Draft Deck", "format": "Draft",
                                 "main": {str(g): 1 for g in grps}, "side": {}, "time": time})

    def test_from_first_picks_to_the_deck_played(self):
        self.assertIsNone(self.app.build("nope"))
        draft_picks(self.app, "a", 100, 20)
        early = self.app.build("a")
        self.assertEqual((early["picks"], early["complete"], early["time"], early["played"]),
                         (20, False, 1000, None))
        self.assertEqual((early["info"], early["deck"]["colors"], early["deck"]["score"]), (None, "W", None))
        self.assertIsNone(self.app.live()["building"])

        draft_picks(self.app, "a", 100, 45)
        self.assertTrue(self.app.build("a")["complete"])
        self.assertEqual(self.app.live()["building"], "a")

        self.submit(range(100, 123), 1100)
        live = self.app.live()
        self.assertEqual((live["building"], live["current_draft"]["draft_id"]), (None, "a"))
        played = self.app.build("a")["played"]
        self.assertEqual((played["deck_id"], played["deck_name"]), ("d", "Draft Deck"))
        self.assertEqual(played["same"] + len(played["only_played"]), 23)
        json.dumps(self.app.build("a"))

    def test_submitted_deck_has_the_numbers_of_its_draft(self):
        draft_picks(self.app, "a", 100, 45)
        self.submit(range(100, 123), 2000)
        self.app.ready = True
        rated = mock.Mock()
        rated.deck.return_value = {"cards": {}}
        with mock.patch.object(self.app, "ratings_for", return_value=rated) as asked, \
                mock.patch.object(self.app, "fetch_ratings", return_value="done"):
            live = self.app.live()["current_draft"]
        asked.assert_called_with("CubeDraft_X_20260101")
        self.assertEqual((live["ratings"], live["fetching"]), ({"cards": {}}, "done"))
        main, side = map(list, rated.deck.call_args[0])
        self.assertEqual((sorted(main), side), (list(range(100, 123)), []))

    def test_old_drafts_being_imported_start_no_downloads(self):
        draft_picks(self.app, "a", 100, 45)
        self.submit(range(100, 123), 2000)
        with mock.patch.object(self.app, "fetch_ratings", return_value="done") as fetch:
            self.assertEqual(self.app.live()["current_draft"]["fetching"], "working")
            fetch.assert_not_called()
            self.app.ready = True
            self.assertEqual(self.app.live()["current_draft"]["fetching"], "done")

    def test_unseen_draft_takes_its_event_from_the_games(self):
        self.submit(range(100, 123), 2000)
        self.app.store.add_game({"match_id": "m", "game_number": 1, "best_of": 1, "deck_id": "d", "won": True,
                                 "event_id": "CubeDraft_Y_20260101", "deck": {"100": 1}, "sideboard": {}, "start": 2100})
        with mock.patch.object(self.app, "ratings_for", return_value=None) as asked:
            self.assertIsNone(self.app.live()["current_draft"]["draft_id"])
        asked.assert_called_with("CubeDraft_Y_20260101")

    def test_abandoned_and_followed_drafts(self):
        draft_picks(self.app, "a", 100, 6)
        self.assertFalse(self.app.build("a")["complete"])
        draft_picks(self.app, "b", 200, 6, time=2000)
        self.assertTrue(self.app.build("a")["complete"])  # another draft followed
        self.assertFalse(self.app.build("b")["complete"])
        self.assertIsNone(self.app.live()["building"])

    def test_draft_just_begun_or_ended_by_the_tracker(self):
        draft = self.app.tracker._ensure_draft("a", "CubeDraft_X_20260101")
        draft.update(pack=[1, 2], pack_number=1, pick_number=1)
        out = self.app.build("a")
        self.assertEqual((out["picks"], out["deck"], out["options"], out["complete"]), (0, None, [], False))
        draft_picks(self.app, "a", 100, 40)  # the last picks are missing from the log
        draft["picks"], draft["pack"] = self.app.store.picks(), None
        self.assertTrue(self.app.build("a")["complete"])
        self.assertEqual(self.app.live()["building"], "a")

    def test_live_pack_lists_what_was_taken_since_we_saw_it(self):
        def at(pack_number, pick, pack, event="CubeDraft_X_20260101"):
            draft = self.app.tracker._ensure_draft("a", event)
            draft.update(event=event, pack=pack, pack_number=pack_number, pick_number=pick)
            return [(c["id"], c["mine"]) for c in self.app.live()["draft"]["gone"]]

        # Two copies of 1: we took one, the other wheels. The tracker has no picks, as after a restart.
        self.app.store.add_pick({"draft_id": "a", "event": "CubeDraft_X_20260101", "pack_number": 1, "pick_number": 1,
                                 "picked": [1], "pack": [1, 1, 2, 3], "time": 1000})
        self.assertEqual(at(1, 9, [1, 3]), [(1, True), (2, False)])
        self.assertEqual(at(1, 8, [1, 3]), [])  # another pack
        self.assertEqual(at(2, 9, [1, 3]), [])
        self.assertEqual(at(1, 5, [1, 3], "PickTwoDraft_X"), [(1, True), (2, False)])

    def test_live_pack_shows_affinity_without_ratings(self):
        finds = {"kinds": [["creature"]], "least": 0, "most": 1, "cost": False, "label": "0–1 cost creatures"}
        plain = self.app.db.get
        self.app.db.get = lambda grp: {**plain(grp), **({"finds": finds} if grp == 7 else {})}
        draft = self.app.tracker._ensure_draft("a", "CubeDraft_X_20260101")
        draft.update(pack=[2, 7], pack_number=1, pick_number=3,
                     picks=[{"pack_number": 1, "pick_number": n, "picked": [g], "pack": []} for n, g in ((1, 7), (2, 3))])
        live = self.app.live()["draft"]
        self.assertIsNone(live["ratings"])
        self.assertEqual([c["affinity"] for c in live["pack"]], [
            {"finds": None, "have": [], "by": ["Card 7"]},
            {"finds": "0–1 cost creatures", "have": ["Card 7", "Card 3"], "by": ["Card 7"]}])

    def test_restart_keeps_the_event_of_a_draft_joined_in_an_older_log(self):
        draft_picks(self.app, "a", 100, 1)
        with tempfile.TemporaryDirectory() as self.app.log_dir:
            path = os.path.join(self.app.log_dir, "Player.log")
            self.app.archives = [path]  # Arena's saved copy of the session is read too, and first
            with open(path, "w") as f:
                f.write('[UnityCrossThreadLogger]Draft.Notify {"draftId":"a","SelfPick":1,"SelfPack":1,"PackCards":"100,101"}\n'
                        '[UnityCrossThreadLogger]==> EventPlayerDraftMakePick {"id":"1","request":'
                        '"{\\"DraftId\\":\\"a\\",\\"GrpIds\\":[100],\\"Pack\\":1,\\"Pick\\":1}"}\n'
                        "[UnityCrossThreadLogger]end\n")
            with mock.patch("gnulligan.server.time.sleep", side_effect=SystemExit), self.assertRaises(SystemExit):
                self.app.run()
        self.assertEqual(self.app.tracker.draft["event"], "CubeDraft_X_20260101")
        self.assertEqual([p["event"] for p in self.app.store.picks()], ["CubeDraft_X_20260101"])

    def test_malformed_requests(self):
        draft_picks(self.app, "a", 100, 20)
        Handler.app = self.app
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def status(query):
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/api/build?%s" % (server.server_port, query)) as f:
                    return f.status, json.load(f)
            except urllib.error.HTTPError as e:
                e.close()
                return e.code, None

        code, out = status("id=a&colors=UW&in=101,102&out=103")
        self.assertEqual((code, out["deck"]["colors"], out["in"], out["out"]), (200, "WU", [101, 102], [103]))
        self.assertEqual(status("id=a&colors=&in=&out=")[0], 200)
        self.assertEqual(status("id=b")[0], 404)
        for bad in ("colors=X", "colors=WW", "in=a", "out=1,b"):
            self.assertEqual(status("id=a&" + bad)[0], 400, bad)


if __name__ == "__main__":
    unittest.main()
