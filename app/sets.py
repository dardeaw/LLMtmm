"""Movie sets (TMDB collections): NFO + artwork, written like TMM (MovieSetArtworkHelper / MovieSetGenericXmlConnector).

- movie set data folder configured (TMM movieSetDataFolder, Kodi style):
    <folder>/<set name>/poster.jpg · fanart.jpg · banner.jpg · clearart.png · clearlogo.png · discart.png · landscape.jpg
    <folder>/<set name>/<set name>.nfo          (<collection> with title, plot, artwork URLs, TMDB id)
- no data folder: TMM writes no set NFO; artwork goes next to the movies as 'movieset-poster.jpg' … in the folder of
  every member movie that owns its folder (Kodi reads these).
Existing artwork is kept unless force=True; the NFO is always rewritten."""
from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path

from . import config, library, nfo, scrape
from .db import DB
from .tmdb import IMG, Tmdb

SET_ART = ["poster", "fanart", "banner", "clearart", "clearlogo", "discart", "landscape"]
SET_ART_FANTV = {"banner", "clearart", "discart", "clearlogo", "landscape"}
BAD = re.compile(r'[\\/:*?"<>|]')


def safe_name(name: str, repl: str = "_") -> str:
    """TMM getMovieSetTitleForStorage: characters not allowed in folder names are replaced."""
    return BAD.sub(repl, name or "").strip(" .") or "set"


async def _write_bytes(path: Path, data: bytes, force: bool) -> bool:
    others = [path.with_suffix(e) for e in (".jpg", ".png", ".jpeg", ".webp") if e != path.suffix]
    if not force and (path.exists() or any(o.exists() for o in others)):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    await asyncio.to_thread(tmp.write_bytes, data)
    await asyncio.to_thread(os.replace, tmp, path)
    for o in others:
        if o.exists():
            o.unlink(missing_ok=True)
    return True


async def write_set(db: DB, tm: Tmdb, cid: int, force: bool = False) -> dict:
    """NFO + artwork of one collection. Returns {name, files: [...], skipped: n}."""
    s = config.get()
    lang = s["language"]
    c = await tm.collection(cid, lang)
    if not c:
        return {"name": str(cid), "files": [], "error": "TMDB 找不到這個電影集"}
    local = db.one("SELECT * FROM moviesets WHERE tmdb_id=?", (cid,))  # a renamed / re-described set wins over TMDB
    name = (local or {}).get("title") or c.get("name") or str(cid)
    plot = (local or {}).get("plot") or c.get("overview")
    movies = db.query("SELECT id, dir, multi, datasource, title FROM movies WHERE collection_id=? OR collection=?",
                      (cid, name))
    folder = (s.get("movieset_data_folder") or "").strip()
    want = set(s.get("movie_art") or SET_ART) & set(SET_ART) or {"poster", "fanart"}

    im = await tm.get(f"/collection/{cid}/images", language=None, include_image_language=tm._img_langs(lang))
    d = {"images": im, "poster_path": c.get("poster_path"), "backdrop_path": c.get("backdrop_path")}
    fan = await scrape.fanart_tv("movie", {"tmdb_id": cid}) if want & SET_ART_FANTV else {}
    srcs = {k: v for k, v in scrape.art_sources(d, fan, s.get("art_language") or lang,
                                                bool(s.get("fanart_without_text", True))).items() if k in want}

    # destinations per artwork type: (path without extension)
    if folder:
        base = Path(folder) / safe_name(name)
        dests = {t: [base / t] for t in srcs}
    else:
        dirs = [Path(m["dir"]) for m in movies if not m["multi"] and m["dir"] != m["datasource"]]
        dests = {t: [d_ / f"movieset-{t}" for d_ in dirs] for t in srcs}

    files, skipped = [], 0
    for typ, src in srcs.items():
        targets = dests.get(typ) or []
        if not targets:
            continue
        ext = os.path.splitext(src.split("?")[0])[1].lower()
        ext = ext if ext in (".jpg", ".jpeg", ".png", ".webp") else ".jpg"
        data = None
        for t in targets:
            p = t.with_name(t.name + ext)
            if not force and any(t.with_name(t.name + e).exists() for e in (".jpg", ".png", ".jpeg", ".webp")):
                skipped += 1
                continue
            if data is None:
                data = await scrape._download(tm, src)
            if await _write_bytes(p, data, force):
                files.append(str(p))
    if folder:
        art_urls = {k: scrape._url(v) for k, v in srcs.items()}
        meta = {"title": name, "plot": plot, "tmdb_id": cid, "art_urls": art_urls,
                "sorttitle": (local or {}).get("sorttitle")}
        nfo_path = Path(folder) / safe_name(name) / f"{safe_name(name)}.nfo"
        nfo_path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(nfo.write_collection, nfo_path, meta)
        files.append(str(nfo_path))
    return {"name": name, "files": files, "skipped": skipped, "folder": folder or None, "movies": len(movies)}


