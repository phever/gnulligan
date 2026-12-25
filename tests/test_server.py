import io
import json
import unittest
from unittest import mock

from gnulligan import ratings
from gnulligan.server import App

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


if __name__ == "__main__":
    unittest.main()
