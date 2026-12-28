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

Game 1 of a match is preboard, later games are postboard. A deck's versions are the
different 75s it was registered with, numbered in the order they were first played;
going back to an older list goes back to that version. All printings of a card count
as the same card.
"""

import hashlib
import json
import time
from collections import Counter, defaultdict

from .cards import is_found

WUBRG = "WUBRG"
BASICS = {"Plains", "Island", "Swamp", "Mountain", "Forest"}


def seats_of(event):
    """Drafters at a table, which is how many picks later a pack comes back."""
    return 4 if "PickTwo" in (event or "") else 8



def deck_key(game):
    if game.get("deck_id"):
        return game["deck_id"]
    cards = ",".join("%s:%s" % kv for kv in sorted(game.get("deck", {}).items()))
    return "cards:" + hashlib.sha1(cards.encode()).hexdigest()[:12]


def _by_name(cards, db):
    counts = Counter()
    for grp, n in cards.items():
        counts[db.name(int(grp))] += n
    return counts


def version_id(main, side, db):
    lists = [sorted(_by_name(cards, db).items()) for cards in (main, side)]
    return hashlib.sha1(json.dumps(lists).encode()).hexdigest()[:10]


def registered(games):
    """match id -> the deck it was entered with, from the match's earliest game."""
    first = {}
    for g in games:
        seen = first.get(g["match_id"])
        if seen is None or g["game_number"] < seen["game_number"]:
            first[g["match_id"]] = g
    return {m: g.get("registered") or {"main": g.get("deck", {}), "side": g.get("sideboard", {})}
            for m, g in first.items()}


def deck_versions(games, saved, db):
    """One deck's versions, oldest first. The newest saved list is included even
    if it hasn't been played, and is the current version."""
    lists = registered(games)
    versions = {}

    def version(deck):
        vid = version_id(deck["main"], deck["side"], db)
        v = versions.setdefault(vid, {"id": vid, "number": len(versions) + 1, "main": deck["main"],
                                      "side": deck["side"], "companion": {}, "games": [], "current": False})
        v["companion"] = deck.get("companion", v["companion"])  # not in records of older games
        return v

    current = None
    for g in games:
        current = version(lists[g["match_id"]])
        current["games"].append(g)
    if saved:
        current = version(saved)
    if current:
        current["current"] = True
    return list(versions.values())


def list_changes(before, after, db):
    """[{"name", "n"}] with n > 0 for added copies and n < 0 for removed ones."""
    old, new = _by_name(before, db), _by_name(after, db)
    changes = [{"name": name, "n": new[name] - old[name]} for name in set(old) | set(new)
               if new[name] != old[name]]
    return sorted(changes, key=lambda c: (c["n"] < 0, c["name"]))


def match_tally(games, results):
    """Match wins and losses. A match with no logged result counts only if one
    side reached the games it needs; one still being played doesn't count."""
    matches = defaultdict(list)
    for g in games:
        matches[g["match_id"]].append(g)
    tally = Tally()
    for match_id, gs in matches.items():
        if match_id in results:
            tally.add(results[match_id])
            continue
        need = ((gs[0].get("best_of") or 1) + 1) // 2
        if sum(g["won"] is True for g in gs) >= need:
            tally.add(True)
        elif sum(g["won"] is False for g in gs) >= need:
            tally.add(False)
    return tally


def boarding(games, db):
    """GrpId -> in how many of these games copies were sided in and out."""
    lists = registered(games)
    out = defaultdict(lambda: {"in": 0, "out": 0})
    for g in games:
        if g["game_number"] == 1:
            continue
        before, after = Counter(), Counter()
        for counts, deck in ((before, lists[g["match_id"]]["main"]), (after, g.get("deck", {}))):
            for grp, n in deck.items():
                counts[db.canon(int(grp))] += n
        for grp in set(before) | set(after):
            if after[grp] > before[grp]:
                out[grp]["in"] += 1
            elif after[grp] < before[grp]:
                out[grp]["out"] += 1
    return dict(out)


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
        deck = Counter()
        for k, v in g.get("deck", {}).items():
            deck[db.canon(int(k))] += v
        oh = {db.canon(grp) for grp in g.get("opening_hand", [])}
        drawn = {db.canon(d["grp"]) for d in g.get("drawn", [])} - oh
        first_play = {}
        for p in g.get("played", []):
            first_play.setdefault(db.canon(p["grp"]), p)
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
            for grp in {db.canon(c) for c in hand["hand"]}:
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


def deck_list(games, db, text, saved):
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
            "saved": (saved.get(key) or {}).get("time"),
            "versions": len(deck_versions(gs, saved.get(key), db)),
            **tally_of(gs).json(),
        })
    for key, deck in saved.items():
        if key not in groups:
            decks.append({
                "key": key, "name": text.deck_name(deck["deck_name"]) or "Unnamed deck",
                "event": None, "colors": my_colors({"deck": deck["main"]}, db),
                "format": deck["format"], "last_played": None, "saved": deck["time"],
                "versions": 1, **Tally().json(),
            })
    decks.sort(key=lambda d: -max(d["last_played"] or 0, d["saved"] or 0))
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
        "match_id": g["match_id"], "game_number": g["game_number"], "best_of": g.get("best_of"),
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


