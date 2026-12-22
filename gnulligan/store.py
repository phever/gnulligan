"""SQLite storage for finished games, replays, saved decks, draft picks and the latest rank.

Records are kept as JSON next to a few indexed columns. Re-parsing a log
replaces records with the same key, so a parser fix applies to every game
still in Player.log / Player-prev.log.
"""

import json
import sqlite3
import threading
import zlib

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    match_id TEXT NOT NULL,
    game_number INTEGER NOT NULL,
    start REAL,
    event_id TEXT,
    deck_id TEXT,
    won INTEGER,
    data TEXT NOT NULL,
    PRIMARY KEY (match_id, game_number)
);
CREATE TABLE IF NOT EXISTS picks (
    draft_id TEXT NOT NULL,
    pack_number INTEGER NOT NULL,
    pick_number INTEGER NOT NULL,
    event TEXT,
    time REAL,
    data TEXT NOT NULL,
    PRIMARY KEY (draft_id, pack_number, pick_number)
);
CREATE TABLE IF NOT EXISTS matches (match_id TEXT PRIMARY KEY, won INTEGER);
CREATE TABLE IF NOT EXISTS decks (deck_id TEXT PRIMARY KEY, time REAL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS replays (
    match_id TEXT NOT NULL,
    game_number INTEGER NOT NULL,
    data BLOB NOT NULL,
    PRIMARY KEY (match_id, game_number)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Store:
    def __init__(self, path):
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.con.executescript(SCHEMA)

    def add_game(self, record):
        won = None if record["won"] is None else int(record["won"])
        with self.lock, self.con:
            self.con.execute(
                "INSERT OR REPLACE INTO games VALUES (?, ?, ?, ?, ?, ?, ?)",
                (record["match_id"], record["game_number"], record.get("start"),
                 record.get("event_id"), record.get("deck_id"), won, json.dumps(record)),
            )

    def has_game(self, match_id, game_number):
        with self.lock:
            return self.con.execute("SELECT 1 FROM games WHERE match_id = ? AND game_number = ?",
                                    (match_id, game_number)).fetchone() is not None

    def add_match(self, match_id, won):
        with self.lock, self.con:
            self.con.execute("INSERT OR REPLACE INTO matches VALUES (?, ?)",
                             (match_id, None if won is None else int(won)))

    def matches(self):
        with self.lock:
            rows = self.con.execute("SELECT match_id, won FROM matches").fetchall()
        return {m: None if won is None else bool(won) for m, won in rows}

    def add_deck(self, deck):
        """Keep a deck's newest saved list; the lists it was played with are in its games."""
        with self.lock, self.con:
            self.con.execute(
                "INSERT INTO decks VALUES (?, ?, ?) ON CONFLICT (deck_id) DO UPDATE"
                " SET time = excluded.time, data = excluded.data"
                " WHERE excluded.time >= coalesce(decks.time, 0)",
                (deck["deck_id"], deck["time"] or 0, json.dumps(deck)))

    def decks(self):
        with self.lock:
            rows = self.con.execute("SELECT deck_id, data FROM decks").fetchall()
        return {deck_id: json.loads(data) for deck_id, data in rows}

    def add_replay(self, match_id, game_number, replay):
        with self.lock, self.con:
            self.con.execute("INSERT OR REPLACE INTO replays VALUES (?, ?, ?)",
                             (match_id, game_number, zlib.compress(json.dumps(replay).encode())))

    def replay(self, match_id, game_number):
        with self.lock:
            row = self.con.execute("SELECT data FROM replays WHERE match_id = ? AND game_number = ?",
                                   (match_id, game_number)).fetchone()
        return json.loads(zlib.decompress(row[0])) if row else None

    def replay_keys(self):
        with self.lock:
            return set(self.con.execute("SELECT match_id, game_number FROM replays").fetchall())

    def add_pick(self, pick):
        with self.lock, self.con:
            self.con.execute(
                "INSERT OR REPLACE INTO picks VALUES (?, ?, ?, ?, ?, ?)",
                (pick["draft_id"], pick["pack_number"], pick["pick_number"],
                 pick.get("event"), pick.get("time"), json.dumps(pick)),
            )

    def set_meta(self, key, value):
        with self.lock, self.con:
            self.con.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(value)))

    def get_meta(self, key):
        with self.lock:
            row = self.con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def games(self):
        with self.lock:
            rows = self.con.execute("SELECT data FROM games ORDER BY start, game_number").fetchall()
        return [json.loads(r[0]) for r in rows]

    def picks(self):
        with self.lock:
            rows = self.con.execute(
                "SELECT data FROM picks ORDER BY time, draft_id, pack_number, pick_number"
            ).fetchall()
        return [json.loads(r[0]) for r in rows]
