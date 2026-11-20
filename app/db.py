"""SQLite library store (single file, no server)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS movies (
  id INTEGER PRIMARY KEY,
  path TEXT UNIQUE NOT NULL,        -- main video file (or disc folder)
  dir TEXT NOT NULL,
  datasource TEXT NOT NULL,
  multi INTEGER DEFAULT 0,          -- 1 = several movies share this folder
  disc INTEGER DEFAULT 0,
  parts TEXT DEFAULT '[]',          -- stacked files (cd1/cd2) as json list
  parsed_title TEXT, parsed_year INTEGER,
  title TEXT, original_title TEXT, year INTEGER, edition TEXT,
  tmdb_id INTEGER, imdb_id TEXT, plot TEXT, rating REAL, runtime INTEGER, genres TEXT DEFAULT '[]',
  poster TEXT, fanart TEXT, nfo TEXT,
  status TEXT DEFAULT 'new',        -- new | scraped | review | error
  message TEXT DEFAULT '',
  updated REAL
);
CREATE TABLE IF NOT EXISTS shows (
  id INTEGER PRIMARY KEY,
  dir TEXT UNIQUE NOT NULL,
  datasource TEXT NOT NULL,
  parsed_title TEXT, parsed_year INTEGER,
  title TEXT, original_title TEXT, year INTEGER,
  tmdb_id INTEGER, imdb_id TEXT, plot TEXT, rating REAL, genres TEXT DEFAULT '[]',
  poster TEXT, fanart TEXT, nfo TEXT,
  status TEXT DEFAULT 'new',
  message TEXT DEFAULT '',
  updated REAL
);
CREATE TABLE IF NOT EXISTS episodes (
  id INTEGER PRIMARY KEY,
  show_id INTEGER NOT NULL REFERENCES shows(id) ON DELETE CASCADE,
  path TEXT UNIQUE NOT NULL,
  season INTEGER, episode INTEGER, episodes TEXT DEFAULT '[]',
  title TEXT, plot TEXT, aired TEXT, thumb TEXT, nfo TEXT,
  status TEXT DEFAULT 'new',
  updated REAL
);
CREATE INDEX IF NOT EXISTS ix_ep_show ON episodes(show_id);
-- TMM MovieSet entity: members are the movies whose NFO <set> carries the same TMDB collection id / name
CREATE TABLE IF NOT EXISTS moviesets (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  sorttitle TEXT,
  plot TEXT,
  tmdb_id INTEGER,
  updated REAL
);
CREATE INDEX IF NOT EXISTS ix_set_tmdb ON moviesets(tmdb_id);
"""

_META = [("tagline", "TEXT"), ("mpaa", "TEXT"), ("premiered", "TEXT"), ("votes", "INTEGER"),
         ("studios", "TEXT DEFAULT '[]'"), ("countries", "TEXT DEFAULT '[]'"), ("directors", "TEXT DEFAULT '[]'"),
         ("writers", "TEXT DEFAULT '[]'"), ("actors", "TEXT DEFAULT '[]'"), ("tags", "TEXT DEFAULT '[]'"),
         ("sorttitle", "TEXT"), ("userrating", "INTEGER"), ("watched", "INTEGER DEFAULT 0"),
         ("locked", "INTEGER DEFAULT 0"), ("art", "TEXT DEFAULT '{}'"), ("dateadded", "TEXT"), ("trailer", "TEXT")]
# TMM-level metadata kept per item (filled from the NFO by the scanner, so NFO stays the source of truth)
EXTRA_COLS = {
    "movies": _META + [("collection", "TEXT"), ("collection_id", "INTEGER"), ("mi", "TEXT DEFAULT '{}'"),
                       ("mi_key", "TEXT"), ("subs", "TEXT DEFAULT '[]'")],
    "shows": _META + [("aired_status", "TEXT"), ("season_meta", "TEXT DEFAULT '{}'"),
                      ("tmdb_eps", "TEXT DEFAULT '[]'")],  # full TMDB episode list [[s,e,title,aired],…] -> missing eps
    "episodes": [("rating", "REAL"), ("runtime", "INTEGER"), ("watched", "INTEGER DEFAULT 0"),
                 ("manual_se", "TEXT"),  # user-assigned TMDB episode "S01E05" (episode chooser) -> beats any order
                 ("mi", "TEXT DEFAULT '{}'"), ("mi_key", "TEXT"), ("subs", "TEXT DEFAULT '[]'")],
}

