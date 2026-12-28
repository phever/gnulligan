"""Local web server: follows Player.log in a thread and serves the dashboard.

Endpoints (all JSON unless noted):
  /                 the dashboard (static files from gnulligan/web)
  /api/live         game or draft in progress, last game, rank, today's record
  /api/summary      overall record, splits, decks, Standard decks by meta archetype, recent games
  /api/deck?key=    one deck's versions, record and per-card stats (&version= for one version)
  /api/match?id=    the games of one match, including one being played
  /api/replay?match=&game=   a game's replay frames; &from= and &rev= fetch only new ones
  /api/drafts       drafts and personal ATA / ALSA
  /api/draft?id=    one draft pick by pick, with what wheeled
  /api/build?id=    decks to build from a draft's picks so far; &colors=UB picks the main colors,
                    &in= and &out= (grpIds, repeated per copy) lock cards in or out
  /api/images?card= where Scryfall has a card's picture (GrpId or name), best address first
  /api/settings     the Arena installs found and which one is used
  POST /api/install?path= use one install (a Steam library), or without a path the one found; restarts gnulligan
  POST /api/period?name= show 17Lands' card data for a time period; without a name, the public data
  POST /api/refresh?set= get a set's current card data from 17Lands (one request) and add it
  POST /api/import?set= add a card data CSV exported from 17Lands' site to a set's ratings
  POST /api/level?min=   count only 17Lands players with at least this win rate
  /api/stream       server-sent events: "live", "stats" and "replay" when they change
"""

import json
import math
import mimetypes
import os
import subprocess
import sys
import threading
import traceback
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import archetypes, cards, combos, deckbuild, logfile, paths, ratings, stats, store, tracker

# Raise when the tracker learns to extract more or fixes a mistake, so that saved
# session logs are read again.
PARSER_VERSION = 4
WEB_DIR = os.path.join(os.path.dirname(__file__), "web")


def p_within(library, copies, draws):
    """Chance of drawing at least one of `copies` cards in `draws` draws."""
    if library <= 0 or copies <= 0:
        return 0.0
    draws = min(draws, library)
    if copies > library - draws:
        return 1.0
    return 1 - math.comb(library - copies, draws) / math.comb(library, draws)


REFRESH_EVERY = 600  # seconds between requests to 17Lands for the same set's card data


