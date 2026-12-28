"""Draft ratings built from 17Lands' public data (CC BY 4.0), one file per set.

``python3 -m gnulligan.ratings TRK`` (or an Arena event id) downloads a set's draft and game
files and boils them down to one JSON file in the data folder. The server runs this by itself
the first time a set is drafted. Everything is kept at several levels of player win rate.
"""

import csv
import gzip
import io
import json
import math
import os
import random
import re
import shutil
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
import zlib
from array import array
from collections import Counter, defaultdict
from itertools import islice
from multiprocessing import Pool
from operator import itemgetter

from . import cards, paths
from .stats import BASICS, seats_of

SOURCE = "https://www.17lands.com/public_datasets"
INDEX = "https://www.17lands.com/api/public_datasets"
CARD_PAGE = "https://www.17lands.com/api/card_data"
PERIODS = ("ALL_TIME", "ALL_EXCEPT_FIRST_WEEK", "LAST_TWO_EVENTS", "LATEST_EVENT",  # 17Lands' own
           "LAST_TWO_WEEKS", "LAST_WEEK", "LAST_DAY", "FIRST_WEEK")
PAGE_COLUMNS = {  # in the CSV of 17Lands' card data page -> in its data
    "Name": "name", "ALSA": "avg_seen", "# Picked": "pick_count", "ATA": "avg_pick",
    "# GP": "game_count", "% GP": "play_rate", "GP WR": "win_rate",
    "# OH": "opening_hand_game_count", "OH WR": "opening_hand_win_rate",
    "# GD": "drawn_game_count", "GD WR": "drawn_win_rate",
    "# GIH": "ever_drawn_game_count", "GIH WR": "ever_drawn_win_rate",
    "# GNS": "never_drawn_game_count", "GNS WR": "never_drawn_win_rate"}
VERSION = 2  # of the ratings file
NO_DATA = 3  # exit code when 17Lands has nothing for a set
OLD_NAMES = {"user_match_win_rate_bucket": "user_game_win_rate_bucket",
             "user_n_matches_bucket": "user_n_games_bucket"}