JSON_COLS = {"parts", "genres", "episodes", "studios", "countries", "directors", "writers", "actors", "tags",
             "tmdb_eps", "subs"}
DICT_COLS = {"art", "mi", "season_meta"}


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.con = sqlite3.connect(str(path), check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA foreign_keys=ON")
        self.con.executescript(SCHEMA)
        self._migrate()
        self.con.commit()

    def _migrate(self) -> None:
        """Additive column migrations for libraries created by older versions."""
        for table in ("movies", "shows"):
            cols = {r["name"] for r in self.con.execute(f"PRAGMA table_info({table})")}
            if "ignored" not in cols:  # 1 = user excluded it from scraping (kept across rescans)
                self.con.execute(f"ALTER TABLE {table} ADD COLUMN ignored INTEGER DEFAULT 0")
            if table == "movies" and "special" not in cols:  # "<tmdb tv id>/S00E05" when scraped as a TV special
                self.con.execute("ALTER TABLE movies ADD COLUMN special TEXT")
            if "added" not in cols:   # movies: video file mtime; shows: newest episode file mtime (for sorting)
                self.con.execute(f"ALTER TABLE {table} ADD COLUMN added REAL")
            if "art_v" not in cols:   # poster version (mtime) -> image URLs change only when the poster changes
                self.con.execute(f"ALTER TABLE {table} ADD COLUMN art_v INTEGER")
            if table == "movies" and "size" not in cols:
                self.con.execute("ALTER TABLE movies ADD COLUMN size INTEGER")
            if table == "shows" and "ep_order" not in cols:
                # how files are matched to TMDB episodes: aired | absolute | title | group:<tmdb episode group id>
                self.con.execute("ALTER TABLE shows ADD COLUMN ep_order TEXT DEFAULT 'aired'")
        ecols = {r["name"] for r in self.con.execute("PRAGMA table_info(episodes)")}
        if "tmdb_se" not in ecols:  # TMDB episode the file was matched to, e.g. "S00E01" + how ("集數"/"集名")
            self.con.execute("ALTER TABLE episodes ADD COLUMN tmdb_se TEXT")
            self.con.execute("ALTER TABLE episodes ADD COLUMN match TEXT")
        for table, cols in EXTRA_COLS.items():
            have = {r["name"] for r in self.con.execute(f"PRAGMA table_info({table})")}
            for name, typ in cols:
                if name not in have:
                    self.con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")

    @staticmethod
    def _row(r: sqlite3.Row | None) -> dict | None:
        if r is None:
            return None
        d = dict(r)
        for k in JSON_COLS & d.keys():
            try:
                d[k] = json.loads(d[k] or "[]")
            except ValueError:
                d[k] = []
        for k in DICT_COLS & d.keys():
            try:
                d[k] = json.loads(d[k] or "{}")
            except ValueError:
                d[k] = {}
        return d

    def query(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [self._row(r) for r in self.con.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        with self.lock:
            return self._row(self.con.execute(sql, args).fetchone())

    def execute(self, sql: str, args=()) -> int:
        with self.lock:
            cur = self.con.execute(sql, args)
            self.con.commit()
            return cur.lastrowid

    def upsert(self, table: str, key: str, data: dict) -> int:
        """Insert or update by unique key column; returns row id."""
        data = {k: (json.dumps(v, ensure_ascii=False) if k in JSON_COLS or k in DICT_COLS else v) for k, v in data.items()}
        data["updated"] = time.time()
        with self.lock:
            row = self.con.execute(f"SELECT id FROM {table} WHERE {key}=?", (data[key],)).fetchone()
            if row:
                sets = ", ".join(f"{k}=?" for k in data)
                self.con.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*data.values(), row["id"]))
                rid = row["id"]
            else:
                cols = ", ".join(data)
                qs = ", ".join("?" for _ in data)
                rid = self.con.execute(f"INSERT INTO {table} ({cols}) VALUES ({qs})", tuple(data.values())).lastrowid
            self.con.commit()
            return rid

    def update(self, table: str, rid: int, data: dict) -> None:
        if not data:
            return
        data = {k: (json.dumps(v, ensure_ascii=False) if k in JSON_COLS or k in DICT_COLS else v) for k, v in data.items()}
        data["updated"] = time.time()
        sets = ", ".join(f"{k}=?" for k in data)
        with self.lock:
            self.con.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*data.values(), rid))
            self.con.commit()


_db: DB | None = None


def get() -> DB:
    global _db
    if _db is None:
        _db = DB(config.DATA_DIR / "library.db")
    return _db