class App:
    def __init__(self, log_dir, db_path, card_db_path, client_text_path, archives=(), install=None,
                 log_dir_given=False):
        self.log_dir = log_dir
        self.install = install  # the Steam library chosen in the settings, or None: automatic
        self.log_dir_given = log_dir_given  # with --log-dir, so there is no install to choose
        self.started = time.time()
        self.archives = archives
        self.store = store.Store(db_path)
        self.db = cards.CardDB(card_db_path)
        self.text = cards.ClientText(client_text_path)
        self.ratings = {}  # 17Lands set and kind of draft -> Ratings, or None if not built yet
        self.fetching = {}  # the same -> "working", "none", "failed" or "done"
        self.combos = None  # combos.load(), once a deck is built
        self.archetypes = None  # archetypes.load(), once a Standard deck is shown
        self.archetypes_asked = -math.inf  # when newer ones were last asked for
        self.refreshed = {}  # (the same, time period) -> when its card data was last asked for
        self.period = self.store.get_meta("card_period")  # one of ratings.PERIODS, or None: public data
        self.level = self.store.get_meta("player_level")
        if self.level is None:
            self.level = ratings.DEFAULT_LEVEL
        self.lock = threading.Lock()
        self.tracker = tracker.Tracker(on_game=self._on_game, on_pick=self._on_pick,
                                       on_rank=lambda r: self.store.set_meta("rank", r),
                                       on_deck=self._on_deck, on_match=self._on_match,
                                       on_replay=self._on_replay)
        self.stats_version = 0
        self.ready = False
        self.error = None

    def _on_game(self, record):
        # A game we joined midway must not replace the full record of it.
        if not (record["partial"] and self.store.has_game(record["match_id"], record["game_number"])):
            self.store.add_game(record)
        self.stats_version += 1

    def _on_replay(self, record, replay):
        key = (record["match_id"], record["game_number"])
        if not (record["partial"] and key in self.store.replay_keys()):
            self.store.add_replay(*key, replay)

    def _on_deck(self, deck):
        self.store.add_deck(deck)
        self.stats_version += 1

    def _on_match(self, match_id, won):
        self.store.add_match(match_id, won)
        self.stats_version += 1

    # ---- 17Lands ratings -------------------------------------------------

    def ratings_for(self, event):
        key = ratings.dataset_of(event)
        if key and key not in self.ratings:
            self._load_ratings(key)
        return self.ratings.get(key)

    def _load_ratings(self, key):
        loaded = ratings.load(key, self.db, self.period)
        if loaded:
            loaded.set_level(self.level)
        self.ratings[key] = loaded

    def fetch_ratings(self, event):
        """Get or refresh a set's ratings in the background, once per run, when it is drafted.
        Returns how that is going, or None if 17Lands' data can't cover the event."""
        key = ratings.dataset_of(event)
        if key and key not in self.fetching:
            self.fetching[key] = "working"
            threading.Thread(target=self._fetch_ratings, args=(event, key), daemon=True).start()
        return self.fetching.get(key)

    def _fetch_ratings(self, event, key):
        # A process of its own, at low priority: it takes a minute of work on many cores.
        done = subprocess.run([sys.executable, "-m", "gnulligan.ratings", event],
                              cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              preexec_fn=lambda: os.nice(10), stdout=subprocess.DEVNULL)
        self.fetching[key] = {0: "done", ratings.NO_DATA: "none"}.get(done.returncode, "failed")
        self.ratings.pop(key, None)
        self.stats_version += 1

    def known_combos(self):
        """The combos saved so far; the first call also gets newer ones if they are old."""
        with self.lock:
            if self.combos is None:
                self.combos = combos.load()
                if combos.stale():
                    threading.Thread(target=self._fetch_combos, daemon=True).start()
            return self.combos

    def _fetch_combos(self):
        # A process of its own, like the ratings: it reads through 800 MB of text.
        done = subprocess.run([sys.executable, "-m", "gnulligan.combos"],
                              cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              preexec_fn=lambda: os.nice(10), stdout=subprocess.DEVNULL)
        if done.returncode == 0:
            self.combos = combos.load()
            self.stats_version += 1

    def known_archetypes(self):
        """The Standard archetypes saved so far. Also gets newer ones if they are old, trying at most hourly."""
        with self.lock:
            if self.archetypes is None:
                self.archetypes = archetypes.load()
            if time.monotonic() - self.archetypes_asked > 3600 and archetypes.stale():
                self.archetypes_asked = time.monotonic()
                threading.Thread(target=self._fetch_archetypes, daemon=True).start()
            return self.archetypes

    def _fetch_archetypes(self):
        done = subprocess.run([sys.executable, "-m", "gnulligan.archetypes"],
                              cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              preexec_fn=lambda: os.nice(10), stdout=subprocess.DEVNULL)
        if done.returncode == 0:
            self.archetypes = archetypes.load()
            self.stats_version += 1

    def import_card_page(self, key, text, saved=None):
        rated = self.ratings.get(key)
        if rated is None:
            raise ValueError("There are no ratings for this set yet.")
        ratings.import_card_page(rated, text, self.period or ratings.usual_period(key), saved)
        self._load_ratings(key)
        self.stats_version += 1

    def refresh_card_page(self, key):
        """Get a set's current card data from 17Lands: one request each time the user asks."""
        if self.ratings.get(key) is None:
            raise ValueError("There are no ratings for this set yet.")
        period = self.period or ratings.usual_period(key)
        wait = self.refreshed.get((key, period), -math.inf) + REFRESH_EVERY - time.monotonic()
        if wait > 0:
            raise ValueError("17Lands was asked for this a moment ago. Try again in %d minutes." % math.ceil(wait / 60))
        self.refreshed[key, period] = time.monotonic()
        self.import_card_page(key, ratings.fetch_card_page(key, period))

    def set_period(self, period):
        self.period = period
        self.store.set_meta("card_period", period)
        self._reload_ratings()

    def set_level(self, level):
        self.level = level
        self.store.set_meta("player_level", level)
        self._reload_ratings()

    def _reload_ratings(self):
        # Fresh objects: a request on another thread keeps reading the old ones.
        for key in [k for k, r in list(self.ratings.items()) if r]:
            self._load_ratings(key)
        self.stats_version += 1

    # ---- settings --------------------------------------------------------

    def settings(self):
        return {"installs": paths.installs(), "install": self.install, "saved": self.store.get_meta("install"),
                "log_dir": self.log_dir, "log_dir_given": self.log_dir_given, "started": self.started}

    def set_install(self, path):
        if self.log_dir_given:
            raise ValueError("gnulligan was started with --log-dir, which decides the log to follow.")
        if "working" in list(self.fetching.values()):  # a restart would leave the download running unseen
            raise ValueError("Draft ratings are being downloaded. Try again in a few minutes.")
        if path and not any(i["path"] == path and i["usable"] for i in paths.installs()):
            raise ValueError("Arena can't be used from that folder.")
        self.store.set_meta("install", path)

    def restart(self):
        """Start over as the same process: the log, card data and ratings all follow the install."""
        with self.lock, self.store.lock:  # not in the middle of saving something
            sys.stdout.flush()
            os.execv(sys.executable, [a for a in sys.orig_argv if a != "--open"])

    def _on_pick(self, pick):
        self.store.add_pick(pick)
        self.stats_version += 1

    # ---- log thread ------------------------------------------------------

    def _process(self, entry):
        # One message we can't handle must not stop tracking for the session.
        try:
            self.tracker.process(entry)
        except Exception:
            self.error = traceback.format_exc()
            print("gnulligan: error in", entry.header[:120], file=sys.stderr)
            print(self.error, file=sys.stderr)

    def _import_archives(self):
        """Read Arena's saved logs of past sessions, oldest first, skipping any
        already read at their current size. Games and picks are stored by id,
        so reading a session twice changes nothing. A session that ends cut off from
        a match is read again next time, until a later one tells how that ended."""
        done, unsettled = 0, []
        for path in self.archives:
            key = "imported:%d:%s" % (PARSER_VERSION, path)
            size = os.path.getsize(path)
            if self.store.get_meta(key) == size:
                continue
            for entry in logfile.read_entries(path):
                with self.lock:
                    self._process(entry)
            with self.lock:
                self.tracker.new_session()
            unsettled.append((key, size))
            dropped = self.tracker.dropped
            if not dropped or dropped["state"] == "settled":
                for read in unsettled:
                    self.store.set_meta(*read)
                unsettled = []
            done += 1
        if done:
            print("gnulligan: read %d saved session logs" % done, flush=True)

    def run(self, poll=0.25):
        current = os.path.join(self.log_dir, "Player.log")
        prev = os.path.join(self.log_dir, "Player-prev.log")
        # A draft may have been joined in a log we read in an earlier run.
        self.tracker.draft_events = {p["draft_id"]: p.get("event") for p in self.store.picks()}
        self._import_archives()
        if os.path.exists(prev):
            for entry in logfile.read_entries(prev):
                with self.lock:
                    self._process(entry)
        with self.lock:
            self.tracker.new_session()
        follower = logfile.Follower(current, prev_path=prev)
        while True:
            entries, restarted = follower.poll()
            with self.lock:
                for entry in entries:
                    self._process(entry)
                if restarted:
                    self.tracker.new_session()
            if not self.ready and not entries:
                self.ready = True
                self.stats_version += 1
            if not entries:
                time.sleep(poll)

    # ---- views -----------------------------------------------------------

    def card(self, grp):
        return self.db.get(int(grp))

    def _replay_flags(self, rows):
        have = self.store.replay_keys()
        for row in rows:
            row["replay"] = (row["match_id"], row["game_number"]) in have
        return rows

    def replay_state(self):
        """What the current game's replay looks like, to tell when it has grown."""
        game = self.tracker.game
        if game is None:
            return None
        return {"match": game.match_id, "game": game.game_number, "rev": game.recorder.rev,
                "total": len(game.recorder.frames), "live": not game.finished}

    def replay(self, match_id, game_number, start=0, rev=None):
        with self.lock:
            game = self.tracker.game
            live = (game is not None and not game.finished
                    and (game.match_id, game.game_number) == (match_id, game_number))
            data = None
            if live:
                data = {"rev": game.recorder.rev, "frames": list(game.recorder.frames)}
        if data is None:
            data = self.store.replay(match_id, game_number)
        if data is None:
            return None
        if rev != data["rev"] or start > len(data["frames"]):
            start = 0  # an Undo took back frames the page already has
        frames = data["frames"][start:]
        grps, counters = set(), set()
        for frame in frames:
            for card in frame["stack"]:
                grps.add(card["g"])
            for side in ("me", "opp"):
                for zone in ("hand", "bf", "gy", "ex", "cmd"):
                    for card in frame[side][zone]:
                        grps.add(card["g"])
                        counters.update(kind for kind, _n in card.get("c", ()))
            for event in frame["log"]:
                grps.update([event.get("g"), (event.get("to") or {}).get("g"), *event.get("gs", ())])
        return {"rev": data["rev"], "live": live, "from": start, "total": len(data["frames"]),
                "frames": frames, "cards": {g: self.card(g) for g in grps if g},
                "counters": {k: self.db.counters.get(k, "counter") for k in counters}}

    def match(self, match_id):
        detail = stats.match_detail(self.store.games(), match_id, self.db, self.text,
                                    self.store.matches())
        if detail:
            self._replay_flags(detail["games"])
        with self.lock:
            game = self.tracker.live()["game"]
        if game and game["match_id"] == match_id:
            detail = detail or {"match_id": match_id, "won": None, "games": []}
            detail["games"] = [g for g in detail["games"] if g["game_number"] != game["game_number"]]
            detail["games"].append({
                "match_id": match_id, "game_number": game["game_number"], "won": None, "live": True,
                "replay": True, "opponent": game["opponent"], "on_play": game["on_play"],
                "event": self.text.event_name(game["event_id"]), "best_of": game["best_of"],
                "deck": self.text.deck_name(game["deck_name"]), "deck_key": game["deck_id"],
                "boarded": stats.list_changes(game["registered"]["main"], game["deck"], self.db),
            })
        return detail

    def _tracked_draft(self):
        """(id, event, whether it is over) of the draft the tracker saw last. Call with the lock."""
        draft = self.tracker.draft
        if draft is None:
            return None, None, False
        return draft["draft_id"], draft["event"], draft["pack"] is None and bool(draft["picks"])

    def live(self):
        with self.lock:
            state = self.tracker.live()
            tracked, _event, over = self._tracked_draft()
        games = self.store.games()
        saved, picks = self.store.decks(), self.store.picks()
        state["building"] = stats.building_draft(picks, saved, games, self.db, tracked if over else None)
        state["ready"] = self.ready
        state["error"] = self.error
        state["log_dir"] = self.log_dir
        game = state["game"]
        if game:
            library = game["library"] or 0
            rows = []
            for grp, total in game["deck"].items():
                left = game["remaining"].get(grp, 0)
                rows.append({**self.card(grp), "total": total, "left": left,
                             "p1": left / library if library else 0,
                             "p3": p_within(library, left, 3)})
            rows.sort(key=lambda r: (r["land"], r["mv"], r["name"]))
            game["library_rows"] = rows
            game["unknown_out"] = max(0, sum(game["remaining"].values()) - library)
            for key in ("hand", "opening_hand"):
                game[key] = [self.card(g) for g in game[key]]
            for key in ("drawn", "played", "opp_played", "opp_seen"):
                game[key] = [{**item, "card": self.card(item["grp"])} for item in game[key]]
            game["event"] = self.text.event_name(game["event_id"])
            game["deck_name"] = self.text.deck_name(game["deck_name"])
            game["opp_colors"] = stats.opp_colors(game, self.db)
            mine = [g for g in games if stats.deck_key(g) == game["deck_id"]]
            versions = stats.deck_versions(mine, self.store.decks().get(game["deck_id"]), self.db)
            vid = stats.version_id(game["registered"]["main"], game["registered"]["side"], self.db)
            game["version"] = next((v["number"] for v in versions if v["id"] == vid), None)
            game["boarded"] = stats.list_changes(game["registered"]["main"], game["deck"], self.db)
            game["companion"] = [self.card(g) for g in game["registered"].get("companion", {})]
            game["match_opp_seen"] = [self.card(g) for g in game["match_opp_seen"]]
            del game["deck"], game["remaining"], game["registered"]
        if state["between"]:
            state["between"]["opp_seen"] = sorted(
                (self.card(g) for g in state["between"]["opp_seen"]),
                key=lambda c: (c["land"], c["mv"], c["name"]))
        draft = state["draft"]
        if draft:
            draft["fetching"] = self.fetch_ratings(draft["event"])
            rated = self.ratings_for(draft["event"])
            draft["ratings"] = rated.draft(draft) if rated else None
            draft["gone"] = stats.taken_since(picks, draft, self.db)
            draft["event"] = self.text.event_name(draft["event"])
            draft["pack"] = stats.with_affinity(draft["pack"], [g for p in draft["picks"] for g in p["picked"]], self.db)
            draft["picks"] = [{**p, "picked": [self.card(g) for g in p["picked"]], "pack": None}
                              for p in draft["picks"]]
        state["current_draft"] = None
        if not game and not draft:
            key = stats.current_draft(games, saved, picks)
            detail = self.deck(key) if key else None
            if detail:
                draft_id = stats.deck_drafts({key: saved[key]}, picks, self.db).get(key)
                event = next((p.get("event") for p in picks if p["draft_id"] == draft_id), None) or next(
                    (g.get("event_id") for g in reversed(games) if stats.deck_key(g) == key), None)
                rated = self.ratings_for(event)
                # While old logs are read, each old draft looks current for a moment: get nothing for those.
                fetching = self.fetch_ratings(event) if self.ready else "working"
                detail.update(draft_id=draft_id, fetching=fetching, ratings=rated and rated.deck(
                    *([c["id"] for c in detail["list"][part] for _ in range(c["n"])] for part in ("main", "side"))))
            state["current_draft"] = detail
        if state["last_game"]:
            state["last_game"] = stats.game_row(state["last_game"], self.db, self.text)
            self._replay_flags([state["last_game"]])
        state["rank"] = state["rank"] or self.store.get_meta("rank")
        midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        today = [g for g in games if (g.get("start") or 0) >= midnight]
        state["today"] = stats.record(today, self.db)["total"]
        return state

    def summary(self):
        saved = self.store.decks()
        summary = stats.summary(self.store.games(), self.db, self.text, saved)
        # Someone who only drafts needs no download.
        standard = any(deck["format"] in archetypes.STANDARD for deck in saved.values())
        meta = self.known_archetypes() if standard else None
        summary["archetypes"] = archetypes.group(summary["decks"], saved, self.db, meta) if meta else []
        summary["meta"] = {k: meta[k] for k in ("decks", "from", "to")} if meta else None
        self._replay_flags(summary["recent"])
        return summary

    def deck(self, key, version=None):
        saved = self.store.decks()
        detail = stats.deck_detail(self.store.games(), key, self.db, self.text, saved,
                                   self.store.matches(), version)
        if detail:
            self._replay_flags(detail["games"])
            standard = key in saved and saved[key]["format"] in archetypes.STANDARD
            meta = self.known_archetypes() if standard else None
            detail["archetype"] = archetypes.place(
                *({c["name"]: c["n"] for c in detail["list"][part]} for part in ("main", "side")), meta) if meta else None
        return detail

    def draft(self, draft_id):
        picks = [p for p in self.store.picks() if p["draft_id"] == draft_id]
        if not picks:
            return None
        event = picks[0].get("event")
        fetching = self.fetch_ratings(event)
        detail = stats.draft_replay(picks, self.db, self.text, self.ratings_for(event))
        return {**detail, "fetching": fetching}

    def build(self, draft_id, colors=None, locks_in=(), locks_out=()):
        """Deck suggestions for a draft, or None if there is no such draft."""
        picks = self.store.picks()
        drafts = stats.drafts_picks(picks)
        with self.lock:
            tracked, event, over = self._tracked_draft()
        mine = drafts.get(draft_id, [])
        if not mine and tracked != draft_id:
            return None
        event = mine[0].get("event") if mine else event
        fetching = self.fetch_ratings(event)
        rated = self.ratings_for(event)
        pool = [(grp, (p["pick_number"] - 1) * len(p["picked"])) for p in mine for grp in p["picked"]]
        result = deckbuild.build(pool, self.db, rated, colors, locks_in, locks_out,
                                 self.known_combos())

        saved = self.store.decks()
        built = [(saved[key]["time"] or 0, key) for key, d in stats.deck_drafts(saved, picks, self.db).items()
                 if d == draft_id]
        played = None
        if result["deck"] and built:
            key = max(built)[1]
            played = {"deck_id": key, "deck_name": self.text.deck_name(saved[key]["deck_name"]),
                      **deckbuild.compare(result["deck"], saved[key]["main"], self.db)}
        complete = bool(mine) and bool(built or draft_id != list(drafts)[-1] or stats.all_picked(mine)
                                       or (over and tracked == draft_id))
        return {"draft_id": draft_id, "event": self.text.event_name(event),
                "time": mine[0].get("time") if mine else None, "picks": len(pool), "complete": complete,
                "info": rated.info if rated else None, "fetching": fetching, "played": played, **result}

    def drafts(self):
        drafts = stats.drafts(self.store.picks(), self.db, self.text)
        events = {ratings.dataset_of(p.get("event")): p.get("event") for p in self.store.picks()}
        drafts["compare"] = [r.compare(self.store.picks(), self.store.games())
                             for r in map(self.ratings_for, events.values()) if r]
        return drafts


