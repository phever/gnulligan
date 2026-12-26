"""Known card combos, for the deck builder.

``python3 -m gnulligan.combos`` gets Commander Spellbook's daily export (one file of about 36 MB), keeps the
combos of two or three cards that Arena has and saves them in the data folder. The server runs this by itself
when a deck is built and the saved ones are over a month old. PAIRS adds combos their list lacks."""

import gzip
import json
import os
import time
import urllib.request

from . import cards, paths
from .ratings import _norm

SOURCE = "https://json.commanderspellbook.com/variants.json.gz"
MAX_AGE = 30 * 86400
TELLING = ("win the game", "loses the game", "infinite turns", "damage", "mill for", "infinite mill", "lifeloss",
           "mana", "tokens", "card draw", "storm", "lifegain")  # results worth naming, best first

# Commander Spellbook lists what goes infinite, not cards that merely break each other. These come from cube
# guides (ultimateguard.com, draftsim.com) and, for all cards in the 2025 cube, from the decks of strong
# players: they play the pieces much more often when they have both. (either of these, with any of those, what
# it does, whether it puts the second card into play whatever its colors)
FATTIES = ("Archon of Cruelty", "Atraxa, Grand Unifier", "Blightsteel Colossus", "Emrakul, the Aeons Torn",
           "Griselbrand", "Torsten, Founder of Benalia", "Woodfall Primus", "Worldspine Wurm")
PAIRS = [
    (("Flash",), ("Archon of Cruelty", "Atraxa, Grand Unifier", "Torsten, Founder of Benalia", "Woodfall Primus",
                  "Worldspine Wurm"), "Its enter or death trigger for two mana", True),
    (("Sneak Attack", "Show and Tell"), FATTIES, "Puts it into play", True),
    (("Tinker",), ("Blightsteel Colossus", "Bolas's Citadel", "Portal to Phyrexia", "Sundering Titan",
                   "Triplicate Titan"), "Puts it into play", True),
    (("Natural Order",), ("Atraxa, Grand Unifier", "Woodfall Primus", "Worldspine Wurm"), "Puts it into play", True),
    (("Reanimate", "Animate Dead", "Necromancy"), ("Archon of Cruelty", "Atraxa, Grand Unifier", "Griselbrand"),
     "Brings it back from the graveyard", True),
    (("Channel",), ("Emrakul, the Aeons Torn",), "Pays for it with life", False),
    (("Dark Depths",), ("Thespian's Stage", "Vampire Hexmage"), "A 20/20 flying, indestructible token", False),
    (("Stoneforge Mystic",), ("Batterskull", "Kaldra Compleat"), "Finds it and puts it into play", False),
    (("Nadu, Winged Wisdom",), ("Lightning Greaves", "Shuko"), "Draws cards for free targeting", False),
    (("Narset, Parter of Veils", "Hullbreacher"), ("Echo of Eons", "Time Spiral", "Timetwister", "Wheel of Fortune"),
     "A new hand for you only", False),
    (("Echo of Eons",), ("Lion's Eye Diamond",), "Discards it to cast it from the graveyard", False),
    (("Upheaval",), ("Tolarian Academy",), "Mana to rebuild first", False),
    (("Crucible of Worlds",), ("Strip Mine", "Wasteland"), "Destroys a land every turn", False),
]


def _path():
    return os.path.join(paths.data_dir(), "combos.json")


def stale():
    return not os.path.exists(_path()) or time.time() - os.path.getmtime(_path()) > MAX_AGE


def load():
    """[{"names": normalized card names, "what": what it does, "cheat": name of a card needing no colors or None}]"""
    out = [{"names": (_norm(a), _norm(b)), "what": what, "cheat": _norm(b) if cheat else None}
           for first, second, what, cheat in PAIRS for a in first for b in second]
    if os.path.exists(_path()):
        with open(_path(), encoding="utf-8") as f:
            out += [{"names": tuple(names), "what": what, "cheat": None} for names, what in json.load(f)]
    return out


def _variants(f):
    """The export's combos one by one: whole, it is over 800 MB of text."""
    decoder = json.JSONDecoder()
    buf = f.read(1 << 16)
    at = buf.index("[", buf.index('"variants"')) + 1
    while True:
        while buf[at:at + 1] in (",", " ", "\n"):
            at += 1
        if buf[at:at + 1] == "]":
            return
        try:
            variant, at = decoder.raw_decode(buf, at)
        except ValueError:
            more = f.read(1 << 22)
            if not more:
                raise
            buf, at = buf[at:] + more, 0
            continue
        yield variant


def _what(produces):
    def rank(name):
        return next((i for i, word in enumerate(TELLING) if word in name.lower()), len(TELLING))
    return min(produces, key=rank, default="")


def pick(variants, known):
    """[names, what it does] of the combos that need two or three cards of `known` and nothing else."""
    out = {}
    for v in variants:
        uses = v["uses"]
        if v["status"] != "OK" or v["requires"] or not 2 <= len(uses) <= 3:
            continue
        names = tuple(sorted(_norm(u["card"]["name"]) for u in uses))
        if known.issuperset(names) and all(u["quantity"] == 1 and not u["mustBeCommander"] for u in uses):
            out.setdefault(names, _what([p["feature"]["name"] for p in v["produces"]]))
    return [[list(names), what] for names, what in sorted(out.items())]


def update():
    known = {_norm(c["name"]) for c in cards.CardDB(paths.find_card_db()).cards.values()}
    request = urllib.request.Request(SOURCE, headers={"User-Agent": "deck-combos/1.0"})
    with urllib.request.urlopen(request, timeout=60) as f, gzip.open(f, "rt", encoding="utf-8") as text:
        found = pick(_variants(text), known)
    with open(_path() + ".part", "w", encoding="utf-8") as f:
        json.dump(found, f)
    os.replace(_path() + ".part", _path())
    print("saved %d combos in %s" % (len(found), _path()))


if __name__ == "__main__":
    update()
