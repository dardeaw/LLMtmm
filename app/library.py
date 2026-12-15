"""Library management actions of TMM: edit / bulk edit, watched & lock flags, remove from library,
safe delete (sidecar/metadata files moved to <datasource>/.deletedByTMM; the video
itself is NEVER moved -- deleting the video body by accident is too destructive to
offer as a one-click menu item), missing episodes, duplicates, export."""
from __future__ import annotations

import csv
import datetime as _dt
import io
import os
import shutil
from pathlib import Path

from . import nfo, scanner
from .db import DB

# editable field -> NFO tag (nfo.patch) ; list fields are written as repeated tags
EDIT_FIELDS = {"title": "title", "original_title": "originaltitle", "sorttitle": "sorttitle", "tagline": "tagline",
               "plot": "plot", "year": "year", "premiered": "premiered", "mpaa": "mpaa", "genres": "genre",
               "tags": "tag", "studios": "studio", "countries": "country", "edition": "edition",
               "userrating": "userrating", "collection": "set", "tmdb_id": "uniqueid:tmdb",
               "imdb_id": "uniqueid:imdb", "aired_status": "status", "directors": "director", "writers": "credits"}
LIST_FIELDS = {"genres", "tags", "studios", "countries", "directors", "writers"}
DB_ONLY_SHOW = {"edition", "collection"}


