"""Stats computed from stored game records and draft picks.

Per-card metrics follow the 17Lands definitions, applied to the player's own games:

- GP WR: games with the card in the main deck.
- OH WR: the card was in the kept opening hand.
- GD WR: the card was drawn later (and not in the opening hand).
- GIH WR: opening hand or drawn.
- GNS WR: in the deck but never seen (neither of the above).
- IWD: GIH WR minus GNS WR.
- Kept %: of the hands we were offered (before each mulligan decision) that held
  the card, how many we kept.
- Played WR, average turn played (our own turn count) and average turns held
  (turns between getting the card and first playing it).

A draw counts as a game but neither a win nor a loss.
"""

import hashlib
import time
from collections import Counter, defaultdict

WUBRG = "WUBRG"


def deck_key(game):
    if game.get("deck_id"):
        return game["deck_id"]
    cards = ",".join("%s:%s" % kv for kv in sorted(game.get("deck", {}).items()))
    return "cards:" + hashlib.sha1(cards.encode()).hexdigest()[:12]


class Tally:
    __slots__ = ("wins", "losses", "games")

    def __init__(self):
        self.wins = self.losses = self.games = 0

    def add(self, won):
        self.games += 1
        if won is True:
            self.wins += 1
        elif won is False:
            self.losses += 1

    def json(self):
        decided = self.wins + self.losses
        return {"games": self.games, "wins": self.wins, "losses": self.losses,
                "wr": round(self.wins / decided, 4) if decided else None}


def opp_colors(game, db):
    colors = set()
    for seen in game.get("opp_seen", []):
        card = db.get(seen["grp"])
        if not card["land"]:
            colors.update(card["colors"])
    return "".join(c for c in WUBRG if c in colors)


def my_colors(game, db):
    colors = set()
    for grp in game.get("deck", {}):
        card = db.get(int(grp))
        if not card["land"]:
            colors.update(card["colors"])
    return "".join(c for c in WUBRG if c in colors)


def _split(games, keyfn):
    out = defaultdict(Tally)
    for g in games:
        out[keyfn(g)].add(g["won"])
    return out


def _mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 2) if values else None


def record(games, db):
    """Win/loss splits for a set of games."""
    total = Tally()
    for g in games:
        total.add(g["won"])
    play = _split([g for g in games if g.get("on_play") is not None],
                  lambda g: "play" if g["on_play"] else "draw")
    mulls = _split(games, lambda g: {0: "0", 1: "1"}.get(g.get("mulligans", 0), "2+"))
    opp = _split(games, lambda g: opp_colors(g, db) or "?")
    reasons = Counter((g.get("reason") or "").replace("ResultReason_", "") for g in games)
    durations = [(g["end"] - g["start"]) / 60 for g in games if g.get("end") and g.get("start")]
    streak = 0
    for g in reversed(games):
        if g["won"] is None:
            break
        if streak == 0:
            streak = 1 if g["won"] else -1
        elif (streak > 0) == g["won"]:
            streak += 1 if streak > 0 else -1
        else:
            break
    return {
        "total": total.json(),
        "play": play["play"].json(),
        "draw": play["draw"].json(),
        "mulligans": {k: v.json() for k, v in sorted(mulls.items())},
        "opp_colors": sorted(({"colors": k, **v.json()} for k, v in opp.items()),
                             key=lambda r: -r["games"]),
        "reasons": dict(reasons),
        "avg_turns": _mean([g.get("turns") for g in games]),
        "avg_minutes": _mean(durations),
        "streak": streak,
        "opp_mulligan_rate": _mean([1 if g.get("opp_mulligans") else 0 for g in games]),
    }


def card_stats(games, db):
    """Per-card table over the given games (normally one deck's)."""
    rows = {}

    def row(grp):
        if grp not in rows:
            rows[grp] = {"gp": Tally(), "oh": Tally(), "gd": Tally(), "gih": Tally(),
                         "gns": Tally(), "played": Tally(), "offered": 0, "kept": 0,
                         "turns": [], "held": [], "copies": 0}
        return rows[grp]

    for g in games:
        deck = {int(k): v for k, v in g.get("deck", {}).items()}
        oh = set(g.get("opening_hand", []))
        drawn = {d["grp"] for d in g.get("drawn", [])} - oh
        first_play = {}
        for p in g.get("played", []):
            first_play.setdefault(p["grp"], p)
        for grp, copies in deck.items():
            r = row(grp)
            r["copies"] = max(r["copies"], copies)
            r["gp"].add(g["won"])
            if grp in oh:
                r["oh"].add(g["won"])
            if grp in drawn:
                r["gd"].add(g["won"])
            if grp in oh or grp in drawn:
                r["gih"].add(g["won"])
            else:
                r["gns"].add(g["won"])
            if grp in first_play:
                r["played"].add(g["won"])
                r["turns"].append(first_play[grp]["turn"])
                r["held"].append(first_play[grp].get("held"))
        for hand in g.get("mull_hands", []):
            for grp in set(hand["hand"]):
                if grp in deck:
                    r = row(grp)
                    r["offered"] += 1
                    r["kept"] += 1 if hand["kept"] else 0

    out = []
    for grp, r in rows.items():
        card = db.get(grp)
        gih, gns = r["gih"].json(), r["gns"].json()
        iwd = None
        if gih["wr"] is not None and gns["wr"] is not None:
            iwd = round(gih["wr"] - gns["wr"], 4)
        out.append({
            "grp": grp, "name": card["name"], "mana": card["mana"], "mv": card["mv"],
            "colors": card["colors"], "types": card["types"], "land": card["land"],
            "rarity": card["rarity"], "copies": r["copies"],
            "gp": r["gp"].json(), "oh": r["oh"].json(), "gd": r["gd"].json(),
            "gih": gih, "gns": gns, "iwd": iwd, "played": r["played"].json(),
            "kept": round(r["kept"] / r["offered"], 4) if r["offered"] else None,
            "offered": r["offered"],
            "avg_turn_played": _mean(r["turns"]),
            "avg_turns_held": _mean(r["held"]),
        })
    out.sort(key=lambda r: (r["land"], -r["gp"]["games"], r["mv"], r["name"]))
    return out


