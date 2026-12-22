"""SQLite storage for finished games, draft picks and the latest rank.

Records are kept as JSON next to a few indexed columns. Re-parsing a log
replaces records with the same key, so a parser fix applies to every game
still in Player.log / Player-prev.log.
"""

import json
import sqlite3
import threading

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
