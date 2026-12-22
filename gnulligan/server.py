"""Local web server: follows Player.log in a thread and serves the dashboard.

Endpoints (all JSON unless noted):
  /                 the dashboard (static files from gnulligan/web)
  /api/live         game or draft in progress, last game, rank, today's record
  /api/summary      overall record, splits, decks, recent games
  /api/deck?key=    one deck's record and per-card stats
  /api/drafts       drafts and personal ATA / ALSA
  /api/stream       server-sent events: "live" and "stats" when they change
"""

import json
import math
import mimetypes
import os
import sys
import threading
import traceback
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import cards, logfile, stats, store, tracker

WEB_DIR = os.path.join(os.path.dirname(__file__), "web")


def p_within(library, copies, draws):
    """Chance of drawing at least one of `copies` cards in `draws` draws."""
    if library <= 0 or copies <= 0:
        return 0.0
    draws = min(draws, library)
    if copies > library - draws:
        return 1.0
    return 1 - math.comb(library - copies, draws) / math.comb(library, draws)


class App:
    def __init__(self, log_dir, db_path, card_db_path, client_text_path, archives=()):
        self.log_dir = log_dir
        self.archives = archives
        self.store = store.Store(db_path)
        self.db = cards.CardDB(card_db_path)
        self.text = cards.ClientText(client_text_path)
        self.lock = threading.Lock()
        self.tracker = tracker.Tracker(on_game=self._on_game, on_pick=self._on_pick,
                                       on_rank=lambda r: self.store.set_meta("rank", r))
        self.stats_version = 0
        self.ready = False
        self.error = None

    def _on_game(self, record):
        self.store.add_game(record)
        self.stats_version += 1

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
        so reading a session twice changes nothing."""
        done = 0
        for path in self.archives:
            key = "imported:" + path
            size = os.path.getsize(path)
            if self.store.get_meta(key) == size:
                continue
            for entry in logfile.read_entries(path):
                with self.lock:
                    self._process(entry)
            with self.lock:
                self.tracker.new_session()
            self.store.set_meta(key, size)
            done += 1
        if done:
            print("gnulligan: read %d saved session logs" % done, flush=True)

    def run(self, poll=0.25):
        current = os.path.join(self.log_dir, "Player.log")
        prev = os.path.join(self.log_dir, "Player-prev.log")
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

    def live(self):
        with self.lock:
            state = self.tracker.live()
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
            del game["deck"], game["remaining"]
        draft = state["draft"]
        if draft:
            draft["event"] = self.text.event_name(draft["event"])
            draft["pack"] = [self.card(g) for g in draft["pack"]]
            draft["picks"] = [{**p, "picked": [self.card(g) for g in p["picked"]], "pack": None}
                              for p in draft["picks"]]
        if state["last_game"]:
            state["last_game"] = stats.game_row(state["last_game"], self.db, self.text)
        state["rank"] = state["rank"] or self.store.get_meta("rank")
        midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        today = [g for g in self.store.games() if (g.get("start") or 0) >= midnight]
        state["today"] = stats.record(today, self.db)["total"]
        return state

    def summary(self):
        return stats.summary(self.store.games(), self.db, self.text)

    def deck(self, key):
        return stats.deck_detail(self.store.games(), key, self.db, self.text)

    def drafts(self):
        return stats.drafts(self.store.picks(), self.db, self.text)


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
            detail = app.deck(query.get("key", [""])[0])
            return self._json(detail, 200 if detail else 404)
        if url.path == "/api/drafts":
            return self._json(app.drafts())
        if url.path == "/api/stream":
            return self._stream()
        return self._static(url.path)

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
        live_seen = stats_seen = None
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