class Handler(BaseHTTPRequestHandler):
    app = None  # set by serve()

    def log_message(self, fmt, *args):
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        app = self.app
        if url.path == "/api/live":
            return self._json(app.live())
        if url.path == "/api/summary":
            return self._json(app.summary())
        if url.path == "/api/deck":
            detail = app.deck(query.get("key", [""])[0], query.get("version", [None])[0])
            return self._json(detail, 200 if detail else 404)
        if url.path == "/api/match":
            detail = app.match(query.get("id", [""])[0])
            return self._json(detail, 200 if detail else 404)
        if url.path == "/api/replay":
            try:
                number, start, rev = (int(query.get(k, [d])[0]) for k, d in
                                      (("game", "1"), ("from", "0"), ("rev", "-1")))
            except ValueError:
                return self._json({"error": "game, from and rev must be numbers"}, 400)
            replay = app.replay(query.get("match", [""])[0], number, max(start, 0), rev)
            return self._json(replay, 200 if replay else 404)
        if url.path == "/api/draft":
            detail = app.draft(query.get("id", [""])[0])
            return self._json(detail, 200 if detail else 404)
        if url.path == "/api/build":
            query = parse_qs(url.query, keep_blank_values=True)
            colors = query.get("colors", [""])[0]
            try:
                if len(set(colors)) != len(colors) or set(colors) - set(cards.WUBRG):
                    raise ValueError
                locks = [[int(x) for x in query.get(k, [""])[0].split(",") if x] for k in ("in", "out")]
            except ValueError:
                return self._json({"error": "colors are letters of WUBRG, in and out are card ids"}, 400)
            built = app.build(query.get("id", [""])[0], colors or None, *locks)
            return self._json(built, 200 if built else 404)
        if url.path == "/api/drafts":
            return self._json(app.drafts())
        if url.path == "/api/settings":
            return self._json(app.settings())
        if url.path == "/api/images":
            return self._json(app.db.image_urls(query.get("card", [""])[0]))
        if url.path == "/api/stream":
            return self._stream()
        return self._static(url.path)

    def do_POST(self):
        url = urlparse(self.path)
        if url.path == "/api/period":
            period = parse_qs(url.query).get("name", [None])[0]
            if period is not None and period not in ratings.PERIODS:
                return self._json({"error": "unknown time period"}, 400)
            self.app.set_period(period)
            return self._json({"ok": True})
        if url.path == "/api/install":
            # Other websites can post here too, but not with a header of their own.
            if not self.headers.get("X-Gnulligan"):
                return self._json({"error": "expected an X-Gnulligan header"}, 403)
            try:
                self.app.set_install(parse_qs(url.query).get("path", [None])[0])
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            self._json({"ok": True})
            self.wfile.flush()
            return self.app.restart()
        if url.path == "/api/refresh":
            key = tuple(parse_qs(url.query).get("set", [""])[0].split("/"))
            try:
                self.app.refresh_card_page(key)
            except OSError as e:
                return self._json({"error": "Couldn't get the data from 17Lands: %s" % e}, 502)
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            return self._json({"ok": True})
        if url.path == "/api/import":
            size = int(self.headers.get("Content-Length") or 0)
            if size > 5_000_000:
                return self._json({"error": "That file is too big."}, 400)
            try:
                text = self.rfile.read(size).decode("utf-8")
                query = parse_qs(url.query)
                saved = min(float(query.get("saved", ["inf"])[0]), time.time())
                self.app.import_card_page(tuple(query.get("set", [""])[0].split("/")), text, saved)
            except ValueError as e:  # includes text that isn't UTF-8
                return self._json({"error": str(e)}, 400)
            return self._json({"ok": True})
        try:
            level = float(parse_qs(url.query)["min"][0])
        except (KeyError, ValueError):
            level = None
        if url.path != "/api/level" or level is None or not 0 <= level <= 1:
            return self._json({"error": "expected /api/level?min=0.6"}, 400)
        self.app.set_level(level)
        return self._json({"min": level})

    def _static(self, path):
        if path == "/":
            path = "/index.html"
        full = os.path.normpath(os.path.join(WEB_DIR, path.lstrip("/")))
        if not full.startswith(WEB_DIR + os.sep) or not os.path.isfile(full):
            self.send_error(404)
            return
        with open(full, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(full)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        app = self.app
        live_seen = stats_seen = replay_seen = None
        last_write = time.monotonic()
        try:
            while True:
                live_version = (app.tracker.version, app.stats_version, app.ready)
                if live_version != live_seen:
                    live_seen = live_version
                    self._event("live", app.live())
                    last_write = time.monotonic()
                if app.stats_version != stats_seen and app.ready:
                    stats_seen = app.stats_version
                    self._event("stats", {"version": stats_seen})
                replay = app.replay_state()
                if replay != replay_seen and app.ready:
                    replay_seen = replay
                    self._event("replay", replay)
                if time.monotonic() - last_write > 15:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    last_write = time.monotonic()
                time.sleep(0.25)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _event(self, name, data):
        self.wfile.write(("event: %s\ndata: %s\n\n" % (name, json.dumps(data))).encode())
        self.wfile.flush()


def serve(app, host, port):
    Handler.app = app
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.serve_forever()
