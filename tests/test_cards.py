import unittest

from gnulligan import cards

API = "https://api.scryfall.com/cards/"
IMAGE = "format=image&version=normal"


class ImageUrlsTest(unittest.TestCase):
    def setUp(self):
        self.db = cards.CardDB()
        for grp, name, number, back, token in [
            (10, "Fire & Ice", "7", False, False),
            (11, "Seasoned Cathar", "2", True, False),
            (12, "Spirit", "8", False, True),
        ]:
            self.db.cards[grp] = {"id": grp, "name": name, "set": "MID", "token": token}
            self.db.prints[grp] = (number, back)

    def test_falls_back_to_the_name_when_scryfall_lacks_the_id(self):
        self.assertEqual(self.db.image_urls("10"), [
            API + "arena/10?" + IMAGE, API + "named?exact=Fire+%26+Ice&" + IMAGE])

    def test_back_face_shows_the_back(self):
        self.assertEqual(self.db.image_urls("11"), [API + "named?exact=Seasoned+Cathar&face=back&" + IMAGE])

    def test_token_is_never_looked_up_by_name(self):
        self.assertEqual(self.db.image_urls("12"), [API + "tmid/8?" + IMAGE])

    def test_name_only_and_unknown_id(self):
        self.assertEqual(self.db.image_urls("Spirit"), [API + "named?exact=Spirit&" + IMAGE])
        self.assertEqual(self.db.image_urls("99"), [API + "arena/99?" + IMAGE])


if __name__ == "__main__":
    unittest.main()
