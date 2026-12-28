"""The archetypes of the Standard meta, such as "Azorius Control", to group decks by.

``python3 -m gnulligan.archetypes`` gets two things from GitHub and saves what is needed of them in the data folder.
The server runs this by itself when there are Standard decks and the saved data is over a week old.

- The rules that name a deck: MTGOFormatData (https://github.com/Badaro/MTGOFormatData, MIT), applied like their
  MTGOArchetypeParser does. An archetype is a list of conditions on a deck's cards. A deck that meets no archetype's
  conditions gets the "fallback" it shares most cards with, a list of cards common in, say, control decks.
- How popular each archetype is: its share of the decks Magic Online published for Standard events in the last four
  weeks, from MTGODecklistCache (https://github.com/Jiliac/MTGODecklistCache). Leagues are left out: only a choice
  of their decks is published, so they don't show what is popular."""

import io
import json
import os
import re
import tarfile
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import date, timedelta
from urllib.parse import quote

from . import paths
from .ratings import _norm
from .stats import Tally, _by_name

STANDARD = {"Standard", "TraditionalStandard"}  # Arena's names for the format of a saved deck
RULES = "https://codeload.github.com/Badaro/MTGOFormatData/tar.gz/HEAD"
EVENTS = "Tournaments/mtgo.com_limited_data/"  # then year/month/day/name.json
EVENT_LIST = "https://api.github.com/repos/Jiliac/MTGODecklistCache/git/trees/HEAD:%s?recursive=1"
EVENT = "https://raw.githubusercontent.com/Jiliac/MTGODecklistCache/HEAD/%s"
MAX_AGE = 7 * 86400
WINDOW = timedelta(days=28)
CONDITION = re.compile("(in|oneormorein|twoormorein|doesnotcontain)(mainboard|sideboard|mainorsideboard|)")
NEED = {"in": 1, "oneormorein": 1, "twoormorein": 2, "doesnotcontain": 0}
PARTS = {"mainboard": ["main"], "sideboard": ["side"], "mainorsideboard": ["main", "side"], "": ["main", "side"]}
COLOR_NAMES = {
    "": "", "W": "Mono White", "U": "Mono Blue", "B": "Mono Black", "R": "Mono Red", "G": "Mono Green",
    "WU": "Azorius", "WB": "Orzhov", "WR": "Boros", "WG": "Selesnya", "UB": "Dimir", "UR": "Izzet", "UG": "Simic",
    "BR": "Rakdos", "BG": "Golgari", "RG": "Gruul", "WUB": "Esper", "WUR": "Jeskai", "WUG": "Bant", "WBR": "Mardu",
    "WBG": "Abzan", "WRG": "Naya", "UBR": "Grixis", "UBG": "Sultai", "URG": "Temur", "BRG": "Jund",
    "WUBRG": "5 Color",
}


def _path():
    return os.path.join(paths.data_dir(), "archetypes-standard.json")


def stale():
    return not os.path.exists(_path()) or time.time() - os.path.getmtime(_path()) > MAX_AGE


def load():
    """{"rules": see read_rules, "counts": archetype -> decks, "decks": all of them, "from", "to": days}, or {}."""
    if not os.path.exists(_path()):
        return {}
    with open(_path(), encoding="utf-8") as f:
        return json.load(f)


# ---- naming a deck -------------------------------------------------------

def _meets(archetype, deck):
    for need, parts, names in archetype["conditions"]:
        found = sum(name in deck[part] for part in parts for name in names)
        if found < need or (need == 0 and found):
            return False
    return True


def _colors(deck, colors):
    """The colors that both the lands and the other cards have."""
    of = {kind: {c for part in deck.values() for name in part for c in known.get(name, "")}
          for kind, known in colors.items()}
    return "".join(c for c in "WUBRG" if c in of["Lands"] & of["NonLands"])


def classify(main, side, rules):
    """The name of a deck's archetype, or None. main and side: card name -> copies."""
    deck = {"main": {_norm(name): n for name, n in main.items()},
            "side": {_norm(name): n for name, n in side.items()}}
    fits = []  # (number of conditions, archetype)
    for a in rules["archetypes"]:
        if _meets(a, deck):
            variants = [v for v in a["variants"] if _meets(v, deck)]
            fits += [(len(a["conditions"]) + len(v["conditions"]), v) for v in variants] or [(len(a["conditions"]), a)]
    if fits:
        best = min(fits, key=lambda fit: fit[0])[1]
    else:
        def shared(fallback):
            return sum(part.get(name, 0) for part in deck.values() for name in fallback["cards"])
        best = max(rules["fallbacks"], key=lambda f: (shared(f), -len(f["cards"])))
        if shared(best) <= 0.1 * (len(main) + len(side)):
            return None
    colors = COLOR_NAMES.get(_colors(deck, rules["colors"]), "4c") if best["colored"] else ""
    # Some names that ask for the colors have them already: "Temur Battlecrier".
    return best["name"] if best["name"].startswith(colors) else colors + " " + best["name"]


