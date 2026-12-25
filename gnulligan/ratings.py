"""Draft ratings built from 17Lands' public Powered Cube data (CC BY 4.0).

``python3 -m gnulligan.ratings`` downloads the two files once and boils them down to one
JSON file in the data folder. Nothing here runs, or uses the network, unless asked to.
"""

import csv
import gzip
import json
import math
import os
import urllib.request
from array import array
from collections import Counter, defaultdict
from itertools import islice
from multiprocessing import Pool

from . import cards, paths
from .stats import SEATS

SOURCE = "https://www.17lands.com/public_datasets"
FILES = "https://data.17landscapes.com/analysis_data/%s_data/%s_data_public.Cube_-_Powered.PremierDraft.csv.gz"
EVENT = "CubeDraft_Powered"  # Arena's event ids for this cube start with this
BASICS = {"Plains", "Island", "Swamp", "Mountain", "Forest"}
STRONG_WR, STRONG_GAMES = 0.6, 50  # drafters whose picks count as "strong players"
PAIR_PRIOR = 50  # games' worth of pull toward the two cards' own average (best on held-out drafts)

csv.field_size_limit(1 << 30)


def _chunks(lines, size=2000):
    while chunk := list(islice(lines, size)):
        yield chunk


def _nonzero(cells):
    return array("H", [i for i, x in enumerate(cells) if x != "0" and x])


def _columns(header, prefix):
    """The slice of a row holding one kind of per-card column, and the card names in it."""
    at = [i for i, name in enumerate(header) if name.startswith(prefix)]
    where = slice(at[0], at[-1] + 1, at[1] - at[0])
    if at != list(range(len(header))[where]):
        raise ValueError("%s columns are not evenly spaced" % prefix)
    return where, [header[i][len(prefix):] for i in at]


def _parse_picks(job):
    header, lines = job
    col = {name: i for i, name in enumerate(header)}
    where, names = _columns(header, "pack_card_")
    index = {name: i for i, name in enumerate(names)}
    out = []
    for row in csv.reader(lines):
        if row[col["pick"]] not in index:
            continue
        out.append((row[col["draft_id"]], int(row[col["pack_number"]]), int(row[col["pick_number"]]),
                    index[row[col["pick"]]], _nonzero(row[where]),
                    float(row[col["pick_maindeck_rate"]] or 0),
                    float(row[col["user_game_win_rate_bucket"]] or 0),
                    int(row[col["user_n_games_bucket"]] or 0), row[col["draft_time"]][:10]))
    return out


def _parse_games(job):
    header, lines = job
    col = {name: i for i, name in enumerate(header)}
    columns = {p: _columns(header, p) for p in ("deck_", "opening_hand_", "drawn_")}
    where, names = columns["deck_"]
    if any(c[1] != names for c in columns.values()):
        raise ValueError("card columns differ")
    out = []
    for row in csv.reader(lines):
        copies = row[where]
        deck = _nonzero(copies)
        out.append((row[col["draft_id"]], row[col["main_colors"]], row[col["won"]] == "True", deck,
                    array("B", [min(255, int(copies[i])) for i in deck]),
                    _nonzero(row[columns["opening_hand_"][0]]), _nonzero(row[columns["drawn_"][0]])))
    return out


def read(path, parse, prefix):
    """(card names, parsed rows) of one gzipped public data file."""
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        header = next(csv.reader(f))
        rows = []
        with Pool() as pool:
            for part in pool.imap(parse, ((header, chunk) for chunk in _chunks(f))):
                rows += part
    return _columns(header, prefix)[1], rows


# ---- building ----------------------------------------------------------------


def _norm(name):
    return name.lower().split(" // ")[0]


def _pick_order(picks, size):
    """(ATA, ALSA, times picked, packs seen in, share of picks played) per card.

    The public data leaves out every drafter's first pick of pack 1, so first picks of the
    other two packs count one and a half times."""
    last = {}
    ata, alsa, played = ([[0, 0.0] for _ in range(size)] for _ in range(3))
    for draft, pack, pick, taken, seen, maindeck, *_ in picks:
        for c in seen:
            key = (draft, pack, c)
            if last.get(key, -1) < pick:
                last[key] = pick
        weight = 1.5 if pick == 0 else 1
        ata[taken][0] += weight
        ata[taken][1] += weight * (pick + 1)
        played[taken][0] += 1
        played[taken][1] += maindeck
    for (_draft, _pack, c), pick in last.items():
        weight = 1.5 if pick == 0 else 1
        alsa[c][0] += weight
        alsa[c][1] += weight * (pick + 1)
    mean = lambda t: round(t[1] / t[0], 3) if t[0] else None
    return [(mean(a), mean(b), p[0], round(b[0]), mean(p)) for a, b, p in zip(ata, alsa, played)]


