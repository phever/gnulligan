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
            "an artifact card": "artifacts", "an Equipment card": "Equipment cards",
            "an Equipment card with mana value 3 or less": "0–3 cost Equipment cards",
            "a green creature card with mana value X or less": "green creatures",
            "an artifact creature card with mana value 3 or less": "0–3 cost artifact creatures",
            "any number of Dragon creature cards": "Dragon creatures",
        }.items():
            self.assertEqual(self.finds(what)["label"], label, what)
        # Any card, lands (every deck has some) or a kind of card we can't tell apart: better nothing than something wrong.
        for what in ("a card", "a basic land card", "a Forest or Plains card", "a creature or land card",
                     "a blue or black creature card", "a black card",
                     "a creature card with mana value 1, 2, or 3", "a creature card with mana value 0 or 2",
                     "a creature card with toughness 2 or less", "a card named Chandra", "a nonland permanent card",
                     "a non-Human creature card with mana value X or less", "an Aura card and/or an Equipment card",
                     "an artifact card with a mana ability or a basic land card",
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
            card = {"name": name, "mana": mana, "mv": cards.mana_value(mana), "types": types, "colors": ""}
            self.assertEqual((cards.is_found(saga, card), cards.is_found(mage, card)), found, name)

    def test_survival_wants_creatures_that_work_from_the_graveyard(self):
        finds = cards.finds(["{oG}, Discard a creature card: Search your library for a creature card, reveal that card,"
                             " put it into your hand, then shuffle."])
        self.assertEqual(finds["label"], "creatures with graveyard effects")
        for text, works in {
            "Escape—{oGoGoUoU}, Exile five other cards from your graveyard.": True, "Eternalize {o2oGoG}": True,
            "{o3oRoR}, Exile this card from your graveyard: Create two 1/1 red Elemental creature tokens.": True,
            "Whenever you cast a spell, you may return CARDNAME from your graveyard to the battlefield.": True,
            "As long as CARDNAME is in your graveyard and you control a Mountain, creatures you control have haste.": True,
            "When you discard this card, you may put it onto the battlefield.": True,
            "When CARDNAME enters, you may return target card from your graveyard to your hand.": False,
            "CARDNAME's power is equal to the number of card types among cards in all graveyards.": False,
            "{o1oB}, Discard this card: Target creature gets -2/-2 until end of turn.": False,
            "When CARDNAME is put into a graveyard from anywhere, shuffle it into its owner's library.": False,
        }.items():
            card = {"mana": ["2"], "mv": 2, "types": ["Creature"], "colors": "", "graveyard": cards.in_graveyard([text])}
            self.assertEqual(cards.is_found(finds, card), works, text)

    def test_every_word_of_a_kind_must_fit(self):
        card = lambda types, colors="", subtypes=(): {
            "mana": ["2"], "mv": 2, "types": types, "colors": colors, "subtypes": list(subtypes)}
        for what, yes, no in [
            ("an Equipment card", card(["Artifact"], subtypes=["Equipment"]), card(["Artifact"])),
            ("a green creature card", card(["Creature"], "WG"), card(["Creature"], "W")),
            ("an artifact creature card", card(["Artifact", "Creature"]), card(["Artifact"])),
        ]:
            self.assertEqual([cards.is_found(self.finds(what), c) for c in (yes, no)], [True, False], what)


if __name__ == "__main__":
    unittest.main()
