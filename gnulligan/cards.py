"""Card lookups from Arena's local card database (SQLite)."""

import re
import sqlite3
from functools import cached_property
from urllib.parse import quote, urlencode

COLOR_LETTERS = {1: "W", 2: "U", 3: "B", 4: "R", 5: "G"}
TYPE_NAMES = {
    1: "Artifact", 2: "Creature", 3: "Enchantment", 4: "Instant", 5: "Land",
    6: "Phenomenon", 7: "Plane", 8: "Planeswalker", 9: "Scheme", 10: "Sorcery",
    11: "Kindred", 12: "Vanguard", 13: "Dungeon", 14: "Battle", 15: "Conspiracy",
}
RARITY_NAMES = {0: "", 1: "basic", 2: "common", 3: "uncommon", 4: "rare", 5: "mythic"}
WUBRG = "WUBRG"
BACK_FACES = (1, 9)  # LinkedFaceType of a transforming and a modal card's back
SCRYFALL = "https://api.scryfall.com/cards/"


def _ints(text):
    return [int(x) for x in text.split(",") if x.strip().lstrip("-").isdigit()]


def parse_mana(text):
    """'o1o(R/G)oU' -> ['1', 'R/G', 'U']."""
    return [s.strip("()") for s in re.findall(r"o(\([^)]*\)|\d+|[A-Z])", text or "")]


def mana_value(symbols):
    total = 0
    for s in symbols:
        if s.isdigit():
            total += int(s)
        elif s not in ("X", "Y", "Z"):
            total += 1
    return total


class CardDB:
    def __init__(self, path=None):
        self.cards = {}
        self.prints = {}  # GrpId -> (collector number, is it a back face)
        self.counters = {}  # counter type -> name, e.g. 1 -> "+1/+1"
        if path:
            self._load(path)

    def _load(self, path):
        con = sqlite3.connect("file:" + path + "?mode=ro", uri=True)
        try:
            names = {}
            for loc_id, formatted, text in con.execute(
                "SELECT LocId, Formatted, Loc FROM Localizations_enUS ORDER BY Formatted"
            ):
                names[loc_id] = text
            adds_mana = {str(ability) for ability, text in con.execute("SELECT Id, TextId FROM Abilities")
                         if ": Add " in (names.get(text) or "")}
            rows = con.execute(
                "SELECT GrpId, TitleId, ExpansionCode, Rarity, Colors, OldSchoolManaText,"
                " Types, IsToken, AbilityIds, CollectorNumber, LinkedFaceType FROM Cards"
            )
            for grp, title, expansion, rarity, colors, mana, types, token, abilities, number, face in rows:
                self.prints[grp] = (number, face in BACK_FACES)
                symbols = parse_mana(mana)
                type_ids = _ints(types)
                self.cards[grp] = {
                    "id": grp,
                    "name": names.get(title, "#%d" % grp),
                    "set": expansion or "",
                    "rarity": RARITY_NAMES.get(rarity, ""),
                    "colors": "".join(
                        c for c in WUBRG if c in {COLOR_LETTERS.get(i) for i in _ints(colors)}
                    ),
                    "mana": symbols,
                    "mv": mana_value(symbols),
                    "types": [TYPE_NAMES.get(t, str(t)) for t in type_ids],
                    "land": 5 in type_ids,
                    "token": bool(token),
                    # Mana rocks: artifacts, not creatures or lands, that tap for mana.
                    "rock": 1 in type_ids and not {2, 5} & set(type_ids) and any(
                        a.split(":")[0] in adds_mana for a in (abilities or "").split(",")),
                }
            for value, name in con.execute(
                "SELECT e.Value, l.Loc FROM Enums e JOIN Localizations_enUS l ON l.LocId = e.LocId"
                " WHERE e.Type = 'CounterType' ORDER BY l.Formatted"
            ):
                self.counters[value] = re.sub(r"<[^>]*>", "", name or "")
        finally:
            con.close()

    @cached_property
    def _printings(self):
        first = {}
        for grp in sorted(self.cards):
            card = self.cards[grp]
            if not card["token"]:
                first.setdefault((card["name"], tuple(card["mana"]), tuple(card["types"])), grp)
        return first

    def canon(self, grp):
        """One GrpId for every printing of a card, so stats don't split by art."""
        card = self.get(grp)
        return self._printings.get((card["name"], tuple(card["mana"]), tuple(card["types"])), grp)

    def get(self, grp):
        card = self.cards.get(grp)
        if card is None:
            return {"id": grp, "name": "#%d" % grp, "set": "", "rarity": "", "colors": "",
                    "mana": [], "mv": 0, "types": [], "land": False, "token": False}
        return card

    def image_urls(self, ref):
        """Scryfall addresses for a card's picture, best first. `ref` is a GrpId or, where
        only that is known, a name. Scryfall doesn't know every GrpId, hence the others."""
        def url(path, **query):
            return SCRYFALL + path + "?" + urlencode({**query, "format": "image", "version": "normal"})

        if not ref.isdigit():
            return [url("named", exact=ref)]
        grp = int(ref)
        if grp not in self.cards:
            return [url("arena/%d" % grp)]
        card = self.cards[grp]
        number, back = self.prints[grp]
        if card["token"]:  # many different tokens share a name
            return [url("t%s/%s" % (card["set"].lower(), quote(number or "")))]
        if back:
            return [url("named", exact=card["name"], face="back")]
        return [url("arena/%d" % grp), url("named", exact=card["name"])]

    def name(self, grp):
        return self.get(grp)["name"]

    def colors(self, grp):
        return self.get(grp)["colors"]

    def is_land(self, grp):
        return self.get(grp)["land"]


class ClientText:
    """Deck and event names from Arena's client localization database."""

    def __init__(self, path=None):
        self.text = {}
        if path:
            con = sqlite3.connect("file:" + path + "?mode=ro", uri=True)
            try:
                self.text = dict(con.execute(
                    "SELECT Key, enUS FROM Loc"
                    " WHERE Key LIKE 'Decks/%' OR Key LIKE 'Events/Event_Title_%'"
                ))
            finally:
                con.close()

    def deck_name(self, name):
        """Precon decks are named by key, e.g. '?=?Loc/Decks/Precon/Precon_EPP2025_RG'."""
        if name and name.startswith("?=?Loc/"):
            key = name[len("?=?Loc/"):]
            return self.text.get(key) or key.rsplit("/", 1)[-1].replace("_", " ")
        return name

    def event_name(self, event):
        if not event:
            return event
        base = re.sub(r"_\d{8}$", "", event)
        title = self.text.get("Events/Event_Title_" + base)
        if title:
            return title
        # Not every event has a title in the client database (e.g. SparkyStarterDeckDuel).
        return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base).replace("_", " ")