def _wheel(picks, size):
    """For each card and pick 1-7: [times passed, times it came back 8 picks later]."""
    packs = {(p[0], p[1], p[2]): p[4] for p in picks if p[2] >= SEATS}
    out = [[[0, 0] for _ in range(15 - SEATS)] for _ in range(size)]
    for draft, pack, pick, taken, seen, *_ in picks:
        later = packs.get((draft, pack, pick + SEATS)) if pick < 15 - SEATS else None
        if later is None:
            continue
        for c in seen:
            if c != taken:
                out[c][pick][0] += 1
                out[c][pick][1] += c in later
    return out


def _choice_strength(picks, size, rounds=25):
    """How strongly a card is preferred over what it was picked from (a Plackett-Luce fit):
    in a pack, a card is chosen in proportion to its strength."""
    wins = Counter(p[3] for p in picks)
    seen = {c for p in picks for c in p[4]}
    strength = [1.0 if c in seen else 0.0 for c in range(size)]
    for _ in range(rounds):
        weight = [0.5] * size
        for p in picks:
            share = 1 / sum(strength[c] for c in p[4])
            for c in p[4]:
                weight[c] += share
        strength = [(wins[c] + 0.5) / weight[c] if c in seen else 0.0 for c in range(size)]
        top = max(strength)
        strength = [s / top for s in strength]
    return strength


def _lateness(seen, pick, alsa, colors):
    """How much later than usual each color's cards are still around, in picks."""
    out = dict.fromkeys(cards.WUBRG, 0.0)
    for c in seen:
        if alsa[c] is not None and len(colors[c]) == 1:
            out[colors[c]] += max(0, pick - alsa[c])
    return out


def _open_colors(picks, alsa, colors):
    """What pack 1 says about pack 3, which the same neighbor passes.

    Per color: the usual lateness at each pick, and after each pick how far the running
    total spreads and how much one such spread moves the supply of good cards in pack 3."""
    late = defaultdict(dict)
    supply = defaultdict(float)
    drafts = set()
    for draft, pack, pick, _taken, seen, *_ in picks:
        if pack == 0:
            late[draft][pick] = _lateness(seen, pick + 1, alsa, colors)
        elif pack == 2 and 1 <= pick < SEATS:
            drafts.add(draft)
            for c in seen:
                if alsa[c] is not None and len(colors[c]) == 1:
                    supply[draft, colors[c]] += max(0, SEATS - alsa[c])
    drafts = [d for d in drafts if len(late[d]) == 14]  # pick 1 is not in the data
    out = {}
    for color in cards.WUBRG:
        usual = sum(supply[d, color] for d in drafts) / len(drafts)
        total = dict.fromkeys(drafts, 0.0)
        rows = []
        for pick in range(1, 15):
            step = sum(late[d][pick][color] for d in drafts) / len(drafts)
            for d in drafts:
                total[d] += late[d][pick][color] - step
            spread = math.sqrt(sum(t * t for t in total.values()) / len(drafts))
            slope = (sum(t * supply[d, color] for d, t in total.items())
                     / len(drafts) / spread / usual) if spread else 0
            rows.append([round(step, 4), round(spread, 4), round(slope, 4)])
        out[color] = rows
    return out