def summary(games, db, text, saved):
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
        "decks": deck_list(games, db, text, saved),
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


def _tallies(games, results):
    return {
        "total": tally_of(games).json(),
        "pre": tally_of([g for g in games if g["game_number"] == 1]).json(),
        "post": tally_of([g for g in games if g["game_number"] > 1]).json(),
        "matches": match_tally(games, results).json(),
    }


def _card_rows(cards, db):
    counts = Counter()
    for grp, n in cards.items():
        counts[db.canon(int(grp))] += n
    rows = [{**db.get(grp), "n": n} for grp, n in counts.items()]
    return sorted(rows, key=lambda c: (c["land"], c["mv"], c["name"]))


def deck_detail(games, key, db, text, saved, results, version=None):
    """One deck's page: its versions, and the stats of one version or of all."""
    gs = [g for g in games if deck_key(g) == key]
    stored = saved.get(key)
    if not gs and not stored:
        return None
    versions = deck_versions(gs, stored, db)
    shown = next((v for v in versions if v["id"] == version), None)
    current = next(v for v in versions if v["current"])
    rows = []
    for i, v in enumerate(versions):
        before = versions[i - 1] if i else None
        rows.append({
            "id": v["id"], "number": v["number"], "current": v["current"],
            "first_played": v["games"][0].get("start") if v["games"] else None,
            "changes": before and {part: list_changes(before[part], v[part], db)
                                   for part in ("main", "side")},
            **_tallies(v["games"], results),
        })
    played = shown["games"] if shown else gs
    pre = [g for g in played if g["game_number"] == 1]
    post = [g for g in played if g["game_number"] > 1]
    last = gs[-1] if gs else {"deck": stored["main"], "deck_name": stored["deck_name"]}
    return {
        "key": key,
        "name": deck_label(stored or last, text),
        "event": text.event_name(last.get("event_id")),
        "colors": my_colors({"deck": (shown or current)["main"]}, db),
        "versions": rows,
        "version": shown and shown["id"],
        "all": _tallies(gs, results),
        "list": {part: _card_rows((shown or current)[part], db)
                 for part in ("main", "side", "companion")},
        "record": record(played, db),
        **{k: v for k, v in _tallies(played, results).items() if k != "total"},
        "cards": {"all": card_stats(played, db), "pre": card_stats(pre, db),
                  "post": card_stats(post, db)},
        "boarding": boarding(played, db),
        "games": [game_row(g, db, text) for g in reversed(played)],
    }


def current_draft(games, saved, picks):
    """Key of the draft deck in use: the deck last played or submitted, if it was drafted.
    None once the next draft has begun, until its deck is submitted."""
    drafted = {key: deck["time"] or 0 for key, deck in saved.items() if deck["format"] == "Draft"}
    if not drafted:
        return None
    key = max(drafted, key=drafted.get)
    latest = drafted[key]
    if games and (games[-1].get("start") or 0) > latest:
        key, latest = deck_key(games[-1]), games[-1]["start"]
    if picks and (picks[-1].get("time") or 0) > latest:
        return None
    return key if key in drafted else None


def drafts_picks(picks):
    """draft id -> its picks in order, the drafts in the order they began."""
    out = defaultdict(list)
    for p in sorted(picks, key=lambda p: p.get("time") or 0):
        out[p["draft_id"]].append(p)
    for ps in out.values():
        ps.sort(key=lambda p: (p["pack_number"], p["pick_number"]))
    return dict(out)


def deck_drafts(saved, picks, db):
    """deck id -> the draft it was built from, for saved draft decks: the newest draft whose picks
    all came before the deck was saved and hold two thirds of its nonbasic cards. The latter keeps
    an old deck that is saved again after a later draft with its own draft."""
    drafts = [(draft_id, max(p.get("time") or 0 for p in ps),
               Counter(db.name(g) for p in ps for g in p["picked"]))
              for draft_id, ps in reversed(drafts_picks(picks).items())]
    out = {}
    for key, deck in saved.items():
        if deck["format"] != "Draft":
            continue
        wanted = _by_name(deck["main"], db)
        for name in BASICS:
            del wanted[name]
        for draft_id, last, pool in drafts:
            if last <= (deck["time"] or 0) and 3 * sum((wanted & pool).values()) >= 2 * sum(wanted.values()):
                out[key] = draft_id
                break
    return out


def all_picked(picks):
    """Whether a draft's picks reach the last card of the third pack."""
    last = max(picks, key=lambda p: (p["pack_number"], p["pick_number"]))
    return last["pack_number"] >= 3 and 0 < len(last["pack"]) <= len(last["picked"])