async def write_all(db: DB, task, ids: list[int] | None, force: bool) -> dict:
    s = config.get()
    tm = Tmdb(s["tmdb_key"], s["language"], int(s["concurrency"]))
    if ids is None:
        ids = [r["collection_id"] for r in db.query(
            "SELECT DISTINCT collection_id FROM movies WHERE collection_id IS NOT NULL")]
    task.total = len(ids)
    done = files = 0
    try:
        for i, cid in enumerate(ids):
            if task.cancelled:
                break
            try:
                r = await write_set(db, tm, cid, force)
                files += len(r.get("files", []))
                task.message = r.get("name", "")
                if r.get("error"):
                    task.errors.append(f"{cid}: {r['error']}")
            except Exception as e:  # noqa: BLE001 - one broken set must not stop the others
                task.errors.append(f"{cid}: {e}")
            done += 1
            task.done = done
    finally:
        await tm.close()
    return {"sets": done, "files": files}


# ======================================================================================================
# Movie set management (TMM 「電影系列」 tab: MovieSet entity, MovieList.getMovieSet, editor, assign task)
# A set is linked to its movies the way TMM/Emby/Kodi do it: through the NFO <set><name> (+ tmdbset id).
# Looking a set up = TMDB collection id first, then the name (MovieList.findMovieSet).
# ======================================================================================================
EXTS = (".jpg", ".png", ".jpeg", ".webp")
_ML_COLS = "id, title, year, collection, collection_id, poster, art_v, dir, multi, datasource, locked"


def _movie_rows(db: DB) -> list[dict]:
    return db.query(f"SELECT {_ML_COLS} FROM movies WHERE (collection IS NOT NULL AND collection != '') "
                    "OR collection_id IS NOT NULL")


def find_set(db: DB, title: str | None, tmdb_id: int | None) -> dict | None:
    """TMM MovieList.findMovieSet: TMDB id first, then the name."""
    if tmdb_id:
        s = db.one("SELECT * FROM moviesets WHERE tmdb_id=?", (tmdb_id,))
        if s:
            return s
    if title:
        return db.one("SELECT * FROM moviesets WHERE title=?", (title,))
    return None


def get_set(db: DB, title: str, tmdb_id: int | None, plot: str | None = None) -> dict:
    """TMM MovieList.getMovieSet: find, or create."""
    s = find_set(db, title, tmdb_id)
    if s:
        upd = {}
        if tmdb_id and not s.get("tmdb_id"):
            upd["tmdb_id"] = tmdb_id
        if plot and not s.get("plot"):
            upd["plot"] = plot
        if upd:
            db.update("moviesets", s["id"], upd)
            s.update(upd)
        return s
    sid = db.execute("INSERT INTO moviesets (title, tmdb_id, plot, updated) VALUES (?,?,?,?)",
                     (title, tmdb_id or None, plot, time.time()))
    return db.one("SELECT * FROM moviesets WHERE id=?", (sid,))


def sync(db: DB) -> None:
    """Create a set row for every <set> found in the library (the NFOs stay the truth)."""
    rows = db.query("SELECT collection, collection_id, COUNT(*) n FROM movies WHERE collection IS NOT NULL "
                    "AND collection != '' GROUP BY collection, collection_id ORDER BY n DESC")
    for r in rows:
        get_set(db, r["collection"], r["collection_id"])


def _members(rows: list[dict], s: dict) -> list[dict]:
    tid = s.get("tmdb_id") or 0
    return [m for m in rows if (tid and m["collection_id"] == tid) or m["collection"] == s["title"]]


