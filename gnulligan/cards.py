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
SPLIT = 6  # LinkedFaceType of a card that is cast as either of its halves
LAND_TYPES = {"Plains": "W", "Island": "U", "Swamp": "B", "Mountain": "R", "Forest": "G"}
LAND_SUBTYPES = {54: "W", 43: "U", 69: "B", 49: "R", 29: "G"}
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


def made_mana(texts, land=False, subtypes=()):
    """The mana a card's abilities can make, as letters of 'WUBRGC'."""
    made = {LAND_SUBTYPES[t] for t in subtypes if t in LAND_SUBTYPES}
    for text in texts:
        for added in re.findall(r": Add ([^.]*)", text):
            if "any" in added and "color" in added:
                made.update(WUBRG)
            made.update(c for symbols in re.findall(r"\{((?:o[^}])+)\}", added) for c in symbols.split("o") if c)
        if land and "choose a basic land type" in text:
            made.update(WUBRG)
        every = re.search(r"Each land is an? (\w+) in addition", text)
        if land and every:
            made.add(LAND_TYPES.get(every.group(1), "C"))
    return "".join(c for c in WUBRG + "C" if c in made)


def fetched(texts):
    """What a fetch land can find: {"types": colors of the basic land types, "basic": only basics}, or None."""
    for text in texts:
        m = re.search(r"Search your library for an? ([^.]*?) card, put it onto the battlefield", text)
        if m and "Sacrifice CARDNAME" in text:
            named = "".join(c for name, c in LAND_TYPES.items() if name in m.group(1))
            if named or m.group(1) == "basic land":
                return {"types": named or WUBRG, "basic": m.group(1).startswith("basic")}
    return None


def finds(texts):
    """What a card like Urza's Saga searches your library for: cards of some types at set mana values, or None.
    "cost": only cards whose mana cost is just that number, not {W}, {X} or none; "most" None: no limit."""
    for text in texts:
        m = re.search(r"earch your library[^.]*? (?:an?|up to \w+) ([a-z]+(?:(?:,|,? or|,? and/or) [a-z]+)*) cards?"
                      r" with mana (value|cost) ((?:[^,.]|, (?=\d|or ))+)", text)
        limit = m and re.fullmatch(r"(\d+)(?: or (less|greater|\d+))?", re.sub(r"\{o(\d+)\}", r"\1", m.group(3)))
        types = [w.capitalize() for w in re.findall("[a-z]+", m.group(1)) if w not in ("and", "or")] if limit else []
        if types and set(types) <= set(TYPE_NAMES.values()):
            first, other = limit.groups()
            if other and other.isdigit() and int(other) != int(first) + 1:
                continue  # not a range
            least = 0 if other == "less" else int(first)
            most = None if other == "greater" else int(other if other and other.isdigit() else first)
            span = "%d+" % least if most is None else "%d" % most if least == most else "%d–%d" % (least, most)
            plural = ["sorceries" if t == "Sorcery" else t.lower() + "s" for t in types]
            named = " or ".join([", ".join(plural[:-1]), plural[-1]] if plural[:-1] else plural)
            return {"types": types, "least": least, "most": most, "cost": m.group(2) == "cost",
                    "label": "%s cost %s" % (span, named)}
    return None


def is_found(finds, card):
    """Is `card` one that finds() describes?"""
    return (not set(finds["types"]).isdisjoint(card["types"]) and finds["least"] <= card["mv"]
            and (finds["most"] is None or card["mv"] <= finds["most"])
            and (not finds["cost"] or card["mana"] == [str(card["mv"])]))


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
            texts = {str(ability): names.get(text) or "" for ability, text in
                     con.execute("SELECT Id, TextId FROM Abilities")}
            adds_mana = {ability for ability, text in texts.items() if ": Add " in text}
            rows = con.execute(
                "SELECT GrpId, TitleId, ExpansionCode, Rarity, Colors, OldSchoolManaText,"
                " Types, IsToken, AbilityIds, CollectorNumber, LinkedFaceType, Subtypes, LinkedFaceGrpIds FROM Cards"
            )
            split = {}  # GrpId -> the GrpIds of its halves
            for row in rows:
                grp, title, expansion, rarity, colors, mana, types, token, abilities, number, face, subs, linked = row
                self.prints[grp] = (number, face in BACK_FACES)
                symbols = parse_mana(mana)
                type_ids = _ints(types)
                own = [a.split(":")[0] for a in (abilities or "").split(",") if a]
                said = [texts.get(a, "") for a in own]
                if face == SPLIT and linked:
                    split[grp] = _ints(linked)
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
                    "rock": 1 in type_ids and not {2, 5} & set(type_ids) and any(a in adds_mana for a in own),
                    "produces": made_mana(said, 5 in type_ids, _ints(subs or "")),
                    "land_types": "".join(LAND_SUBTYPES.get(t, "") for t in _ints(subs or "")),
                    "fetches": fetched(said) if 5 in type_ids else None,
                    "finds": finds(said),
                }
            for grp, halves in split.items():
                self.cards[grp]["halves"] = [self.cards[h]["mana"] for h in halves if h in self.cards]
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