def place(main, side, meta):
    """A deck's place in the meta: its archetype's {"name", "share"}. The name is None if no archetype fits, the
    share, its part of the published decks, also if there are none to go by."""
    name = classify(main, side, meta["rules"])
    return {"name": name, "share": meta["counts"].get(name, 0) / meta["decks"] if name and meta["decks"] else None}


def group(decks, saved, db, meta):
    """The Standard decks of a stats.deck_list by the archetype of their current lists, with each archetype's
    record. Archetypes and their decks keep the list's order; decks of no known archetype come last."""
    groups = {}
    for d in decks:
        deck = saved.get(d["key"])
        if deck and deck["format"] in STANDARD:
            found = place(_by_name(deck["main"], db), _by_name(deck["side"], db), meta)
            g = groups.setdefault(found["name"], {**found, "decks": [], "tally": Tally()})
            g["decks"].append(d["key"])
            g["tally"].games += d["games"]
            g["tally"].wins += d["wins"]
            g["tally"].losses += d["losses"]
    return [{**g, "tally": g["tally"].json()} for g in sorted(groups.values(), key=lambda g: g["name"] is None)]


# ---- getting the data ----------------------------------------------------

def _get(url):
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": "deck-archetypes/1.0"}), timeout=60)


def _json(data):
    # Some of the files have a comma after the last item, which their own parser allows.
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", data.decode("utf-8-sig")))


def _entry(d):
    # "SelfBounce" -> "Self Bounce"
    return {"name": re.sub(r"(?<=[a-z])(?=[A-Z])", " ", d["Name"]), "colored": d["IncludeColorInName"]}


def _archetype(d):
    conditions = []
    for c in d["Conditions"]:
        kind, where = CONDITION.fullmatch(c["Type"].lower()).groups()
        # The kinds about one card only look at the first.
        names = c["Cards"][:1] if kind in ("in", "doesnotcontain") else c["Cards"]
        if names:
            conditions.append([NEED[kind], PARTS[where], sorted({_norm(name) for name in names})])
    return {**_entry(d), "conditions": conditions, "variants": [_archetype(v) for v in d.get("Variants") or []]}


def read_rules(archive):
    """{"archetypes", "fallbacks", "colors"} for Standard from MTGOFormatData's .tar.gz."""
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        files = {m.name.split("/", 1)[1]: tar.extractfile(m).read() for m in tar
                 if m.isfile() and ("/Formats/Standard/" in m.name or m.name.endswith("/Formats/card_colors.json"))}
    colors = {"Lands": {}, "NonLands": {}}
    for path in ("Formats/card_colors.json", "Formats/Standard/color_overrides.json"):
        for kind, cards in _json(files[path]).items():
            colors[kind].update((_norm(c["Name"]), c["Color"]) for c in cards or ())

    def folder(name):
        return [_json(data) for path, data in sorted(files.items()) if path.startswith("Formats/Standard/%s/" % name)]

    return {"archetypes": [_archetype(d) for d in folder("Archetypes")],
            "fallbacks": [{**_entry(d), "cards": sorted({_norm(name) for name in d["CommonCards"]})}
                          for d in folder("Fallbacks")],
            "colors": colors}


def _events(today):
    """(day, path) of the Standard events of the last four weeks."""
    since = today - WINDOW
    months = sorted({since.strftime("%Y/%m"), today.strftime("%Y/%m")})
    for month in months:
        try:
            with _get(EVENT_LIST % quote(EVENTS + month, safe="")) as f:
                files = [entry["path"] for entry in json.load(f)["tree"]]
        except urllib.error.HTTPError as e:
            if e.code != 404 or month == months[0]:
                raise
            e.close()
            continue  # a new month has no folder until its first events are added, up to a week late
        for path in files:  # day/name.json, and the days themselves
            day, _, name = path.partition("/")
            if name.startswith("standard-") and "league" not in name and month + "/" + day >= since.strftime("%Y/%m/%d"):
                yield (month + "/" + day).replace("/", "-"), EVENTS + month + "/" + path


def update():
    with _get(RULES) as f:
        rules = read_rules(f.read())
    counts, days = Counter(), []
    for day, path in _events(date.today()):
        days.append(day)
        with _get(EVENT % path) as f:
            for deck in json.load(f)["Decks"]:
                counts[classify(*({c["CardName"]: c["Count"] for c in deck[part]} for part in ("Mainboard", "Sideboard")),
                                rules)] += 1
    decks = counts.total()
    del counts[None]
    with open(_path() + ".part", "w", encoding="utf-8") as f:
        json.dump({"rules": rules, "counts": dict(counts.most_common()), "decks": decks,
                   "from": min(days, default=None), "to": max(days, default=None)}, f)
    os.replace(_path() + ".part", _path())
    print("saved %d archetypes of %d decks in %s" % (len(counts), decks, _path()))


if __name__ == "__main__":
    update()