def members_of(db: DB, s: dict) -> list[dict]:
    return _members(_movie_rows(db), s)


def _files_state(s: dict, mem: list[dict], folder: str) -> tuple[bool, bool]:
    if folder:
        base = Path(folder) / safe_name(s["title"])
        return (base / f"{safe_name(s['title'])}.nfo").is_file(), any((base / f"poster{e}").is_file() for e in EXTS)
    own = [Path(m["dir"]) for m in mem if not m["multi"] and m["dir"] != m["datasource"]]
    return False, any((d / f"movieset-poster{e}").is_file() for d in own[:3] for e in EXTS)


def list_sets(db: DB) -> list[dict]:
    sync(db)
    sets = db.query("SELECT * FROM moviesets")
    rows = _movie_rows(db)
    by_cid: dict = {}
    by_name: dict = {}
    for m in rows:
        if m["collection_id"]:
            by_cid.setdefault(m["collection_id"], []).append(m)
        if m["collection"]:
            by_name.setdefault(m["collection"], []).append(m)
    folder = (config.get().get("movieset_data_folder") or "").strip()
    out = []
    for s in sets:
        ms = {m["id"]: m for m in by_cid.get(s["tmdb_id"] or 0, []) + by_name.get(s["title"], [])}
        mem = sorted(ms.values(), key=lambda m: (m["year"] or 9999, m["title"] or ""))
        nfo_ok, art_ok = _files_state(s, mem, folder)
        out.append({"id": s["id"], "name": s["title"], "tmdb_id": s["tmdb_id"], "plot": s["plot"] or "",
                    "sorttitle": s["sorttitle"] or "", "nfo": nfo_ok, "art": art_ok,
                    "mismatch": sum(1 for m in mem if m["collection"] != s["title"]),
                    "movies": [{k: m[k] for k in ("id", "title", "year", "poster", "art_v")} for m in mem]})
    return sorted(out, key=lambda x: (x["name"] or "").lower())


def _write_member(db: DB, movie_id: int, title: str | None, plot: str | None, tid: int | None) -> bool:
    """Put one movie into (title) or out of (None) a set: DB + NFO <set>. Locked movies are left alone."""
    row = db.one("SELECT * FROM movies WHERE id=?", (movie_id,))
    if not row or row.get("locked"):
        return False
    p = library.nfo_path("movies", row)
    if title and not p.is_file():
        library.edit(db, "movies", movie_id, {"collection": title})  # creates a base NFO like TMM does after an edit
        row = db.one("SELECT * FROM movies WHERE id=?", (movie_id,))
        p = library.nfo_path("movies", row)
    if p.is_file():
        nfo.patch(p, {"set": {"name": title, "overview": plot, "tmdb_id": tid} if title else None})
    db.update("movies", movie_id, {"collection": title or None, "collection_id": (tid or None) if title else None,
                                   "nfo": str(p) if p.is_file() else row.get("nfo")})
    return True


def _clean_movie_art(db: DB, movie_id: int) -> None:
    """TMM MovieSetArtworkHelper.cleanMovieSetArtworkInMovieFolder: movieset-*.jpg in the movie's own folder."""
    row = db.one("SELECT dir, multi, datasource FROM movies WHERE id=?", (movie_id,))
    if not row or row["multi"] or row["dir"] == row["datasource"]:
        return
    d = Path(row["dir"])
    for t in SET_ART:
        for e in EXTS:
            (d / f"movieset-{t}{e}").unlink(missing_ok=True)


def _set_folder(title: str) -> Path | None:
    folder = (config.get().get("movieset_data_folder") or "").strip()
    return Path(folder) / safe_name(title) if folder else None


def _sync_set_nfo(old_title: str, s: dict) -> None:
    """Data-folder style: keep <folder>/<set name>/<set name>.nfo in step with the set (rename folder + files)."""
    old, new = _set_folder(old_title), _set_folder(s["title"])
    if not new:
        return
    if old and old != new and old.is_dir() and not new.exists():
        old.rename(new)
        old_nfo = new / f"{safe_name(old_title)}.nfo"
        if old_nfo.is_file():
            old_nfo.replace(new / f"{safe_name(s['title'])}.nfo")
    p = new / f"{safe_name(s['title'])}.nfo"
    if p.is_file():
        nfo.patch(p, {"title": s["title"], "sorttitle": s.get("sorttitle") or s["title"], "plot": s.get("plot")})