LEVELS = (0, 0.5, 0.52, 0.54, 0.56, 0.58, 0.6, 0.62, 0.64)  # least win rate of the players counted
DEFAULT_LEVEL = 0.6
LEVEL_GAMES = 50  # above level 0, only players with this many games: a few games say little
LEVEL_DRAFTS = 500  # a level with fewer drafts is left out
PAIR_PRIOR = 50  # games' worth of pull toward the two cards' own average (best on held-out drafts)
BIGGEST = 100_000_000  # bytes of draft data; of a bigger file only a share of the drafts is used
WORKERS = max(1, (os.cpu_count() or 2) // 2)


def dataset_of(event):
    """(17Lands set name, kind of draft) an Arena draft event belongs to, or None.

    Best of one, best of three and Quick Draft share the Premier Draft data."""
    if not event:
        return None
    # This Arena Direct is a Powered Cube draft; TRK is only the prize.
    if event.startswith(("CubeDraft_Powered", "ArenaDirect_TRK_Play_Draft")):
        return ("Powered Cube", "Premier")
    m = re.match(r"(?!Cube)\w*?Draft_([A-Z0-9]{3,4})(?:_|$)", event)
    return (m.group(1), "PickTwo" if "PickTwo" in event else "Premier") if m else None


def against_bots(event):
    return bool(event) and event.startswith("QuickDraft")


csv.field_size_limit(1 << 30)


def _chunks(lines, size=2000):
    while chunk := list(islice(lines, size)):
        yield chunk


def _nonzero(cells):
    return array("H", [i for i, x in enumerate(cells) if x not in ("0", "0.0", "")])


def _columns(header, prefix):
    """A getter of a row's cells for one kind of per-card column, and the card names, sorted:
    not every file has its columns in the same order."""
    at = sorted((i for i, name in enumerate(header) if name.startswith(prefix)), key=header.__getitem__)
    return itemgetter(*at), [header[i][len(prefix):] for i in at]


def _kept(draft_id, share):
    return share >= 100 or zlib.crc32(draft_id.encode()) % 100 < share


def _parse_picks(job):
    """(draft, pack, pick, cards taken, cards in the pack, how often each taken card was played,
    drafter's win rate, drafter's games, date); packs and picks count from 0."""
    header, lines, share = job
    col = {name: i for i, name in enumerate(header)}
    where, names = _columns(header, "pack_card_")
    index = {name: i for i, name in enumerate(names)}
    out = []
    for row in csv.reader(lines):
        # The tar archives end in padding.
        if len(row) < len(header) or not _kept(row[col["draft_id"]], share):
            continue
        taken, played = [], []
        for pick, rate_column in (("pick", "pick_maindeck_rate"), ("pick_2", "pick_2_maindeck_rate")):
            name = row[col[pick]] if pick in col else ""
            if name in index:
                taken.append(index[name])
                played.append(float(row[col[rate_column]] or 0) if rate_column in col else 0.0)
        if taken:
            out.append((row[col["draft_id"]], int(row[col["pack_number"]]), int(row[col["pick_number"]]),
                        tuple(taken), _nonzero(where(row)), tuple(played),
                        float(row[col["user_game_win_rate_bucket"]] or 0),
                        int(row[col["user_n_games_bucket"]] or 0), row[col["draft_time"]][:10]))
    return out


def _parse_games(job):
    header, lines, share = job
    col = {name: i for i, name in enumerate(header)}
    columns = {p: _columns(header, p) for p in ("deck_", "opening_hand_", "drawn_")}
    where, names = columns["deck_"]
    if any(c[1] != names for c in columns.values()):
        raise ValueError("card columns differ")
    out = []
    for row in csv.reader(lines):
        # The tar archives end in padding.
        if len(row) < len(header) or not _kept(row[col["draft_id"]], share):
            continue
        copies = where(row)
        deck = _nonzero(copies)
        colors = row[col["main_colors"]] if "main_colors" in col else ""  # not in the oldest set
        out.append((row[col["draft_id"]], colors, row[col["won"]] == "True", deck,
                    array("B", [min(255, int(float(copies[i]))) for i in deck]),
                    _nonzero(columns["opening_hand_"][0](row)), _nonzero(columns["drawn_"][0](row))))
    return out


def read(path, parse, prefix, share=100):
    """(card names, parsed rows) of one gzipped public data file."""
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        header = next(csv.reader(f))
        # The oldest files are wrapped in a tar archive (whose first 512 bytes come before the
        # header) and have the players' match win rate.
        header = [OLD_NAMES.get(name, name) for name in [header[0].rsplit("\0", 1)[-1], *header[1:]]]
        rows = []
        with Pool(WORKERS) as pool:
            for part in pool.imap(parse, ((header, chunk, share) for chunk in _chunks(f))):
                rows += part
    return _columns(header, prefix)[1], rows


# ---- building ----------------------------------------------------------------


def _norm(name):
    # Arena's database writes some names without their accents: Lorien, Khazad-dum.
    plain = "".join(c for c in unicodedata.normalize("NFD", name) if not unicodedata.combining(c))
    return plain.lower().split(" // ")[0]


def _add(a, b):
    """a + b for counters nested in lists and dicts."""
    if isinstance(a, dict):
        return {k: _add(a[k], b[k]) if k in a and k in b else a.get(k, b.get(k)) for k in a.keys() | b.keys()}
    if isinstance(a, list):
        return [_add(x, y) for x, y in zip(a, b)]
    return a + b


def _pick_order(picks, size, first_weight):
    """[weight, sum] per card of the pick it was taken at, the last pick it was seen at, and
    how often it was played. Older files leave out every first pick of pack 1; `first_weight`
    is then 1.5, so the first picks of the other two packs stand in for it."""
    last = {}
    ata, alsa, played = ([[0, 0.0] for _ in range(size)] for _ in range(3))
    for draft, pack, pick, taken, seen, maindeck, *_ in picks:
        for c in seen:
            key = (draft, pack, c)
            if last.get(key, -1) < pick:
                last[key] = pick
        weight = first_weight if pick == 0 else 1
        for c, share in zip(taken, maindeck):
            ata[c][0] += weight
            ata[c][1] += weight * (pick + 1)
            played[c][0] += 1
            played[c][1] += share
    for (_draft, _pack, c), pick in last.items():
        weight = first_weight if pick == 0 else 1
        alsa[c][0] += weight
        alsa[c][1] += weight * (pick + 1)
    return {"ata": ata, "alsa": alsa, "played": played}


def _wheel(picks, size, seats, rounds):
    """For each card and pick that can wheel: [times passed, times it came back]."""
    packs = {(p[0], p[1], p[2]): p[4] for p in picks if p[2] >= seats}
    out = [[[0, 0] for _ in range(rounds - seats)] for _ in range(size)]
    for draft, pack, pick, taken, seen, *_ in picks:
        later = packs.get((draft, pack, pick + seats))
        if later is None:
            continue
        for c in seen:
            if c not in taken:
                out[c][pick][0] += 1
                out[c][pick][1] += c in later
    return out


# ---- what players at a level take --------------------------------------------


def _choices(p):
    """(card taken, cards it was picked from) of a pick; two of them in Pick-Two drafts."""
    left = list(p[4])
    for c in p[3]:
        if c in left and len(left) > 1:
            yield c, list(left)
            left.remove(c)


def _choice_strength(choices, size, rounds=15):
    """How strongly a card is preferred over what it was picked from (a Plackett-Luce fit):
    in a pack, a card is chosen in proportion to its strength."""
    wins = Counter(c for c, _pack in choices)
    seen = {c for _c, pack in choices for c in pack}
    strength = [1.0 if c in seen else 0.0 for c in range(size)]
    for _ in range(rounds):
        weight = [0.5] * size
        for _c, pack in choices:
            share = 1 / sum(strength[c] for c in pack)
            for c in pack:
                weight[c] += share
        strength = [(wins[c] + 0.5) / weight[c] if c in seen else 0.0 for c in range(size)]
        top = max(strength)
        strength = [s / top for s in strength]
    return strength


def _stage(pack_number, before):
    """The part of a draft a pick is in, by pack (from 1) and cards already taken from it."""
    if pack_number == 1:
        return "1.%d" % ((before >= 4) + (before >= 9))
    return "%d.%d" % (min(pack_number, 3), before >= 7)


def _features(c, strength, pool, top, colors, alone, together):
    """What makes players take a card: its strength (log), its fit with the picks so far, its
    colors outside our two main ones, and its own win rate (already part of the fit)."""
    fit = _fit(c, pool, alone, together)
    off = sum(color not in top for color in colors[c])
    return (math.log(max(strength[c], 1e-6)), 20 * (fit or 0), off, 20 * alone[c])


def _fit(c, pool, alone, together):
    """How much better decks with the cards in `pool` do when card c joins them."""
    mates = [m for m in pool if m != c]
    if len(mates) < 3:
        return None
    return sum(together[max(c, m)][min(c, m)] - alone[m] for m in mates) / len(mates)


def _top_colors(count, picks):
    return {c for c, _n in count.most_common(2)} if picks >= 3 else set(cards.WUBRG)


def _situations(drafts, strength, per_pick, colors, alone, together):
    """(stage, features of each card, index of the one taken) for every pick of some drafts."""
    for picks in drafts:
        pool, count = [], Counter()
        for p in sorted(picks, key=lambda p: (p[1], p[2])):
            top = _top_colors(count, len(pool))
            for taken, pack in _choices(p):
                stage = _stage(p[1] + 1, p[2] * per_pick) if len(pool) >= 3 else "1.0"
                yield stage, [_features(c, strength, pool, top, colors, alone, together) for c in pack], pack.index(taken)
            for c in p[3]:
                pool.append(c)
                count.update(colors[c])


def _learn_choice(job):
    """Card strengths and weights of the features at one level, and how often the drafts held
    back from both had their pick on top and among the top three."""
    drafts, per_pick, colors, alone, together = job
    test, rest = drafts[: len(drafts) // 6][:800], drafts[len(drafts) // 6:]
    strength = _choice_strength([c for d in rest for p in d if p[2] * per_pick < 10 for c in _choices(p)],
                                len(colors))
    stages = defaultdict(list)
    for stage, features, taken in _situations(rest[:1500], strength, per_pick, colors, alone, together):
        stages[stage].append((features, taken))
    weights = {}
    for stage, rows in stages.items():
        w, squares = [1.0, 0.0, 0.0, 0.0], [1e-6] * 4
        for _ in range(4):
            for start in range(0, len(rows), 50):
                step = [0.0] * 4
                batch = rows[start:start + 50]
                for features, taken in batch:
                    share = _shares(features, w)
                    for k in range(4):
                        step[k] += features[taken][k] - sum(s * f[k] for s, f in zip(share, features))
                for k in range(4):
                    step[k] /= len(batch)
                    squares[k] += step[k] ** 2
                    w[k] += 0.3 * step[k] / math.sqrt(squares[k])
        weights[stage] = [round(x, 3) for x in w]
    first = third = tested = 0
    for stage, features, taken in _situations(test, strength, per_pick, colors, alone, together):
        share = _shares(features, weights.get(stage, (1, 0, 0, 0)))
        better = sum(s > share[taken] for s in share)
        tested += 1
        first += better == 0
        third += better < 3
    return {"strength": [round(s, 6) for s in strength], "weights": weights,
            "top1": round(first / tested, 3), "top3": round(third / tested, 3)}


def _shares(features, weights):
    """Chance of each card being taken."""
    score = [sum(w * f for w, f in zip(weights, card)) for card in features]
    best = max(score)
    odds = [math.exp(s - best) for s in score]
    total = sum(odds)
    return [o / total for o in odds]


def _lateness(seen, pick, alsa, colors):
    """How much later than usual each color's cards are still around, in picks."""
    out = dict.fromkeys(cards.WUBRG, 0.0)
    for c in seen:
        if alsa[c] is not None and len(colors[c]) == 1:
            out[colors[c]] += max(0, pick - alsa[c])
    return out


def _open_colors(picks, alsa, colors, seats, rounds):
    """What pack 1 says about pack 3, which the same neighbor passes.

    Per color: the usual lateness at each pick, and after each pick how far the running
    total spreads and how much one such spread moves the supply of good cards in pack 3."""
    late = defaultdict(dict)
    supply = defaultdict(float)
    drafts = set()
    for draft, pack, pick, _taken, seen, *_ in picks:
        if pack == 0:
            late[draft][pick] = _lateness(seen, pick + 1, alsa, colors)
        elif pack == 2 and 1 <= pick < seats:
            drafts.add(draft)
            for c in seen:
                if alsa[c] is not None and len(colors[c]) == 1:
                    supply[draft, colors[c]] += max(0, seats - alsa[c])
    drafts = [d for d in drafts if all(pick in late[d] for pick in range(1, rounds))]
    out = {}
    for color in cards.WUBRG:
        usual = sum(supply[d, color] for d in drafts) / len(drafts) or 1
        total = dict.fromkeys(drafts, 0.0)
        rows = []
        for pick in range(1, rounds):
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


def _band(win_rate, games):
    """Index of the highest level a player reaches."""
    if games < LEVEL_GAMES:
        return 0
    return max(i for i, level in enumerate(LEVELS) if win_rate >= level - 1e-6)


def build(draft_file, game_file, db, seats, share=100):
    names, picks = read(draft_file, _parse_picks, "pack_card_", share)
    game_names, games = read(game_file, _parse_games, "deck_", share)
    if game_names != names:
        raise ValueError("the two files list different cards")
    size = len(names)
    known = _by_name(db)
    colors = [known[_norm(n)]["colors"] if _norm(n) in known else "" for n in names]
    per_pick = 2 if sum(len(p[3]) == 2 for p in picks) > len(picks) / 2 else 1
    picks = [p for p in picks if len(p[3]) <= per_pick]  # a few rows of other drafts have two
    rounds = max(p[2] for p in picks) + 1
    first_weight = 1 if any(p[1] == p[2] == 0 for p in picks) else 1.5

    # Count each band of players on its own; a level is the sum of its band and those above.
    band = {p[0]: _band(p[6], p[7]) for p in picks}
    band_picks, band_games = [[] for _ in LEVELS], [[] for _ in LEVELS]
    for p in picks:
        band_picks[band[p[0]]].append(p)
    for g in games:
        if g[0] in band:
            band_games[band[g[0]]].append(g)
    levels, total = {}, None
    for i in reversed(range(len(LEVELS))):
        kinds, by_colors = _card_games(band_games[i], size)
        decks, shape = _decks(band_games[i], names, known)
        counts = {**_pick_order(band_picks[i], size, first_weight), **kinds, "by_colors": by_colors,
                  "wheel": _wheel(band_picks[i], size, seats, rounds), "decks": decks, "shape": shape,
                  "drafts": len({p[0] for p in band_picks[i]}), "games": len(band_games[i])}
        total = counts if total is None else _add(total, counts)
        if total["drafts"] >= LEVEL_DRAFTS or i == 0:
            levels[LEVELS[i]] = total

    alone, together = _pairs(games, {p[0]: p[6] for p in picks}, names)
    by_draft = defaultdict(list)
    for p in picks:
        by_draft[p[0]].append(p)
    jobs = []
    for level in levels:
        ids = sorted(d for d, b in band.items() if LEVELS[b] >= level)
        ids = random.Random(1).sample(ids, min(len(ids), 6000))
        jobs.append(([by_draft[d] for d in ids], per_pick, colors, alone, together))
    with Pool(min(WORKERS, len(jobs))) as pool:
        learned = pool.map(_learn_choice, jobs, chunksize=1)

    mean = lambda t: round(t[1] / t[0], 3) if t[0] else None
    out = {}
    for (level, t), choice in zip(levels.items(), learned):
        out[str(level)] = {
            "drafts": t["drafts"], "games": t["games"], "decks": t["decks"], "shape": t["shape"],
            "weights": choice["weights"], "top1": choice["top1"], "top3": choice["top3"],
            "cards": [{"ata": mean(t["ata"][c]), "alsa": mean(t["alsa"][c]), "picked": t["played"][c][0],
                       "played": mean(t["played"][c]), "strength": choice["strength"][c],
                       "wheel": t["wheel"][c], "by_colors": t["by_colors"][c],
                       **{k: t[k][c] for k in ("gp", "oh", "gd", "gih", "gns")}} for c in range(size)]}
    alsa = [mean(t) for t in levels[0]["alsa"]]
    return {
        "from": min(p[8] for p in picks), "to": max(p[8] for p in picks),
        "seats": seats, "per_pick": per_pick, "names": names, "alone": alone, "together": together,
        "alsa": alsa, "open": _open_colors(picks, alsa, colors, seats, rounds), "levels": out,
    }


def _decks(games, names, known):
    """[games, wins] by the deck's main colors, and by its lands, mana rocks and creatures."""
    decks = defaultdict(lambda: [0, 0])
    shape = {k: defaultdict(lambda: [0, 0]) for k in ("lands", "rocks", "creatures")}
    for _draft, main, won, deck, copies, *_ in games:
        rows = [decks[main]]
        if sum(copies) == 40:
            rows += [shape[kind][count] for kind, count in shape_of(
                [(names[c], n) for c, n in zip(deck, copies)], lambda n: known.get(_norm(n))).items()]
        for t in rows:
            t[0] += 1
            t[1] += won
    return decks, shape


# ---- using -------------------------------------------------------------------


def rate(t, least=200):
    """Win rate of [games, wins], or no rate when there are too few games to say."""
    return {"games": t[0], "wr": t[1] / t[0] if t[0] >= least else None}


def read_card_page(text):
    """{card name: numbers} from the CSV that 17Lands' card data page exports."""
    rows = list(csv.DictReader(text.lstrip("\ufeff").splitlines()))
    if not rows or not {"Name", "ATA", "ALSA", "# GIH", "GIH WR"} <= rows[0].keys():
        raise ValueError("This isn't a card data CSV from 17Lands with every column checked.")

    def number(row, column):
        value = (row.get(column) or "").strip("%p").replace(",", "")
        return float(value) if value else None

    out = {}
    for row in rows:
        ata, alsa = number(row, "ATA"), number(row, "ALSA")
        if ata is None or alsa is None or row["Name"] in BASICS:
            continue
        card = {"ata": ata, "alsa": alsa, "picked": int(number(row, "# Picked") or 0), "wheel": [], "by_colors": {}}
        for key, column in (("gp", "GP"), ("oh", "OH"), ("gd", "GD"), ("gih", "GIH"), ("gns", "GNS")):
            games, wr = number(row, "# " + column), number(row, column + " WR")
            card[key] = [int(games), games * wr / 100] if games and wr is not None else [0, 0]
        share = number(row, "% GP")
        card["played"] = share / 100 if share is not None else None
        out[row["Name"]] = card
    return out


def _least_squares(rows, wanted):
    """Weights w that bring sum(w * row) closest to the wanted value of each row."""
    size = len(rows[0])
    m = [[sum(r[a] * r[b] for r in rows) + (1e-6 if a == b else 0) for b in range(size)]
         + [sum(r[a] * y for r, y in zip(rows, wanted))] for a in range(size)]
    for k in range(size):
        best = max(range(k, size), key=lambda i: abs(m[i][k]))
        m[k], m[best] = m[best], m[k]
        for i in range(size):
            if i != k:
                times = m[i][k] / m[k][k]
                m[i] = [x - times * y for x, y in zip(m[i], m[k])]
    return [m[k][size] / m[k][k] for k in range(size)]


def _mean_wr(cards_):
    rates = [c["gih"][1] / c["gih"][0] for c in cards_ if c["gih"][0] >= 200]
    return sum(rates) / len(rates) if rates else 0


class Ratings:
    def __init__(self, data, db, fill=None, chosen=None, period=None, dates=None):
        """fill and chosen are read_card_page()'s cards. Cards the public data lacks come from
        either; `chosen`, for the time period picked, also replaces the other cards' numbers."""
        self.data, self.db = data, db
        self.key = tuple(data["key"])
        old = {_norm(n) for n in data["names"]}
        self.pages = [{_norm(n): {"name": n, **c} for n, c in (page or {}).items()} for page in (fill, chosen)]
        self.chosen, self.period, self.dates = self.pages[1], period, dates or {}
        self.new = {n: c for page in self.pages for n, c in page.items() if n not in old}
        self.first_new = len(data["names"])
        if self.new:
            # Their pairings aren't known: they count as neither good nor bad with any card.
            new = len(self.new)
            data["names"] = data["names"] + [c["name"] for c in self.new.values()]
            data["alsa"] = data["alsa"] + [c["alsa"] for c in self.new.values()]
            row = data["alone"] + [0.0] * new
            data["together"] = data["together"] + [row] * new
            data["alone"] = row
        self.index = {_norm(n): i for i, n in enumerate(data["names"]) if n not in BASICS}
        known = _by_name(db)
        self.colors = [known[_norm(n)]["colors"] if _norm(n) in known else "" for n in data["names"]]
        self.set_level(DEFAULT_LEVEL)

    def set_level(self, least):
        """Count only players who win at least this often, or the nearest level below with data."""
        levels = sorted(self.data["levels"], key=float)
        level = max((x for x in levels if float(x) <= least + 1e-6), key=float, default=levels[0])
        self.at = self.data["levels"][level]
        self.cards = [{"name": n, "alone": a, **c} for n, a, c in
                      zip(self.data["names"], self.data["alone"], self.at["cards"])]
        self.strength = [c["strength"] for c in self.cards]
        gap = self._add_pages() if any(self.pages) else 0
        self.info = {
            "key": "/".join(self.key), "period": self.period, "shown": bool(self.chosen),
            "periods": [{"name": p, "date": self.dates.get(p)} for p in PERIODS],
            "imported": {"date": self.dates.get(usual_period(self.key)), "cards": len(self.new), "gap": gap}
            if self.new and not self.chosen else None,
            "set": self.key[0], "from": self.data["from"], "to": self.data["to"], "source": SOURCE,
            "drafts": self.at["drafts"], "games": self.at["games"], "top1": self.at["top1"],
            "top3": self.at["top3"], "level": float(level),
            "levels": [{"min": float(x), "drafts": self.data["levels"][x]["drafts"]} for x in levels]}

    def _add_pages(self):
        """Bring in the card pages. Returns how much higher the chosen players' win rates run
        than the page's, which count everyone.

        How pick order and win rate go with strength is learned from the public data. In a test on
        hidden cards it explained 94% of the differences in strength. A card's change since the
        public data counts half: on later Star Trek drafts that predicted the pick best (56.0%
        right, 55.4% without; going by the page alone 50.4%)."""
        everyone = self.data["levels"]["0"]["cards"]

        def features(card, usual):
            games, wins = card["gih"]
            wr = 20 * (wins / games - usual) if games >= 200 else 0
            return [1, card["ata"], card["ata"] ** 2, card["alsa"], wr]

        usual = _mean_wr(everyone)
        known = [(features(c, usual), math.log(max(s, 1e-6))) for n, c, s in
                 zip(self.data["names"], everyone, self.strength) if c["ata"] and c["alsa"] and n not in BASICS]
        weights = _least_squares(*zip(*known))

        def expected(card, usual):
            return sum(w * f for w, f in zip(weights, features(card, usual)))

        # Cards on both lists tell what is usual on a page, and at the chosen level.
        old = {_norm(c["name"]): i for i, c in enumerate(self.cards)}
        page = self.chosen or self.pages[0]
        gap = _mean_wr([self.cards[i] for n, i in old.items() if n in page]) - _mean_wr(
            [c for n, c in page.items() if n in old])
        page_usual = [_mean_wr([c for n, c in page.items() if n in old]) for page in self.pages]
        for name, card in self.new.items():
            strength = math.exp(min(0, expected(card, page_usual[name in self.chosen])))
            self.cards.append({"alone": 0.0, "strength": strength, **card})
            self.strength.append(strength)
        for name, card in self.chosen.items():
            i = old.get(name)
            if i is None:
                continue
            if everyone[i]["ata"] and everyone[i]["alsa"]:
                self.strength[i] *= math.exp((expected(card, page_usual[1]) - expected(everyone[i], usual)) / 2)
            self.cards[i] = {**self.cards[i], **card, "wheel": self.cards[i]["wheel"],
                             "by_colors": everyone[i]["by_colors"], "strength": self.strength[i]}
        return gap

    def covers(self, event):
        return dataset_of(event) == self.key

    def find(self, grp):
        """Index of a card, by name: Arena may deal printings 17Lands lists under other ids."""
        return self.index.get(_norm(self.db.name(grp)))

    def card(self, grp):
        i = self.find(grp)
        return None if i is None else self.cards[i]

    def wheel_chance(self, grp, pick):
        """How often the card comes back when passed at this pick of a pack."""
        card = self.card(grp)
        passed, back = card["wheel"][pick - 1] if card and pick <= len(card["wheel"]) else (0, 0)
        return back / passed if passed >= 50 else None

    def _mates(self, i, pool):
        """The picks card i does best with: [name, win rate above the card's usual]."""
        own = self.cards[i]["alone"]
        gains = [(self.data["together"][max(i, m)][min(i, m)] - own, self.cards[m]["name"])
                 for m in set(pool) if m != i]
        return [[name, gain] for gain, name in sorted(gains, reverse=True)[:3] if gain >= 0.01]

    def rows(self, pack, pack_number, pick, picks, bots=False):
        """What we know about each card of a pack, given the cards picked before it.
        Bots pick differently from people, so against them there is no wheel chance."""
        found = {g: i for g in pack if (i := self.find(g)) is not None}
        if not found:
            return {}
        pool = [i for i in map(self.find, picks) if i is not None]
        main = self._main_colors(picks)
        top = _top_colors(Counter(color for g in picks for color in self.db.colors(g)), len(picks))
        stage = _stage(pack_number, (pick - 1) * self.data["per_pick"]) if len(pool) >= 3 else "1.0"
        alone, together = self.data["alone"], self.data["together"]
        share = _shares([_features(i, self.strength, pool, top, self.colors, alone, together)
                         for i in found.values()], self.at["weights"].get(stage, (1, 0, 0, 0)))
        rows = {}
        for (grp, i), strong in zip(found.items(), share):
            c = self.cards[i]
            passed, back = c["wheel"][pick - 1] if pick <= len(c["wheel"]) and not bots else (0, 0)
            rows[grp] = {
                "gih": rate(c["gih"]), "ata": c["ata"], "alsa": c["alsa"], "picked": c["picked"],
                "in_colors": rate(c["by_colors"].get(main, [0, 0])) if main else None,
                "wheel": {"passed": passed, "p": back / passed if passed >= 50 else None},
                "imported": i >= self.first_new and not self.chosen,
                "fit": _fit(i, pool, alone, together) if i < self.first_new else None,
                "mates": self._mates(i, pool) if i < self.first_new else [],
                "off": [color for color in self.colors[i] if color not in top], "played": c["played"],
                "oh": rate(c["oh"]), "gd": rate(c["gd"]), "gns": rate(c["gns"]), "gp": rate(c["gp"]),
                "strong": strong,
            }
        return rows

    def top(self, *args, n=3):
        """The n best rows, best first, as [{"id": card, **row}]."""
        rows = self.rows(*args)
        return [{"id": g, **rows[g]} for g in sorted(rows, key=lambda g: -rows[g]["strong"])[:n]]

    def deck(self, main, side):
        """The numbers of a finished deck's cards; "in_colors" is for the main deck's two main colors."""
        colors = self._main_colors(main)
        rows = {}
        for grp in {*main, *side}:
            i = self.find(grp)
            if i is not None:
                c = self.cards[i]
                rows[grp] = {**{k: rate(c[k]) for k in ("gih", "oh", "gd", "gns")},
                             "in_colors": rate(c["by_colors"].get(colors, [0, 0])) if colors else None,
                             "ata": c["ata"], "alsa": c["alsa"], "played": c["played"],
                             "imported": i >= self.first_new and not self.chosen}
        return {"info": self.info, "main": colors, "cards": rows}

    def _main_colors(self, picks):
        """Our two most picked colors, once there are a few picks to go by."""
        count = Counter(color for g in picks for color in self.db.colors(g))
        top = [c for c, n in count.most_common(2) if n >= 3]
        return "".join(c for c in cards.WUBRG if c in top) if len(top) == 2 else None

    def _open(self, packs):
        """packs: {pick number: cards} of pack 1."""
        steps = [p for p in range(2, len(self.data["open"]["W"]) + 2) if p in packs]
        if len(steps) < 4:
            return None
        out = []
        for color in cards.WUBRG:
            rows = self.data["open"][color]
            total = 0.0
            for pick in steps:
                known = [i for i in map(self.find, packs[pick]) if i is not None]
                usual = rows[pick - 2][0] * len(known) / max(1, len(packs[pick]))
                total += _lateness(known, pick, self.data["alsa"], self.colors)[color] - usual
            _step, spread, slope = rows[steps[-1] - 2]
            z = max(-2.5, min(2.5, total / spread)) if spread else 0
            out.append({"color": color, "supply": z * slope})
        return sorted(out, key=lambda o: -o["supply"])

    def draft(self, draft):
        """What the live draft view shows; `draft` is the tracker's raw draft state."""
        picks = [g for p in draft["picks"] for g in p["picked"]]
        pick = draft["pick_number"]
        main = self._main_colors(picks)
        rows = self.rows(draft["pack"], draft["pack_number"], pick, picks, against_bots(draft["event"]))
        first = {p["pick_number"]: p["pack"] for p in draft["picks"] if p["pack_number"] == 1}
        if draft["pack_number"] == 1:
            first[pick] = draft["pack"]
        shape = {kind: [{"count": int(n), **rate(t, 500)} for n, t in
                        sorted(table.items(), key=lambda x: int(x[0])) if t[0] >= 500]
                 for kind, table in self.at["shape"].items()}
        decks = [{"colors": k, **rate(t)} for k, t in self.at["decks"].items() if len(k) == 2]
        return {"info": self.info, "bots": against_bots(draft["event"]), "cards": rows, "main": main, "open": self._open(first),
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
                card = self.cards[i]
                if card["ata"] is None:
                    continue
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
            card = self.cards[i]
            ata = sum(mine["picks"]) / len(mine["picks"])
            rows.append({"name": card["name"], "colors": self.colors[i], "taken": len(mine["picks"]),
                         "ata": ata, "their_ata": card["ata"], "ahead": card["ata"] - ata,
                         "games": mine["games"], "wins": mine["wins"], "gih": rate(card["gih"])})
        rows.sort(key=lambda r: -r["ahead"])
        for g in groups.values():
            g["wr"] = g["wins"] / g["games"] if g["games"] else None
            g["usual"] = g["usual"] / g["games"] if g["games"] else None
        return {"info": self.info, "cards": rows, "groups": groups, "drafts": len(order)}


def ratings_path(key):
    return os.path.join(paths.data_dir(), "ratings-%s.json" % "-".join(key).replace(" ", "-"))


def load(key, db, period=None):
    """A set's ratings, or None if they aren't built. period: whose card page numbers to show,
    or None for the public data's."""
    if key is None or not os.path.exists(ratings_path(key)):
        return None
    with open(ratings_path(key), encoding="utf-8") as f:
        data = json.load(f)
    if data.get("version") != VERSION:
        return None
    pages, dates = {}, {}
    for p in PERIODS:
        path = page_path(key, p)
        if os.path.exists(path):
            dates[p] = time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(path)))
            if p in (period, usual_period(key)):
                with open(path, encoding="utf-8") as f:
                    pages[p] = read_card_page(f.read())
    return Ratings(data, db, pages.get(usual_period(key)), pages.get(period), period, dates)


def usual_period(key):
    """The card page's period to get when none is picked. A cube changes between its runs."""
    return "LATEST_EVENT" if "Cube" in key[0] else "ALL_TIME"


def fetch_card_page(key, period):
    """The CSV that 17Lands' card data page would export for a set, made from the one request
    the page itself makes. Only for when the user asks: 17Lands discourages automated use."""
    query = {"expansion": "Cube - Powered" if key[0] == "Powered Cube" else key[0], "event_type": key[1] + "Draft",
             "time_period": period}
    with _get(CARD_PAGE + "?" + urllib.parse.urlencode(query)) as f:
        found = json.load(f)["data"]
    if not found:
        raise ValueError("17Lands has no card data for this set and time period.")
    text = io.StringIO()
    out = csv.writer(text)
    out.writerow(PAGE_COLUMNS)
    for card in found:
        row = []
        for column, field in PAGE_COLUMNS.items():
            value = card.get(field)
            row.append("" if value is None else "%.2f%%" % (100 * value) if field.endswith("_rate") else value)
        out.writerow(row)
    return text.getvalue()


def page_path(key, period):
    return "%s-card-page-%s.csv" % (ratings_path(key)[:-len(".json")], period)


def import_card_page(rated, text, period, saved=None):
    """Save a CSV from 17Lands' card data page to go with a set's ratings. saved: when it was
    exported, if not now; the file's time tells how old the data is."""
    names = {_norm(n) for n in read_card_page(text)}
    old = {_norm(n) for n in rated.data["names"][:rated.first_new]} - {_norm(n) for n in BASICS}
    if len(names & old) < len(names) / 2:
        raise ValueError("Most cards in this file aren't in %s. Is it for another set?" % rated.key[0])
    path = page_path(rated.key, period)
    with open(path + ".part", "w", encoding="utf-8") as f:
        f.write(text)
    if saved:
        os.utime(path + ".part", (saved, saved))
    os.replace(path + ".part", path)


def _get(url):
    # The file host turns away Python's default client name.
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": "draft-ratings/1.0"}), timeout=60)


def _files(key):
    """17Lands' entry in its list of public files for a set, or None. Some sets are only out
    for one kind of draft; another kind is better than nothing."""
    with _get(INDEX) as f:
        found = {d["event_type"]: d for d in json.load(f)
                 if d["expansion"] == key[0] and {"draft", "game"} <= d["urls"].keys()}
    kinds = ["PremierDraft", "PremierDraftCombined", "TradDraft", "PickTwoDraft"]
    if key[1] == "PickTwo":
        kinds.insert(0, "PickTwoDraft")
    return next((found[k] for k in kinds if k in found), None)


def update(event):
    """Build the ratings for an event's set unless they are up to date. False: no data for it."""
    key = dataset_of(event)
    entry = _files(key) if key else None
    if entry is None:
        return False
    path = ratings_path(key)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
        if old.get("version") == VERSION and old["updated"] == entry["last_updated"]:
            return True
    files = {}
    try:
        for kind in ("draft", "game"):
            files[kind] = "%s.%s.gz" % (path, kind)
            print("downloading", entry["urls"][kind], flush=True)
            with _get(entry["urls"][kind]) as f, open(files[kind], "wb") as out:
                shutil.copyfileobj(f, out)
        print("working out ratings", flush=True)
        share = max(1, min(100, 100 * BIGGEST // os.path.getsize(files["draft"])))
        data = build(files["draft"], files["game"], cards.CardDB(paths.find_card_db()),
                     seats_of(entry["event_type"]), share)
        data.update(version=VERSION, key=key, updated=entry["last_updated"])
        with open(path + ".part", "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(path + ".part", path)
    finally:
        for file in files.values():
            if os.path.exists(file):
                os.remove(file)
    print("saved", path)
    return True


def main():
    for name in sys.argv[1:] or ["CubeDraft_Powered"]:
        event = name if "Draft" in name else "PremierDraft_" + name
        if not update(event):
            print("17Lands has no public draft data for", name)
            sys.exit(NO_DATA)


if __name__ == "__main__":
    main()