def _pairs(games, skill, names):
    """(each card's, each pair of cards') win rate above what their drafters usually get."""
    size = len(names)
    usual = defaultdict(lambda: [0, 0])
    for g in games:
        t = usual[skill.get(g[0])]
        t[0] += 1
        t[1] += g[2]
    n, total = [0] * size, [0.0] * size
    pair_n, pair_total = [0] * (size * size), [0.0] * (size * size)
    for draft, _colors, won, deck, *_ in games:
        t = usual[skill.get(draft)]
        extra = won - t[1] / t[0]
        spells = [c for c in deck if names[c] not in BASICS]
        for i, a in enumerate(spells):
            n[a] += 1
            total[a] += extra
            row = a * size
            for b in spells[i + 1:]:
                pair_n[row + b] += 1
                pair_total[row + b] += extra
    alone = [t / k if k else 0.0 for t, k in zip(total, n)]
    together = []
    for a in range(size):
        together.append([])
        for b in range(a):
            prior = (alone[a] + alone[b]) / 2
            at = b * size + a
            together[a].append(round((pair_total[at] + prior * PAIR_PRIOR) / (pair_n[at] + PAIR_PRIOR), 4))
    return [round(x, 4) for x in alone], together


def _card_games(games, size):
    """[games, wins] per card: in the deck, opening hand, drawn later, seen at all, never seen,
    and seen at all by the deck's main colors."""
    kinds = {k: [[0, 0] for _ in range(size)] for k in ("gp", "oh", "gd", "gih", "gns")}
    by_colors = [defaultdict(lambda: [0, 0]) for _ in range(size)]
    for _draft, colors, won, deck, _copies, opening, drawn in games:
        seen = set(opening) | set(drawn)
        for kind, group in (("gp", deck), ("oh", opening), ("gd", drawn), ("gih", seen),
                            ("gns", set(deck) - seen)):
            table = kinds[kind]
            for c in group:
                table[c][0] += 1
                table[c][1] += won
        for c in seen:
            t = by_colors[c][colors]
            t[0] += 1
            t[1] += won
    return kinds, by_colors


def shape_of(names_and_copies, db_card):
    """Lands, mana rocks and creatures in a list of (card name, copies)."""
    out = {"lands": 0, "rocks": 0, "creatures": 0}
    for name, copies in names_and_copies:
        card = db_card(name)
        if card is None:
            continue
        out["lands"] += copies * card["land"]
        out["rocks"] += copies * card.get("rock", False)
        out["creatures"] += copies * ("Creature" in card["types"])
    return out


def _by_name(db):
    found = {}
    for card in db.cards.values():
        if not card["token"]:
            found.setdefault(_norm(card["name"]), card)
    return found


def build(draft_file, game_file, db):
    names, picks = read(draft_file, _parse_picks, "pack_card_")
    game_names, games = read(game_file, _parse_games, "deck_")
    if game_names != names:
        raise ValueError("the two files list different cards")
    size = len(names)
    known = _by_name(db)
    colors = [known[_norm(n)]["colors"] if _norm(n) in known else "" for n in names]

    order = _pick_order(picks, size)
    alsa = [o[1] for o in order]
    strong = [p for p in picks if p[6] >= STRONG_WR and p[7] >= STRONG_GAMES]
    strength = _choice_strength([p for p in strong if p[2] < 10], size)
    wheel = _wheel(picks, size)
    kinds, by_colors = _card_games(games, size)
    alone, together = _pairs(games, {p[0]: p[6] for p in picks}, names)

    decks, shape = defaultdict(lambda: [0, 0]), {k: defaultdict(lambda: [0, 0])
                                                 for k in ("lands", "rocks", "creatures")}
    for _draft, main, won, deck, copies, *_ in games:
        decks[main][0] += 1
        decks[main][1] += won
        if sum(copies) == 40:
            for kind, count in shape_of([(names[c], n) for c, n in zip(deck, copies)],
                                        lambda n: known.get(_norm(n))).items():
                shape[kind][count][0] += 1
                shape[kind][count][1] += won
    return {
        "from": min(p[8] for p in picks), "to": max(p[8] for p in picks),
        "drafts": len({p[0] for p in picks}), "games": len(games),
        "strong_drafts": len({p[0] for p in strong}),
        "cards": [{"name": names[c], "ata": order[c][0], "alsa": order[c][1], "picked": order[c][2],
                   "seen": order[c][3], "played": order[c][4], "strength": round(strength[c], 6),
                   "wheel": wheel[c], "alone": alone[c], "by_colors": by_colors[c],
                   **{k: t[c] for k, t in kinds.items()}} for c in range(size)],
        "together": together, "open": _open_colors(picks, alsa, colors),
        "decks": decks, "shape": shape,
    }