def building_draft(picks, saved, games, db, over=None):
    """The newest draft, if all its picks are made and its deck isn't submitted yet, else None.
    over: a draft the tracker knows to be finished, for when the log lacks the last picks."""
    if not picks:
        return None
    draft_id, ps = list(drafts_picks(picks).items())[-1]
    if not (all_picked(ps) or (over == draft_id and ps[-1]["pack_number"] >= 3)):
        return None
    if draft_id in deck_drafts(saved, ps, db).values():
        return None
    # A game of the event since then: a deck was submitted, even if we missed it.
    last, event = max(p.get("time") or 0 for p in ps), ps[0].get("event")
    if event and any(g.get("event_id") == event and (g.get("start") or 0) > last for g in games):
        return None
    return draft_id


def match_detail(games, match_id, db, text, results):
    """The games of one match, for the replay page."""
    gs = sorted((g for g in games if g["match_id"] == match_id), key=lambda g: g["game_number"])
    if not gs:
        return None
    before = registered(gs)[match_id]["main"]
    rows = []
    for g in gs:
        rows.append({**game_row(g, db, text), "boarded": list_changes(before, g.get("deck", {}), db)})
    return {"match_id": match_id, "won": results.get(match_id), "games": rows}


def taken_since(picks, draft, db):
    """The cards missing from the live draft's pack since we saw it a round of the table ago,
    ours ("mine") first. Empty for a pack that hasn't come back."""
    at = (draft["draft_id"], draft["pack_number"], draft["pick_number"] - seats_of(draft["event"]))
    before = next((p for p in picks if (p["draft_id"], p["pack_number"], p["pick_number"]) == at), None)
    if not before:
        return []
    seen = Counter(before["pack"])
    mine = Counter(before["picked"]) & seen
    others = seen - mine - Counter(draft["pack"])
    return [{**db.get(g), "mine": part is mine} for part in (mine, others) for g in part.elements()]


def with_affinity(pack, mine, db):
    """The pack's cards, each with its "affinity" to the picks in `mine`: what a card like Urza's Saga "finds" and
    the picks that are such cards ("have"), and the picks that find this card ("by"). None if there is none."""
    mine = [db.get(g) for g in mine]
    out = []
    for card in map(db.get, pack):
        finds = card.get("finds")
        have = [c["name"] for c in mine if finds and is_found(finds, c)]
        by = list(dict.fromkeys(c["name"] for c in mine if c.get("finds") and is_found(c["finds"], card)))
        out.append({**card, "affinity": {"finds": finds and finds["label"], "have": have, "by": by}
                    if finds or by else None})
    return out


def draft_replay(picks, db, text, ratings=None):
    """One draft pick by pick: each pack we saw and what became of its cards. A pack comes back
    one round of the table later, so what is still in it then wheeled and the rest was taken by the others.

    A card's "fate" is taken (by us), wheeled, gone, or None if we didn't see the pack again."""
    at = {(p["pack_number"], p["pick_number"]): p for p in picks}
    event = picks[0].get("event")
    seats = seats_of(event)
    rated = ratings is not None
    bots = (event or "").startswith("QuickDraft")
    out, mine = [], []
    for (pack_number, pick_number), p in sorted(at.items()):
        later = at.get((pack_number, pick_number + seats))
        before = at.get((pack_number, pick_number - seats))
        later = later if later and later["pack"] else None
        taken, back = Counter(p["picked"]), Counter(later["pack"] if later else ())
        took_later = set(later["picked"]) if later else set()
        rows = []
        for grp, card in zip(p["pack"], with_affinity(p["pack"], mine, db)):
            if taken[grp]:
                taken[grp] -= 1
                fate = "taken"
            elif later is None:
                fate = None
            elif back[grp]:
                back[grp] -= 1
                fate = "wheeled"
            else:
                fate = "gone"
            rows.append({"card": card, "fate": fate,
                         "took_later": fate == "wheeled" and grp in took_later,
                         "rated": rated and ratings.find(grp) is not None,
                         "chance": ratings.wheel_chance(grp, pick_number) if rated and not bots else None})
        gone = (Counter(before["pack"]) - Counter(before["picked"]) - Counter(p["pack"])
                if before and p["pack"] else Counter())
        out.append({"pack": pack_number, "pick": pick_number, "cards": rows,
                    "picked": [db.get(g) for g in p["picked"]],
                    "back_at": pick_number + seats if later else None,
                    "first_seen": pick_number - seats if before and before["pack"] else None,
                    "gone_since": [db.get(g) for g in gone.elements()],
                    "top": ratings.top(p["pack"], pack_number, pick_number, mine, bots) if rated else []})
        mine += p["picked"]
    return {"draft_id": picks[0]["draft_id"], "event": text.event_name(event),
            "time": picks[0].get("time"), "picks": out,
            "info": ratings.info if rated else None}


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