def update_set(db: DB, sid: int, ch: dict) -> dict | None:
    """TMM movie set editor: title / plot / sort title / TMDB id. A changed title (or plot / id) is written to the
    NFO of every member movie, so Emby / Kodi follow the new collection name. Renaming onto an existing set merges."""
    s = db.one("SELECT * FROM moviesets WHERE id=?", (sid,))
    if not s:
        return None
    mem = {m["id"] for m in members_of(db, s)}
    title = (ch.get("title") if ch.get("title") is not None else s["title"]).strip() or s["title"]
    plot = ch.get("plot", s["plot"])
    sort = ch.get("sorttitle", s["sorttitle"])
    tid = s["tmdb_id"]
    if "tmdb_id" in ch:
        try:
            tid = int(ch["tmdb_id"]) if ch["tmdb_id"] not in (None, "") else None
        except (TypeError, ValueError):
            tid = s["tmdb_id"]
    merged = None
    other = db.one("SELECT * FROM moviesets WHERE title=? AND id != ?", (title, sid))
    if other:
        mem |= {m["id"] for m in members_of(db, other)}
        tid = tid or other["tmdb_id"]
        plot = plot or other["plot"]
        sort = sort or other["sorttitle"]
        merged = other["title"]
        db.execute("DELETE FROM moviesets WHERE id=?", (other["id"],))
    db.update("moviesets", sid, {"title": title, "plot": plot or None, "sorttitle": sort or None, "tmdb_id": tid})
    written = skipped = 0
    for mid in mem:
        if _write_member(db, mid, title, plot, tid):
            written += 1
        else:
            skipped += 1
    new = db.one("SELECT * FROM moviesets WHERE id=?", (sid,))
    _sync_set_nfo(s["title"], new)
    return {"id": sid, "name": title, "movies": written, "skipped_locked": skipped, "merged": merged}


def set_members(db: DB, sid: int, add: list[int], remove: list[int]) -> dict | None:
    """TMM insertMovie / removeMovie: members change in DB + movie NFO (<set> added / removed)."""
    s = db.one("SELECT * FROM moviesets WHERE id=?", (sid,))
    if not s:
        return None
    n_add = n_rm = 0
    for mid in remove or []:
        if _write_member(db, mid, None, None, None):
            _clean_movie_art(db, mid)
            n_rm += 1
    for mid in add or []:
        if _write_member(db, mid, s["title"], s["plot"], s["tmdb_id"]):
            n_add += 1
    return {"added": n_add, "removed": n_rm}


def create_set(db: DB, title: str, movie_ids: list[int] | None = None, tmdb_id: int | None = None,
               plot: str | None = None) -> dict:
    title = (title or "").strip()
    if not title:
        raise ValueError("請輸入電影系列名稱")
    if db.one("SELECT id FROM moviesets WHERE title=?", (title,)):
        raise ValueError("已經有同名的電影系列")
    s = get_set(db, title, tmdb_id, plot)
    if movie_ids:
        set_members(db, s["id"], movie_ids, [])
    return s


def delete_set(db: DB, sid: int) -> dict | None:
    """TMM MovieList.removeMovieSet: every member leaves the set (NFO rewritten), set files are deleted."""
    s = db.one("SELECT * FROM moviesets WHERE id=?", (sid,))
    if not s:
        return None
    mem = members_of(db, s)
    for m in mem:
        if _write_member(db, m["id"], None, None, None):
            _clean_movie_art(db, m["id"])
    d = _set_folder(s["title"])
    if d and d.is_dir():
        names = [f"{safe_name(s['title'])}.nfo"] + [f"{t}{e}" for t in SET_ART for e in EXTS]
        for n in names:
            (d / n).unlink(missing_ok=True)
        try:
            d.rmdir()  # only when empty
        except OSError:
            pass
    db.execute("DELETE FROM moviesets WHERE id=?", (sid,))
    return {"removed": len(mem)}