# ---- using -------------------------------------------------------------------


def rate(t, least=200):
    """Win rate of [games, wins], or no rate when there are too few games to say."""
    return {"games": t[0], "wr": t[1] / t[0] if t[0] >= least else None}


class Ratings:
    def __init__(self, data, db):
        self.data, self.db = data, db
        self.index = {_norm(c["name"]): i for i, c in enumerate(data["cards"])
                      if c["name"] not in BASICS}
        self.colors = [db_card["colors"] if db_card else "" for db_card in
                       map(_by_name(db).get, (_norm(c["name"]) for c in data["cards"]))]
        self.alsa = [c["alsa"] for c in data["cards"]]
        self.info = {k: data[k] for k in ("from", "to", "drafts", "games", "strong_drafts")}
        self.info["source"] = SOURCE

    def covers(self, event):
        return bool(event) and event.startswith(EVENT)

    def find(self, grp):
        """Index of a card, by name: the cube deals printings 17Lands lists under other ids."""
        return self.index.get(_norm(self.db.name(grp)))

    def card(self, grp):
        i = self.find(grp)
        return None if i is None else self.data["cards"][i]

    def wheel_chance(self, grp, pick):
        """How often the card comes back when passed at this pick of a pack."""
        card = self.card(grp)
        passed, back = card["wheel"][pick - 1] if card and pick <= len(card["wheel"]) else (0, 0)
        return back / passed if passed >= 50 else None

    def _fit(self, i, pool):
        """How much better decks with the cards in `pool` do when card i joins them."""
        mates = [m for m in pool if m != i]
        if len(mates) < 3:
            return None
        gain = 0.0
        for m in mates:
            both = self.data["together"][max(i, m)][min(i, m)]
            gain += both - self.data["cards"][m]["alone"]
        return gain / len(mates)

    def _main_colors(self, picks):
        """Our two most picked colors, once there are a few picks to go by."""
        count = Counter(color for g in picks for color in self.db.colors(g))
        top = [c for c, n in count.most_common(2) if n >= 3]
        return "".join(c for c in cards.WUBRG if c in top) if len(top) == 2 else None

    def _open(self, packs):
        """packs: {pick number: cards} of pack 1."""
        steps = [p for p in range(2, 16) if p in packs]
        if len(steps) < 4:
            return None
        out = []
        for color in cards.WUBRG:
            rows = self.data["open"][color]
            total = 0.0
            for pick in steps:
                known = [i for i in map(self.find, packs[pick]) if i is not None]
                usual = rows[pick - 2][0] * len(known) / max(1, len(packs[pick]))
                total += _lateness(known, pick, self.alsa, self.colors)[color] - usual
            _step, spread, slope = rows[steps[-1] - 2]
            z = max(-2.5, min(2.5, total / spread)) if spread else 0
            out.append({"color": color, "supply": z * slope})
        return sorted(out, key=lambda o: -o["supply"])

    def draft(self, draft):
        """What the live draft view shows; `draft` is the tracker's raw draft state."""
        if not self.covers(draft["event"]):
            return None
        picks = [g for p in draft["picks"] for g in p["picked"]]
        pool = [i for i in map(self.find, picks) if i is not None]
        main = self._main_colors(picks)
        pick = draft["pick_number"]
        found = {g: self.find(g) for g in draft["pack"]}
        total = sum(self.data["cards"][i]["strength"] for i in found.values() if i is not None)
        rows = {}
        for grp, i in found.items():
            if i is None:
                continue
            c = self.data["cards"][i]
            passed, back = c["wheel"][pick - 1] if pick <= len(c["wheel"]) else (0, 0)
            rows[grp] = {
                "gih": rate(c["gih"]), "ata": c["ata"], "alsa": c["alsa"], "picked": c["picked"],
                "in_colors": rate(c["by_colors"].get(main, [0, 0])) if main else None,
                "wheel": {"passed": passed, "p": back / passed if passed >= 50 else None},
                "strong": c["strength"] / total if total else None,
                "fit": self._fit(i, pool), "played": c["played"],
                "oh": rate(c["oh"]), "gd": rate(c["gd"]), "gns": rate(c["gns"]), "gp": rate(c["gp"]),
            }
        first = {p["pick_number"]: p["pack"] for p in draft["picks"] if p["pack_number"] == 1}
        if draft["pack_number"] == 1:
            first[pick] = draft["pack"]
        shape = {kind: [{"count": int(n), **rate(t, 500)} for n, t in
                        sorted(table.items(), key=lambda x: int(x[0])) if t[0] >= 500]
                 for kind, table in self.data["shape"].items()}
        decks = [{"colors": k, **rate(t)} for k, t in self.data["decks"].items() if len(k) == 2]
        return {"info": self.info, "cards": rows, "main": main, "open": self._open(first),
                "decks": sorted(decks, key=lambda d: -(d["wr"] or 0)), "shape": shape,
                "mine": shape_of([(g, 1) for g in picks], self.db.get)}

    # ---- you vs everyone ---------------------------------------------------

    def compare(self, picks, games):
        """Our picks against everyone's: per card, and whether early and late picks paid off."""
        picks = [p for p in picks if self.covers(p.get("event")) and p["picked"]]
        starts = {}
        for p in picks:
            starts[p["draft_id"]] = min(starts.get(p["draft_id"], math.inf), p["time"])
        order = sorted(starts, key=starts.get)
        played = defaultdict(list)  # draft -> its games: those before the next draft began
        for g in games:
            before = [d for d in order if starts[d] <= (g.get("start") or 0)]
            if before and self.covers(g.get("event_id")) and g["won"] is not None:
                played[before[-1]].append(
                    (g["won"], {self.find(x) for x in g["opening_hand"]}
                     | {self.find(d["grp"]) for d in g["drawn"]}))
        by_card = defaultdict(lambda: {"picks": [], "games": 0, "wins": 0})
        groups = {k: {"picks": 0, "games": 0, "wins": 0, "usual": 0.0} for k in ("early", "usual", "late")}
        for p in picks:
            for i in filter(lambda i: i is not None, map(self.find, p["picked"])):
                card = self.data["cards"][i]
                ahead = card["ata"] - p["pick_number"]
                group = groups["early" if ahead >= 2 else "late" if ahead <= -2 else "usual"]
                wins = [won for won, seen in played[p["draft_id"]] if i in seen]
                mine = by_card[i]
                mine["picks"].append(p["pick_number"])
                group["picks"] += 1
                for row in (mine, group):
                    row["games"] += len(wins)
                    row["wins"] += sum(wins)
                group["usual"] += len(wins) * card["gih"][1] / max(1, card["gih"][0])
        rows = []
        for i, mine in by_card.items():
            card = self.data["cards"][i]
            ata = sum(mine["picks"]) / len(mine["picks"])
            rows.append({"name": card["name"], "colors": self.colors[i], "taken": len(mine["picks"]),
                         "ata": ata, "their_ata": card["ata"], "ahead": card["ata"] - ata,
                         "games": mine["games"], "wins": mine["wins"], "gih": rate(card["gih"])})
        rows.sort(key=lambda r: -r["ahead"])
        for g in groups.values():
            g["wr"] = g["wins"] / g["games"] if g["games"] else None
            g["usual"] = g["usual"] / g["games"] if g["games"] else None
        return {"info": self.info, "cards": rows, "groups": groups, "drafts": len(order)}


def ratings_path():
    return os.path.join(paths.data_dir(), "ratings-powered-cube.json")


def load(db):
    if not os.path.exists(ratings_path()):
        return None
    with open(ratings_path(), encoding="utf-8") as f:
        return Ratings(json.load(f), db)


def main():
    files = {}
    for kind in ("draft", "game"):
        files[kind] = os.path.join(paths.data_dir(), "17lands-%s.csv.gz" % kind)
        if not os.path.exists(files[kind]):
            print("downloading 17Lands' public Powered Cube %s data" % kind, flush=True)
            urllib.request.urlretrieve(FILES % (kind, kind), files[kind] + ".part")
            os.replace(files[kind] + ".part", files[kind])
    print("working out ratings (about a minute)", flush=True)
    data = build(files["draft"], files["game"], cards.CardDB(paths.find_card_db()))
    with open(ratings_path() + ".part", "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(ratings_path() + ".part", ratings_path())
    for path in files.values():
        os.remove(path)
    print("saved", ratings_path())


if __name__ == "__main__":
    main()
