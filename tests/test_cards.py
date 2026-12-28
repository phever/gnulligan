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


class FindsTest(unittest.TestCase):
    def finds(self, what):
        return cards.finds(["Flying", "When CARDNAME enters, you may search your library for %s, reveal it, then shuffle." % what])

    def test_what_arena_says(self):
        for what, label in {
            "an artifact card with mana cost {o0} or {o1}": "0–1 cost artifacts",
            "an artifact card with mana value 1 or less": "0–1 cost artifacts",
            "up to two creature cards with mana value 1 or less": "0–1 cost creatures",
            "a basic Plains card or a creature card with mana value 1 or less": "0–1 cost creatures",
            "an artifact card with mana value 4 or 5": "4–5 cost artifacts",
            "a creature card with mana value 6 or greater": "6+ cost creatures",
            "an instant or sorcery card with mana value 1": "1 cost instants or sorceries",
            "up to two artifact, creature, and/or enchantment cards with mana value 1 or less":
                "0–1 cost artifacts, creatures or enchantments",
        }.items():
            self.assertEqual(self.finds(what)["label"], label, what)
        # Any card, any mana value, or a kind of card we can't tell apart: better nothing than something wrong.
        for what in ("a card", "a basic land card", "an artifact card", "a creature card with mana value X or less",
                     "an Equipment card with mana value 3 or less", "a green creature card with mana value 1 or less",
                     "an artifact creature card with mana value 3 or less", "a creature card with mana value 1, 2, or 3",
                     "a creature card with mana value 0 or 2",
                     "an artifact card with mana value equal to 1 plus the sacrificed artifact's mana value"):
            self.assertIsNone(self.finds(what), what)

    def test_mana_cost_is_not_mana_value(self):
        saga = self.finds("an artifact card with mana cost {o0} or {o1}")
        mage = self.finds("an artifact card with mana value 1 or less")
        for name, mana, types, found in [
            ("Mox Jet", "o0", ["Artifact"], (True, True)), ("Sol Ring", "o1", ["Artifact"], (True, True)),
            ("Memnite", "o0", ["Artifact", "Creature"], (True, True)),
            ("Portable Hole", "oW", ["Artifact"], (False, True)), ("Walking Ballista", "oXoX", ["Artifact", "Creature"], (False, True)),
            ("Seat of the Synod", "", ["Artifact", "Land"], (False, True)),
            ("Mind Stone", "o2", ["Artifact"], (False, False)), ("Ornithologist", "o1", ["Creature"], (False, False)),
        ]:
            mana = cards.parse_mana(mana)
            card = {"name": name, "mana": mana, "mv": cards.mana_value(mana), "types": types}
            self.assertEqual((cards.is_found(saga, card), cards.is_found(mage, card)), found, name)


if __name__ == "__main__":
    unittest.main()