def deck_list(games, db, text):
    groups = defaultdict(list)
    for g in games:
        groups[deck_key(g)].append(g)
    decks = []
    for key, gs in groups.items():
        last = gs[-1]
        decks.append({
            "key": key,
            "name": deck_label(last, text),
            "event": text.event_name(last.get("event_id")),
            "colors": my_colors(last, db),
            "format": (last.get("super_format") or "").replace("SuperFormat_", ""),
            "last_played": last.get("start"),
            **tally_of(gs).json(),
        })
    decks.sort(key=lambda d: -(d["last_played"] or 0))
    return decks


def tally_of(games):
    t = Tally()
    for g in games:
        t.add(g["won"])
    return t


def deck_label(game, text):
    return text.deck_name(game.get("deck_name")) or "Unnamed deck"


def game_row(g, db, text):
    return {
        "match_id": g["match_id"], "game_number": g["game_number"],
        "start": g.get("start"), "end": g.get("end"),
        "event": text.event_name(g.get("event_id")), "deck": deck_label(g, text),
        "deck_key": deck_key(g), "colors": my_colors(g, db),
        "opponent": g.get("opponent"), "opponent_bot": g.get("opponent_bot", False),
        "opp_colors": opp_colors(g, db),
        "won": g["won"], "reason": (g.get("reason") or "").replace("ResultReason_", ""),
        "on_play": g.get("on_play"), "mulligans": g.get("mulligans", 0),
        "opp_mulligans": g.get("opp_mulligans", 0), "turns": g.get("turns"),
        "format": (g.get("super_format") or "").replace("SuperFormat_", ""),
    }


def summary(games, db, text):
    by_event = defaultdict(list)
    by_format = defaultdict(list)
    for g in games:
        by_event[text.event_name(g.get("event_id")) or "?"].append(g)
        by_format[(g.get("super_format") or "?").replace("SuperFormat_", "")].append(g)
    return {
        "record": record(games, db),
        "events": sorted(({"event": k, **tally_of(v).json()} for k, v in by_event.items()),
                         key=lambda r: -r["games"]),
        "formats": sorted(({"format": k, **tally_of(v).json()} for k, v in by_format.items()),
                          key=lambda r: -r["games"]),
        "decks": deck_list(games, db, text),
        "recent": [game_row(g, db, text) for g in reversed(games[-25:])],
        "daily": daily(games),
    }


def daily(games, now=None):
    """Wins and losses per local day over the last 30 days, oldest first."""
    since = (now or time.time()) - 30 * 86400
    days = defaultdict(Tally)
    for g in games:
        if g.get("start") and g["start"] >= since:
            days[time.strftime("%Y-%m-%d", time.localtime(g["start"]))].add(g["won"])
    return [{"day": d, **t.json()} for d, t in sorted(days.items())]


def deck_detail(games, key, db, text):
    gs = [g for g in games if deck_key(g) == key]
    if not gs:
        return None
    last = gs[-1]
    return {
        "key": key,
        "name": deck_label(last, text),
        "event": text.event_name(last.get("event_id")),
        "colors": my_colors(last, db),
        "record": record(gs, db),
        "cards": card_stats(gs, db),
        "games": [game_row(g, db, text) for g in reversed(gs)],
    }


def drafts(picks, db, text):
    """Each draft's picks, and personal ATA / ALSA per card across drafts.

    ATA: average pick (within the pack) at which we took the card.
    ALSA: average of the last pick at which the card was still in a pack we saw.
    """
    by_draft = defaultdict(list)
    for p in picks:
        by_draft[p["draft_id"]].append(p)
    taken = defaultdict(list)
    last_seen = defaultdict(list)
    out = []
    for draft_id, ps in by_draft.items():
        ps.sort(key=lambda p: (p["pack_number"], p["pick_number"]))
        seen = {}
        for p in ps:
            for grp in p["pack"]:
                seen[(grp, p["pack_number"])] = p["pick_number"]
            for grp in p["picked"]:
                taken[grp].append(p["pick_number"])
        for (grp, _pack), pick in seen.items():
            last_seen[grp].append(pick)
        out.append({
            "draft_id": draft_id,
            "event": text.event_name(ps[0].get("event")),
            "time": ps[0].get("time"),
            "picks": [{"pack": p["pack_number"], "pick": p["pick_number"],
                       "picked": [db.get(g) for g in p["picked"]],
                       "pack_size": len(p["pack"])} for p in ps],
        })
    out.sort(key=lambda d: -(d["time"] or 0))
    cards = []
    for grp in set(taken) | set(last_seen):
        card = db.get(grp)
        cards.append({"grp": grp, "name": card["name"], "mana": card["mana"],
                      "colors": card["colors"], "rarity": card["rarity"],
                      "ata": _mean(taken.get(grp, [])), "taken": len(taken.get(grp, [])),
                      "alsa": _mean(last_seen.get(grp, [])),
                      "seen": len(last_seen.get(grp, []))})
    cards.sort(key=lambda c: (c["ata"] is None, c["ata"] or 0, c["name"]))
    return {"drafts": out, "cards": cards}