def fix_names(db: DB, sid: int | None = None) -> int:
    """Write the set's name / plot / id into every member movie whose NFO says something else (name linkage)."""
    n = 0
    sets = [db.one("SELECT * FROM moviesets WHERE id=?", (sid,))] if sid else db.query("SELECT * FROM moviesets")
    rows = _movie_rows(db)
    for s in filter(None, sets):
        for m in _members(rows, s):
            if m["collection"] != s["title"] or (s["tmdb_id"] and m["collection_id"] != s["tmdb_id"]):
                n += _write_member(db, m["id"], s["title"], s["plot"], s["tmdb_id"])
    return n


async def search(q: str) -> list[dict]:
    """TMM 「搜尋並擷取」 for sets: TMDB collection search (an id or a name)."""
    s = config.get()
    tm = Tmdb(s["tmdb_key"], s["language"], int(s["concurrency"]))
    try:
        q = (q or "").strip()
        if q.isdigit():
            try:
                c = await tm.collection(int(q), s["language"])
                found = [{"id": c["id"], "name": c.get("name"), "overview": c.get("overview"),
                          "poster_path": c.get("poster_path")}]
            except Exception:  # noqa: BLE001 - not an id after all
                found = []
            if found:
                return [_hit(x) for x in found]
        r = await tm.get("/search/collection", query=q)
        return [_hit(x) for x in r.get("results", [])]
    finally:
        await tm.close()


def _hit(x: dict) -> dict:
    return {"id": x["id"], "name": x.get("name"), "overview": x.get("overview") or "",
            "poster": IMG + "w185" + x["poster_path"] if x.get("poster_path") else None}


async def scrape_set(db: DB, sid: int, tmdb_id: int) -> dict | None:
    """Apply a TMDB collection to a set (title, plot, id) and push it to the member movies' NFOs."""
    s = db.one("SELECT * FROM moviesets WHERE id=?", (sid,))
    if not s:
        return None
    cfg = config.get()
    tm = Tmdb(cfg["tmdb_key"], cfg["language"], int(cfg["concurrency"]))
    try:
        c = await tm.collection(int(tmdb_id), cfg["language"])
    finally:
        await tm.close()
    return await asyncio.to_thread(update_set, db, sid, {"title": c.get("name") or s["title"],
                                                         "plot": c.get("overview") or "", "tmdb_id": c["id"]})


async def assign_task(db: DB, task, ids: list[int] | None) -> dict:
    """TMM MovieAssignMovieSetTask: for movies without a set, ask TMDB which collection they belong to and put them
    into the matching set (found by TMDB id first -> a renamed set keeps its own name), creating it if needed."""
    cfg = config.get()
    tm = Tmdb(cfg["tmdb_key"], cfg["language"], int(cfg["concurrency"]))
    if ids is None:
        rows = db.query("SELECT id, tmdb_id, title FROM movies WHERE tmdb_id IS NOT NULL AND "
                        "(collection IS NULL OR collection = '') AND (special IS NULL OR special = '')")
    else:
        rows = [r for r in (db.one("SELECT id, tmdb_id, title, collection FROM movies WHERE id=?", (i,)) for i in ids)
                if r and r["tmdb_id"] and not r.get("collection")]
    task.total = len(rows)
    assigned = 0
    try:
        for i, r in enumerate(rows):
            if task.cancelled:
                break
            try:
                d = await tm.get(f"/movie/{r['tmdb_id']}", language=cfg["language"])
                col = d.get("belongs_to_collection") or {}
                if col.get("id"):
                    local = find_set(db, col.get("name"), col["id"])
                    if local:
                        s = get_set(db, local["title"], col["id"], local.get("plot"))
                    else:
                        c = await tm.collection(col["id"], cfg["language"])
                        s = get_set(db, c.get("name") or col.get("name"), col["id"], c.get("overview"))
                    if await asyncio.to_thread(_write_member, db, r["id"], s["title"], s.get("plot"), s["tmdb_id"]):
                        assigned += 1
                        task.message = f"{r['title']} → {s['title']}"
            except Exception as e:  # noqa: BLE001 - keep going
                task.errors.append(f"{r['title']}: {e}")
            task.done = i + 1
    finally:
        await tm.close()
    return {"checked": len(rows), "assigned": assigned}