def _clean(field: str, v):
    if field in LIST_FIELDS:
        if isinstance(v, str):
            v = [x.strip() for x in v.replace("，", ",").split(",")]
        return [x for x in (v or []) if x]
    if field in ("year", "userrating", "tmdb_id"):
        try:
            return int(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None
    return (str(v).strip() if v is not None else None) or None


def nfo_path(kind: str, row: dict) -> Path:
    if row.get("nfo") and Path(row["nfo"]).is_file():
        return Path(row["nfo"])
    return scanner.movie_files(row)["nfo"] if kind == "movies" else scanner.show_files(Path(row["dir"]))["nfo"]


def edit(db: DB, kind: str, rid: int, changes: dict) -> None:
    """TMM edit dialog: DB + NFO (only the changed tags; an NFO is created when there is none)."""
    table = "movies" if kind == "movies" else "shows"
    row = db.one(f"SELECT * FROM {table} WHERE id=?", (rid,))
    vals = {k: _clean(k, v) for k, v in changes.items() if k in EDIT_FIELDS and not (table == "shows" and k in DB_ONLY_SHOW)}
    if "mpaa" in vals:
        vals_tags = {"certification": vals["mpaa"]}
    else:
        vals_tags = {}
    p = nfo_path(kind, row)
    if not p.is_file():  # TMM always has an NFO after an edit
        base = {k: row.get(k) for k in ("title", "original_title", "year", "plot", "tmdb_id", "imdb_id", "rating",
                                        "genres", "edition")}
        base.update({k: v for k, v in vals.items()})
        (nfo.write_movie if table == "movies" else nfo.write_tvshow)(p, base)
    else:
        nfo.patch(p, {EDIT_FIELDS[k]: v for k, v in vals.items()} | vals_tags)
    db.update(table, rid, {**vals, "nfo": str(p)})
    if vals.get("tmdb_id") or vals.get("imdb_id"):
        db.update(table, rid, {"status": "scraped", "message": ""})


def bulk_edit(db: DB, kind: str, ids: list[int], set_: dict, add: dict, remove: dict) -> int:
    """TMM bulk editor: set a value on all items, add/remove entries of list fields (genres, tags, …)."""
    table = "movies" if kind == "movies" else "shows"
    n = 0
    for rid in ids:
        row = db.one(f"SELECT * FROM {table} WHERE id=?", (rid,))
        if not row or row.get("locked"):
            continue
        ch = {k: v for k, v in set_.items() if k in EDIT_FIELDS}
        for f, vals in (add or {}).items():
            if f in LIST_FIELDS:
                cur = list(row.get(f) or [])
                ch[f] = cur + [v for v in _clean(f, vals) if v not in cur]
        for f, vals in (remove or {}).items():
            if f in LIST_FIELDS:
                rm = set(_clean(f, vals))
                ch[f] = [v for v in (ch.get(f) or row.get(f) or []) if v not in rm]
        if ch:
            edit(db, kind, rid, ch)
            n += 1
    return n


def _flag_nfo(p: Path | None, watched: bool | None = None, locked: bool | None = None) -> None:
    if not p or not p.is_file():
        return
    ch = {}
    if watched is not None:
        ch.update({"watched": "true" if watched else "false", "playcount": 1 if watched else 0})
        if watched:
            ch["lastplayed"] = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if locked is not None:
        ch["lockdata"] = "true" if locked else None
    if p.suffix == ".nfo" and len(nfo.read_all_episodes(p)) > 1:
        return  # multi-episode NFO: don't flatten its blocks
    nfo.patch(p, ch)


def set_flags(db: DB, kind: str, ids: list[int], watched: bool | None = None, locked: bool | None = None,
              episode_ids: list[int] | None = None) -> int:
    """Watched / locked for movies, shows (+ all their episodes) or single episodes; written to the NFOs."""
    n = 0
    if episode_ids:
        for eid in episode_ids:
            e = db.one("SELECT * FROM episodes WHERE id=?", (eid,))
            if e and watched is not None:
                db.update("episodes", eid, {"watched": int(watched)})
                _flag_nfo(Path(e["nfo"]) if e.get("nfo") else None, watched=watched)
                n += 1
        return n
    table = "movies" if kind == "movies" else "shows"
    for rid in ids:
        row = db.one(f"SELECT * FROM {table} WHERE id=?", (rid,))
        if not row:
            continue
        ch = {}
        if watched is not None:
            ch["watched"] = int(watched)
        if locked is not None:
            ch["locked"] = int(locked)
        db.update(table, rid, ch)
        _flag_nfo(Path(row["nfo"]) if row.get("nfo") else None, watched, locked)
        if table == "shows" and watched is not None:
            for e in db.query("SELECT id, nfo FROM episodes WHERE show_id=?", (rid,)):
                db.update("episodes", e["id"], {"watched": int(watched)})
                _flag_nfo(Path(e["nfo"]) if e.get("nfo") else None, watched=watched)
        n += 1
    return n


def remove(db: DB, kind: str, ids: list[int]) -> int:
    """TMM 「從資料庫移除」: forget the items, files stay (they come back with the next update of the source)."""
    table = "movies" if kind == "movies" else "shows"
    for rid in ids:
        db.execute(f"DELETE FROM {table} WHERE id=?", (rid,))
    return len(ids)


def _trash(src: Path, datasource: str) -> Path:
    """Move a file/folder to <datasource>/.deletedByTMM/<relative path> (TMM Utils.deleteFileWithBackup)."""
    root = Path(datasource)
    try:
        rel = src.relative_to(root)
    except ValueError:
        rel = Path(src.name)
    dest = root / ".deletedByTMM" / rel
    if dest.exists():
        dest = dest.with_name(dest.name + _dt.datetime.now().strftime(".%Y%m%d%H%M%S"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dest))
    return dest


def _is_video(path: Path) -> bool:
    """True for the video body itself (and disc folders) -- NEVER trashed by delete()."""
    from . import config as _cfg
    exts = {e.lower() for e in _cfg.get()["video_ext"]}
    return path.suffix.lower() in exts or path.name.upper() in ("VIDEO_TS", "BDMV")


def delete(db: DB, kind: str, ids: list[int] | None = None, episode_ids: list[int] | None = None) -> list[str]:
    """Delete library rows + sidecar/metadata files ONLY.

    HARD RULE: the video body (main video file / episode file / any file whose
    extension is in video_ext, and disc folders) is NEVER moved or deleted --
    an accidental one-click menu delete must not be able to take the media
    itself with it. Sidecars (nfo/poster/fanart/subtitles/bif...) are moved
    to <datasource>/.deletedByTMM so the scrape is recoverable by hand.
    DB rows are removed (files stay, next source update re-discovers them).
    Returns the list of trashed sidecar paths (video bodies never appear).
    """
    from . import config as _cfg
    moved: list[str] = []
    for eid in episode_ids or []:
        e = db.one("SELECT e.*, s.datasource FROM episodes e JOIN shows s ON s.id=e.show_id WHERE e.id=?", (eid,))
        if not e:
            continue
        p = Path(e["path"])
        for n in scanner_sidecars(p):
            f = p.parent / n
            if f.is_file() and not _is_video(f):
                moved.append(str(_trash(f, e["datasource"])))
        db.execute("DELETE FROM episodes WHERE id=?", (eid,))
    if kind == "movies":
        for rid in ids or []:
            m = db.one("SELECT * FROM movies WHERE id=?", (rid,))
            if not m:
                continue
            if _is_video(Path(m["path"])):
                # NEVER move the whole folder (may hold the video + others);
                # trash only this movie's sidecars next to the video.
                base = scanner.movie_base(m)
                for f in list(Path(m["dir"]).iterdir()):
                    if f.is_file() and not _is_video(f) and f.name.startswith(base.name):
                        moved.append(str(_trash(f, m["datasource"])))
            db.execute("DELETE FROM movies WHERE id=?", (rid,))
    elif kind == "shows":
        for rid in ids or []:
            sh = db.one("SELECT * FROM shows WHERE id=?", (rid,))
            if sh:
                show_dir = Path(sh["dir"])
                # trash tvshow.nfo + show artwork + episode sidecars; videos stay
                keep = set()
                for e in db.query("SELECT path FROM episodes WHERE show_id=?", (rid,)):
                    ep = Path(e["path"])
                    keep.add(ep.name)
                    for n in scanner_sidecars(ep):
                        f = ep.parent / n
                        if f.is_file() and not _is_video(f):
                            moved.append(str(_trash(f, sh["datasource"])))
                for f in show_dir.iterdir() if show_dir.is_dir() else []:
                    if f.is_file() and not _is_video(f) and f.name not in keep:
                        moved.append(str(_trash(f, sh["datasource"])))
                db.execute("DELETE FROM shows WHERE id=?", (rid,))
    return moved


def scanner_sidecars(p: Path) -> list[str]:
    from .renamer import _sidecars
    return _sidecars(p.parent, p.stem, p.name)


# ---------------------------------------------------------------- missing episodes
def missing_episodes(show: dict, episodes: list[dict]) -> list[dict]:
    """TMDB episodes with no local file: [{season, episode, title, aired, future}] (TMM dummy episodes)."""
    have = set()
    for e in episodes:
        for n in e.get("episodes") or [e["episode"]]:
            have.add((e["season"], n))
        if e.get("tmdb_se"):
            from .scrape import parse_se
            se = parse_se(e["tmdb_se"])
            if se:
                have.add(se)
    today = _dt.date.today().isoformat()
    return [{"season": s, "episode": n, "title": t, "aired": a, "future": not a or a > today}
            for s, n, t, a in show.get("tmdb_eps") or [] if (s, n) not in have]


def missing_count(show: dict, episodes: list[dict]) -> int:
    return sum(1 for m in missing_episodes(show, episodes) if m["season"] > 0 and not m["future"])


# ---------------------------------------------------------------- export
EXPORT_COLS = {
    "movies": [("title", "片名"), ("original_title", "原文片名"), ("year", "年份"), ("edition", "版本"),
               ("rating", "評分"), ("runtime", "片長"), ("mpaa", "分級"), ("genres", "類型"), ("collection", "電影集"),
               ("tmdb_id", "TMDB"), ("imdb_id", "IMDb"), ("status", "狀態"), ("watched", "已看"),
               ("res", "解析度"), ("vcodec", "視訊"), ("acodec", "音訊"), ("size", "大小(MB)"), ("path", "檔案")],
    "shows": [("title", "劇名"), ("original_title", "原文劇名"), ("year", "年份"), ("rating", "評分"),
              ("genres", "類型"), ("aired_status", "播出狀態"), ("ep_count", "集數"), ("ep_scraped", "已刮"),
              ("missing", "缺集"), ("tmdb_id", "TMDB"), ("status", "狀態"), ("dir", "資料夾")],
}


def export_csv(kind: str, rows: list[dict]) -> str:
    cols = EXPORT_COLS[kind]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([label for _, label in cols])
    for r in rows:
        mi = r.get("mi") or {}
        out = []
        for k, _ in cols:
            v = r.get(k, mi.get(k))
            if k == "size" and v:
                v = round(v / 1048576)
            if isinstance(v, list):
                v = " / ".join(map(str, v))
            out.append("" if v is None else v)
        w.writerow(out)
    return "﻿" + buf.getvalue()  # BOM so Excel opens the Chinese text correctly


def file_exists(p: str) -> bool:
    return os.path.exists(p)
