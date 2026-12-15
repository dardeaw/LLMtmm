"""tmm-web: FastAPI entry point. Run: uvicorn app.main:app --host 0.0.0.0 --port 4100 --workers 1"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import agent, ai_scrape, ai_write, config, library, llm, llm_provider, mediainfo, nfo as nfo_mod, renamer, scanner, scrape, sets, update as upd
from .db import get as get_db
from .tasks import manager
from .tmdb import IMG, Tmdb, TmdbError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = FastAPI(title="tmm-web")
STATIC = Path(__file__).resolve().parent.parent / "static"
THUMBS = config.DATA_DIR / "cache" / "thumbs"

# list views get everything needed for columns / filters / duplicates, but not the heavy text (plot, actors)
MOVIE_COLS = ("id, path, dir, datasource, multi, disc, title, original_title, year, edition, tmdb_id, imdb_id, "
              "rating, votes, poster, status, message, parsed_title, parsed_year, ignored, special, added, art_v, "
              "size, runtime, genres, tags, studios, countries, mpaa, premiered, sorttitle, collection, "
              "collection_id, watched, locked, art, mi, subs, nfo, dateadded, trailer, userrating, directors")
KINDS = ("movies", "shows")


def _404(x):
    if not x:
        raise HTTPException(404, "not found")
    return x


def _kind(kind: str) -> str:
    if kind not in KINDS:
        raise HTTPException(404)
    return kind


@app.exception_handler(TmdbError)
async def _tmdb_err(_, exc: TmdbError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


# ---------------------------------------------------------------- settings
SECRET_KEYS = ("tmdb_key", "fanart_key", "llm_key", "llm_search_key")


@app.get("/api/settings")
def get_settings():
    s = dict(config.get())
    for k in SECRET_KEYS:
        v = s.get(k) or ""
        s[k] = ("•" * 8 + v[-4:]) if v else ""
        s[k + "_set"] = bool(v)
    s["llm_profiles"] = {p: {**v, "key": ("•" * 8 + v["key"][-4:]) if v.get("key") else "", "key_set": bool(v.get("key"))}
                         for p, v in (s.get("llm_profiles") or {}).items()}
    _r = llm_provider.resolve_active()
    s["llm_resolved_ok"] = bool(_r.get("ok"))
    s["llm_resolved_provider"] = _r.get("provider") or ""
    s["llm_resolved_model"] = _r.get("model") or ""
    s["tmm_import_dir"] = str(config.TMM_IMPORT_DIR)
    s["tmm_import_available"] = config.TMM_IMPORT_DIR.is_dir()
    return s


@app.put("/api/settings")
def put_settings(changes: dict = Body(...)):
    for k in SECRET_KEYS:
        if str(changes.get(k, "")).startswith("•"):
            changes.pop(k)
    if isinstance(changes.get("llm_profiles"), dict):  # masked keys keep the stored key of that provider
        old = config.get().get("llm_profiles") or {}
        for p, v in changes["llm_profiles"].items():
            if str(v.get("key", "")).startswith("•"):
                v["key"] = (old.get(p) or {}).get("key", "")
            v.pop("key_set", None)
    config.update(changes)
    return get_settings()


@app.post("/api/settings/import-tmm")
def import_tmm():
    if not config.TMM_IMPORT_DIR.is_dir():
        raise HTTPException(400, f"找不到 TMM 設定資料夾 {config.TMM_IMPORT_DIR}")
    _, notes = config.reimport()
    return {"imported": notes, "settings": get_settings()}


@app.post("/api/settings/test-tmdb")
async def test_tmdb(key: str = Body("", embed=True)):
    """Tests the key typed in the form if given (so it can be checked before saving), else the saved one."""
    s = config.get()
    key = key.strip() or s["tmdb_key"]
    if not key:
        raise HTTPException(400, "尚未設定 TMDB API Key")
    tm = Tmdb(key, s["language"])
    try:
        r = await tm.search("movie", "Inception", 2010)
    finally:
        await tm.close()
    return {"ok": True, "sample": r[0]["title"] if r else None}


@app.get("/api/llm/providers")
def llm_providers():
    """Saved providers (key masked) + current + preset catalog for the dialog."""
    data = llm_provider.list_providers()
    data["presets"] = llm.PROVIDERS
    r = llm_provider.resolve_active()
    data["resolved"] = {"ok": bool(r.get("ok")), "provider": r.get("provider") or "",
                        "model": r.get("model") or "", "base": r.get("base") or ""}
    return data


@app.post("/api/llm/providers")
def llm_add_provider(body: dict = Body(...)):
    try:
        entry = llm_provider.add_provider(body.get("label", ""), body.get("base", ""),
                                          body.get("key", ""), body.get("models") or [])
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"bSuccess": True, "provider": entry}


@app.delete("/api/llm/providers/{pid}")
def llm_delete_provider(pid: str):
    if llm_provider.delete_provider(pid):
        return {"bSuccess": True}
    raise HTTPException(400, "僅可刪除自建供應商")


@app.post("/api/llm/providers/{pid}/test")
async def llm_test_provider(pid: str):
    return await llm_provider.test_provider(pid)


@app.post("/api/llm/providers/models")
async def llm_remote_models(base: str = Body("", embed=True), key: str = Body("", embed=True)):
    """Auto-fill: model list of a base URL with the key typed in the form."""
    try:
        return {"ok": True, "models": await llm_provider.list_remote_models(base, key)}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/llm/active")
def llm_active_get():
    return llm_provider.get_active()


@app.post("/api/llm/active")
def llm_active_set(body: dict = Body(...)):
    return llm_provider.set_active(body.get("provider", ""), body.get("model", ""))


@app.get("/api/llm/opencode-presets")
def llm_opencode_presets():
    return llm_provider.opencode_presets()


# ---- legacy endpoints (kept for backward compatibility) ----
def _llm_key_for(provider: str, typed: str) -> str:
    """Key typed in the form, or (masked / blank) the one saved for that provider."""
    typed = (typed or "").strip()
    if typed and not typed.startswith("•"):
        return typed
    p = llm_provider._find(provider)
    if p and p.get("key"):
        return p["key"]
    s = config.get()
    saved = ((s.get("llm_profiles") or {}).get(provider) or {}).get("key") or ""
    return saved or (s.get("llm_key") if s.get("llm_provider") == provider else "")


@app.post("/api/settings/llm-models")
async def llm_models(provider: str = Body("", embed=True), base_url: str = Body("", embed=True), key: str = Body("", embed=True)):
    """Model list of a provider with the key typed in the form -> what the settings page offers to pick from."""
    k = _llm_key_for(provider, key)
    try:
        return {"models": await llm.list_models(provider, base_url, k)}
    except llm.LlmError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/settings/test-llm")
async def test_llm(provider: str = Body("", embed=True), base_url: str = Body("", embed=True), model: str = Body("", embed=True),
                   key: str = Body("", embed=True)):
    """Tries the LLM settings typed in the form with a tiny request."""
    s = config.get()
    cfg = {**s, "llm_provider": provider or s.get("llm_provider"), "llm_base_url": base_url.strip() or s["llm_base_url"],
           "llm_model": model.strip() or s["llm_model"], "llm_key": _llm_key_for(provider or s.get("llm_provider"), key)}
    if not cfg["llm_key"] and cfg["llm_provider"] != "local":
        raise HTTPException(400, "尚未設定 LLM 金鑰")
    try:
        text = await llm.chat([{"role": "user", "content": "Reply with the single word: ok"}], max_tokens=300, cfg=cfg)
    except llm.LlmError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True, "reply": text.strip()[:60]}


@app.get("/api/scrape-options")
def scrape_options():
    """Catalogue for the scrape options dialog (TMM 「刮削以下項目」) + the current defaults."""
    s = config.get()
    lab = scrape.FIELD_LABELS
    return {"fields": {"movies": [[k, lab[k]] for k in scrape.MOVIE_FIELDS],
                       "shows": [[k, lab[k]] for k in scrape.SHOW_FIELDS],
                       "episodes": [[k, lab[k]] for k in scrape.EPISODE_FIELDS]},
            "art": {"movies": [[k, scrape.ART_LABELS[k]] for k in scrape.MOVIE_ART],
                    "shows": [[k, scrape.ART_LABELS[k]] for k in scrape.SHOW_ART]},
            "defaults": {"movies": {"fields": s["movie_fields"], "art": s["movie_art"]},
                         "shows": {"fields": s["show_fields"], "art": s["show_art"],
                                   "episode_fields": s["episode_fields"]},
                         "language": s["language"]},
            "fanart_key_set": bool(s.get("fanart_key"))}


def _browse_roots() -> list[str]:
    env = os.environ.get("TMMWEB_BROWSE_ROOTS")
    if env:
        return [r for r in env.split(",") if r.strip()]
    return ["/media"] if Path("/media").is_dir() and os.name != "nt" else [str(Path.home())]


@app.get("/api/fs/dirs")
def fs_dirs(path: str = ""):
    """Folder picker: list sub-folders, limited to what the container mounts (TMMWEB_BROWSE_ROOTS, default /media)."""
    roots = _browse_roots()
    if not path:
        return {"path": "", "parent": None, "dirs": [{"name": r, "path": r} for r in roots]}
    rp = os.path.realpath(path)
    root = next((r for r in roots if rp == os.path.realpath(r) or rp.startswith(os.path.realpath(r).rstrip(os.sep) + os.sep)), None)
    if not root or not os.path.isdir(rp):
        raise HTTPException(400, "不在可瀏覽範圍內")
    try:
        names = sorted((e.name for e in os.scandir(rp) if e.is_dir() and not e.name.startswith((".", "@", "#"))),
                       key=str.lower)
    except PermissionError:
        raise HTTPException(403, "沒有讀取權限")
    parent = None if rp == os.path.realpath(root) else os.path.dirname(path.rstrip("/\\"))
    return {"path": path, "parent": parent if parent is not None else "",
            "dirs": [{"name": n, "path": os.path.join(path, n)} for n in names]}


@app.post("/api/settings/rename-sample")
def rename_sample(template: str = Body(..., embed=True), kind: str = Body("movie", embed=True)):
    """Render a renamer template with sample values for the live preview in settings."""
    if kind in ("episode", "show", "season"):
        vals = {"showTitle": "灌籃高手", "title": "籃球天才誕生", "seasonNr": 1, "seasonNr2": "01",
                "episodeNr": 1, "episodeNr2": "01", "year": 1993, "showYear": 1993, "showOriginalTitle": "SLAM DUNK"}
    else:
        vals = {"title": "全面啟動", "originalTitle": "Inception", "year": 2010, "edition": "", "sorttitle": "全面啟動",
                "imdb": "tt1375666", "tmdb": 27205, "videoFormat": "1080p", "audioCodec": "DTS", "videoCodec": "AVC",
                "audioChannels": "6ch", "certification": "PG-13", "collection": "", "genre": "動作", "decade": "2010s"}
    return {"result": renamer.render(template, vals)}


# ---------------------------------------------------------------- tasks
@app.get("/api/tasks")
def list_tasks():
    return [t.as_dict() for t in manager.tasks]


@app.post("/api/tasks/{tid}/cancel")
def cancel_task(tid: int):
    t = _404(manager.get(tid))
    t.cancelled = True
    return t.as_dict()


@app.post("/api/scan")
async def start_scan(kind: str = Body("all", embed=True), source: str = Body("", embed=True)):
    """Update data sources: all of a kind, or one data source (TMM 「更新單一資料來源」)."""
    kinds = ["movie", "tv"] if kind == "all" else [kind]
    started = []
    for k in kinds:
        if manager.running(f"scan-{k}"):
            continue
        fn = scanner.scan_movies if k == "movie" else scanner.scan_tv
        label = ("掃描電影" if k == "movie" else "掃描電視劇") + (f"：{Path(source).name}" if source else "")

        async def run(t, fn=fn):
            r = await asyncio.to_thread(fn, get_db(), t, source or None)
            start_thumb_warm()  # new posters found by the scan -> make their thumbnails now, not on first view
            return r
        started.append(manager.start(label, f"scan-{k}", run).as_dict())
    return started


@app.post("/api/{kind}/rescan-batch")
async def rescan_batch(kind: str, ids: list[int] = Body(..., embed=True)):
    """TMM 「更新所選項目」: re-read files / NFO / artwork of the selection only."""
    _kind(kind)

    def run(t):
        db = get_db()
        t.total = len(ids)
        for i, rid in enumerate(ids):
            (scanner.rescan_movie if kind == "movies" else scanner.rescan_show)(db, rid)
            t.done = i + 1
        return {"rescanned": len(ids)}
    return manager.start(f"重新讀取 {len(ids)} 項", f"rescan-{kind}", lambda t: asyncio.to_thread(run, t)).as_dict()


@app.post("/api/mediainfo")
async def run_mediainfo(kind: str = Body("all", embed=True), ids: list[int] | None = Body(None, embed=True),
                        force: bool = Body(False, embed=True)):
    """TMM 「更新媒體資訊」 (resolution, codecs, audio/subtitle languages)."""
    if manager.running("mediainfo"):
        raise HTTPException(409, "媒體資訊任務已在執行")
    t = manager.start("讀取媒體資訊", "mediainfo",
                      lambda task: asyncio.to_thread(mediainfo.update, get_db(), task, kind, ids, force))
    return t.as_dict()


# ---------------------------------------------------------------- library lists
def _filters(q: str, status: str, source: str):
    where, args = [], []
    if q:
        where.append("(title LIKE ? OR original_title LIKE ? OR parsed_title LIKE ? OR dir LIKE ?)")
        args += [f"%{q}%"] * 4
    if status == "ignored":
        where.append("ignored=1")
    else:
        where.append("ignored=0")
        if status:
            where.append("status=?")
            args.append(status)
    if source:
        where.append("datasource=?")
        args.append(source)
    return (" WHERE " + " AND ".join(where)) if where else "", args


# Shows: a "scraped" show that still has unscraped episodes counts as 未刮削 (status 'new') everywhere —
# list, chips and the 「刮削未刮削的」 batch — like TMM marks shows with new episodes.
SHOWS_Q = (
    "(SELECT s.id, s.dir, s.datasource, s.title, s.original_title, s.year, s.tmdb_id, s.imdb_id, s.rating, s.votes, "
    "s.poster, s.message, s.parsed_title, s.parsed_year, s.ignored, s.added, s.art_v, s.status AS show_status, "
    "s.genres, s.tags, s.studios, s.countries, s.mpaa, s.premiered, s.sorttitle, s.watched, s.locked, s.art, "
    "s.aired_status, s.nfo, s.ep_order, s.dateadded, s.trailer, s.userrating, "
    "(SELECT COUNT(*) FROM episodes e WHERE e.show_id=s.id) AS ep_count, "
    "(SELECT COUNT(*) FROM episodes e WHERE e.show_id=s.id AND e.status='scraped') AS ep_scraped, "
    "(SELECT COUNT(*) FROM episodes e WHERE e.show_id=s.id AND e.season<0) AS ep_uncat, "
    "(SELECT COUNT(*) FROM episodes e WHERE e.show_id=s.id AND e.watched=1) AS ep_watched FROM shows s)")
SHOWS_EFF = (f"(SELECT x.*, CASE WHEN x.show_status='scraped' AND x.ep_scraped < x.ep_count THEN 'new' "
             f"ELSE x.show_status END AS status FROM {SHOWS_Q} x)")


def _counts(db, table: str) -> dict:
    src = SHOWS_EFF if table == "shows" else table
    c = {r["st"]: r["n"] for r in db.query(f"SELECT status st, COUNT(*) n FROM {src} WHERE ignored=0 GROUP BY status")}
    c["ignored"] = db.one(f"SELECT COUNT(*) n FROM {table} WHERE ignored=1")["n"]
    return c


def _slim_mi(r: dict) -> None:
    mi = r.get("mi") or {}
    r["mi"] = {k: mi.get(k) for k in ("res", "vcodec", "acodec", "ach", "hdr", "alangs", "slangs", "minutes",
                                      "container") if mi.get(k) not in (None, "", [])}
    r["art"] = sorted((r.get("art") or {}).keys())


@app.get("/api/movies")
def movies(q: str = "", status: str = "", source: str = ""):
    w, a = _filters(q, status, source)
    db = get_db()
    rows = db.query(f"SELECT {MOVIE_COLS} FROM movies{w} ORDER BY COALESCE(title, parsed_title) COLLATE NOCASE", a)
    for r in rows:
        _slim_mi(r)
    return {"items": rows, "counts": _counts(db, "movies")}


def show_ids_by_status(status: str) -> list[int]:
    w, a = _filters("", status, "")
    return [r["id"] for r in get_db().query(f"SELECT id FROM {SHOWS_EFF}{w}", a)]


@app.get("/api/shows")
def shows(q: str = "", status: str = "", source: str = ""):
    w, a = _filters(q, status, source)
    db = get_db()
    rows = db.query(f"SELECT * FROM {SHOWS_EFF}{w} ORDER BY COALESCE(title, parsed_title) COLLATE NOCASE", a)
    # per-season counts (TMM-style show -> season tree): {show_id: [[season, episodes, scraped], ...]}
    per: dict[int, list] = {}
    for r in db.query("SELECT show_id, season, COUNT(*) n, SUM(status='scraped') k FROM episodes "
                      "GROUP BY show_id, season ORDER BY show_id, season"):
        per.setdefault(r["show_id"], []).append([r["season"], r["n"], r["k"]])
    eps_by: dict[int, list] = {}
    for e in db.query("SELECT show_id, season, episode, episodes, tmdb_se FROM episodes"):
        eps_by.setdefault(e["show_id"], []).append(e)
    tm_eps = {r["id"]: r["tmdb_eps"] for r in db.query("SELECT id, tmdb_eps FROM shows")}
    for r in rows:
        r["seasons"] = per.get(r["id"], [])
        r["missing"] = library.missing_count({"tmdb_eps": tm_eps.get(r["id"])}, eps_by.get(r["id"], [])) \
            if tm_eps.get(r["id"]) else None
        r["art"] = sorted((r.get("art") or {}).keys())
    return {"items": rows, "counts": _counts(db, "shows")}


@app.get("/api/{kind}/duplicates")
def duplicates(kind: str):
    """TMM 「重複的項目」 filter: same TMDB id, or same title + year when there is no id."""
    _kind(kind)
    rows = get_db().query(f"SELECT id, tmdb_id, imdb_id, title, year FROM {kind} WHERE ignored=0")
    groups: dict = {}
    for r in rows:
        key = ("t", r["tmdb_id"]) if r["tmdb_id"] else (("i", r["imdb_id"]) if r["imdb_id"]
                                                          else ("n", (r["title"] or "").lower(), r["year"]))
        groups.setdefault(key, []).append(r["id"])
    return {"ids": [i for g in groups.values() if len(g) > 1 for i in g]}


@app.get("/api/{kind}/export.csv")
def export(kind: str, ids: str = ""):
    _kind(kind)
    data = movies()["items"] if kind == "movies" else shows()["items"]
    if ids:
        want = {int(x) for x in ids.split(",") if x.strip().isdigit()}
        data = [r for r in data if r["id"] in want]
    if kind == "movies":
        mi = {r["id"]: r["mi"] for r in get_db().query("SELECT id, mi FROM movies")}
        for r in data:
            r["mi"] = mi.get(r["id"]) or {}
    return Response(library.export_csv(kind, data), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="tmm-{kind}.csv"'})


def _art_versions(row: dict) -> dict:
    """mtime of every artwork file -> image URLs change when a file is replaced (browser cache is per URL)."""
    out = {}
    for k, p in list((row.get("art") or {}).items()) + [("poster", row.get("poster")), ("fanart", row.get("fanart"))]:
        mt = scanner.mtime(p) if p and not str(p).isdigit() else None
        if mt:
            out[k] = int(mt)
    return out


@app.get("/api/movies/{mid}")
def movie(mid: int):
    m = _404(get_db().one("SELECT * FROM movies WHERE id=?", (mid,)))
    m["art_mt"] = _art_versions(m)
    m["search_title"] = scrape.default_search_title(m, "movie")
    m["search_explain"] = scrape.explain_search_title(m, "movie")
    return m


@app.get("/api/shows/{sid}")
def show(sid: int):
    db = get_db()
    sh = _404(db.one("SELECT * FROM shows WHERE id=?", (sid,)))
    sh["art_mt"] = _art_versions(sh)
    sh["episodes"] = db.query("SELECT * FROM episodes WHERE show_id=? ORDER BY season, episode", (sid,))
    missing = sum(1 for e in sh["episodes"] if e["status"] != "scraped")
    if sh["status"] == "scraped" and missing:
        sh["status"] = "new"
        sh["message"] = sh.get("message") or f"有 {missing} 集還沒刮削（劇集資料已刮，新增的集數要再刮一次）"
    sh["missing_episodes"] = library.missing_episodes(sh, sh["episodes"])
    sh["search_title"] = scrape.default_search_title(sh, "tv")
    sh["search_explain"] = scrape.explain_search_title(sh, "tv", [Path(e["path"]).name for e in sh["episodes"]])
    sh.pop("tmdb_eps", None)
    return sh


# ---------------------------------------------------------------- collections (movie sets)
@app.get("/api/collections")
def collections():
    """TMM 「電影系列」 list: name, movie count, NFO / artwork state, members."""
    return sets.list_sets(get_db())


@app.get("/api/collections/search")
async def collections_search(q: str = Query(...)):
    """TMM 「搜尋並擷取」 for sets: TMDB collection search (name or TMDB id)."""
    if not config.get().get("tmdb_key"):
        raise HTTPException(400, "尚未設定 TMDB API Key")
    return await sets.search(q)


@app.post("/api/collections")
def collection_create(body: dict = Body(...)):
    """TMM 「新的電影系列」."""
    try:
        s = sets.create_set(get_db(), body.get("title"), body.get("movie_ids"), body.get("tmdb_id"), body.get("plot"))
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return s


@app.post("/api/collections/assign")
async def collections_assign(ids: list[int] | None = Body(None, embed=True)):
    """TMM 「指派電影集」: ask TMDB which collection movies without a set belong to. ids=None -> all of them."""
    if not config.get().get("tmdb_key"):
        raise HTTPException(400, "尚未設定 TMDB API Key")
    if manager.running("sets"):
        raise HTTPException(409, "電影集任務已在執行")
    return manager.start("指派電影集", "sets", lambda t: sets.assign_task(get_db(), t, ids)).as_dict()


@app.post("/api/collections/fix-names")
def collections_fix_names():
    """Write each set's name / plot / TMDB id into the NFO of members that still say something else."""
    return {"fixed": sets.fix_names(get_db())}


@app.get("/api/collections/{sid}")
async def collection_detail(sid: int):
    """One set + the movies of its TMDB collection that the library lacks (TMM 「顯示缺少的電影」)."""
    s = _404(get_db().one("SELECT * FROM moviesets WHERE id=?", (sid,)))
    out = {"id": sid, "name": s["title"], "plot": s["plot"] or "", "tmdb_id": s["tmdb_id"], "parts": []}
    if not s["tmdb_id"] or not config.get().get("tmdb_key"):
        return out
    tm = _tm()
    try:
        c = await tm.collection(s["tmdb_id"])
    except TmdbError:
        return out
    finally:
        await tm.close()
    have = {r["tmdb_id"]: r for r in get_db().query("SELECT id, tmdb_id, title FROM movies WHERE tmdb_id IS NOT NULL")}
    parts = sorted(c.get("parts", []), key=lambda p: p.get("release_date") or "9999")
    out["parts"] = [{"tmdb_id": p["id"], "title": p.get("title"), "date": p.get("release_date"),
                     "poster": IMG + "w185" + p["poster_path"] if p.get("poster_path") else None,
                     "library_id": (have.get(p["id"]) or {}).get("id")} for p in parts]
    return out


@app.put("/api/collections/{sid}")
def collection_edit(sid: int, changes: dict = Body(...)):
    """TMM movie set editor: title / plot / sort title / TMDB id -> members' NFO follow."""
    return _404(sets.update_set(get_db(), sid, changes))


@app.post("/api/collections/{sid}/members")
def collection_members(sid: int, add: list[int] = Body([], embed=True), remove: list[int] = Body([], embed=True)):
    return _404(sets.set_members(get_db(), sid, add, remove))


@app.post("/api/collections/{sid}/scrape")
async def collection_scrape(sid: int, tmdb_id: int = Body(..., embed=True), art: bool = Body(True, embed=True)):
    """Apply a chosen TMDB collection to the set (title / plot / id) and write set artwork (+ NFO with a data folder)."""
    r = _404(await sets.scrape_set(get_db(), sid, tmdb_id))
    if art and not manager.running("sets"):
        manager.start("電影集圖片", "sets", lambda t: sets.write_all(get_db(), t, [tmdb_id], False))
    return r


@app.delete("/api/collections/{sid}")
def collection_delete(sid: int):
    return _404(sets.delete_set(get_db(), sid))


@app.post("/api/collections/write")
async def write_collections(ids: list[int] | None = Body(None, embed=True), force: bool = Body(False, embed=True)):
    """Movie set NFO + artwork (TMM MovieSetArtworkHelper). ids=None -> every set of the library."""
    if not config.get().get("tmdb_key"):
        raise HTTPException(400, "尚未設定 TMDB API Key")
    if manager.running("sets"):
        raise HTTPException(409, "電影集任務已在執行")
    return manager.start("寫入電影集 NFO／圖片", "sets", lambda t: sets.write_all(get_db(), t, ids, force)).as_dict()


@app.put("/api/shows/{sid}/season/{sn}")
def edit_season(sid: int, sn: int, changes: dict = Body(...)):
    """Season editor: title (<namedseason>) and plot (<seasonplot>) in tvshow.nfo. Artwork: /artwork with season."""
    db = get_db()
    sh = _404(db.one("SELECT * FROM shows WHERE id=?", (sid,)))
    p = library.nfo_path("shows", sh)
    if not p.is_file():
        nfo_mod.write_tvshow(p, {"title": sh.get("title") or sh.get("parsed_title"), "year": sh.get("year")})
    ch = {}
    if "name" in changes:
        ch[f"namedseason:{sn}"] = (changes["name"] or "").strip() or None
    if "plot" in changes:
        ch[f"seasonplot:{sn}"] = (changes["plot"] or "").strip() or None
    nfo_mod.patch(p, ch)
    scanner.rescan_show(db, sid)
    return show(sid)


# ---------------------------------------------------------------- search / scrape
def _tm(concurrency: bool = False, language: str | None = None) -> Tmdb:
    s = config.get()
    return Tmdb(s["tmdb_key"], language or s["language"], int(s["concurrency"]) if concurrency else 4)


@app.get("/api/{kind}/{rid}/search")
async def search(kind: str, rid: int, q: str = "", year: int | None = None, language: str = ""):
    """Plain TMDB search only. The memory-guessing quick-suggest mode was
    removed on purpose: stale model knowledge cannot keep up with new
    releases, and on failure the UI now points the user at the two explicit
    AI actions (協助搜尋 = agent finds TMDB candidates; 刮削 = crawler draft)."""
    _kind(kind)
    db = get_db()
    row = _404(db.one(f"SELECT * FROM {kind} WHERE id=?", (rid,)))
    k = "movie" if kind == "movies" else "tv"
    q = q.strip() or scrape.default_search_title(row, k)
    tm = _tm(language=language or None)
    try:
        res = await tm.search(k, q, year, language or None)
    finally:
        await tm.close()
    # TMM marks results that are already in the library
    have = {r["tmdb_id"]: r for r in db.query(f"SELECT id, tmdb_id, title FROM {kind} WHERE tmdb_id IS NOT NULL")}
    for c in res:
        h = have.get(c["tmdb_id"])
        c["in_library"] = h["id"] if h and h["id"] != rid else None
    return {"query": q, "results": res}


@app.get("/api/{kind}/{rid}/ai-search")
async def ai_search(kind: str, rid: int, q: str = "", language: str = ""):
    """Tool-using AI search (web search + TMDB lookups, see agent.py): candidates with the AI's reason and what it looked up."""
    _kind(kind)
    if not llm.enabled():
        raise HTTPException(400, "還沒啟用 AI（設定頁 → AI 搜尋輔助）")
    db = get_db()
    row = _404(db.one(f"SELECT * FROM {kind} WHERE id=?", (rid,)))
    k = "movie" if kind == "movies" else "tv"
    q = q.strip() or scrape.default_search_title(row, k)
    tm = _tm(language=language or None)
    try:
        out = await agent.investigate(row, kind, q, tm, language or None)
    except llm.LlmError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        await tm.close()
    have = {r["tmdb_id"]: r for r in db.query(f"SELECT id, tmdb_id FROM {kind} WHERE tmdb_id IS NOT NULL")}
    for c in out["results"]:
        h = have.get(c["tmdb_id"])
        c["in_library"] = h["id"] if h and h["id"] != rid else None
    return {"query": q, **out}

@app.get("/api/tmdb/{kind}/{tmdb_id}/details")
async def tmdb_details(kind: str, tmdb_id: int, language: str = ""):
    """Detail pane of the search dialog (TMM chooser): tagline, overview, cast, crew of the highlighted result."""
    k = "movie" if kind in ("movie", "movies") else "tv"
    tm = _tm(language=language or None)
    try:  # light call (no images / videos): the pane must open fast
        d = await tm.get(f"/{k}/{tmdb_id}", language=language or None, append_to_response="credits,external_ids")
    finally:
        await tm.close()
    d["genres"] = [{"name": n} for n in scrape._tw([g["name"] for g in d.get("genres", [])], language or tm.language)]
    cast = d.get("credits", {}).get("cast", [])[:12]
    crew = d.get("credits", {}).get("crew", [])
    date = d.get("release_date") or d.get("first_air_date") or ""
    return {"title": d.get("title") or d.get("name"), "original_title": d.get("original_title") or d.get("original_name"),
            "tagline": d.get("tagline"), "overview": d.get("overview"), "date": date,
            "runtime": d.get("runtime") or (d.get("episode_run_time") or [None])[0],
            "genres": [g["name"] for g in d.get("genres", [])], "rating": d.get("vote_average"),
            "seasons": d.get("number_of_seasons"), "episodes": d.get("number_of_episodes"),
            "status": d.get("status"), "imdb_id": d.get("imdb_id") or d.get("external_ids", {}).get("imdb_id"),
            "poster": IMG + "w342" + d["poster_path"] if d.get("poster_path") else None,
            "directors": [c["name"] for c in crew if c.get("job") == "Director"][:3],
            "cast": [{"name": c.get("name"), "role": c.get("character"),
                      "photo": IMG + "w92" + c["profile_path"] if c.get("profile_path") else None} for c in cast]}


@app.post("/api/{kind}/{rid}/ai-scrape-draft")
async def ai_scrape_draft(kind: str, rid: int, q: str = "", mode: str = ""):
    """AI 刮削 step 1: crawl the web for a metadata draft (writes nothing).
    Manual only -- normal scraping/batch never calls this.
    mode="special" (movies only): identify parent show + season-0 episode."""
    _kind(kind)
    if not llm.enabled():
        raise HTTPException(400, "還沒啟用 AI（設定頁 → AI 搜尋輔助）")
    if not config.get().get("llm_agent"):
        raise HTTPException(400, "AI 刮削需要開啟「讓 AI 上網查資料」（設定頁 → AI 搜尋輔助）")
    db = get_db()
    row = _404(db.one(f"SELECT * FROM {kind} WHERE id=?", (rid,)))
    k = "movie" if kind == "movies" else "tv"
    q = q.strip() or scrape.default_search_title(row, k)
    cmode = "special" if (mode == "special" and kind == "movies") else "movie"
    try:
        out = await ai_scrape.crawl_draft(row, kind, q, mode=cmode)
    except llm.LlmError as e:
        raise HTTPException(400, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"query": q, **out}


@app.post("/api/{kind}/{rid}/ai-scrape-write")
async def ai_scrape_write(kind: str, rid: int, draft: dict = Body(..., embed=True),
                          opts: dict | None = Body(None, embed=True), confirm: bool = Body(False, embed=True),
                          mode: str = Body("", embed=True)):
    """AI 刮削 step 2: validate the (possibly edited) draft, download art, write NFO.
    mode="special" (movies): TMDB-aligned TV-special write, else draft special NFO."""
    _kind(kind)
    if not confirm:
        raise HTTPException(400, "需要 confirm=true 才會寫入")
    if not llm.enabled():
        raise HTTPException(400, "還沒啟用 AI（設定頁 → AI 搜尋輔助）")
    try:
        if mode == "special" and kind == "movies":
            r = await ai_write.scrape_special_ai(get_db(), rid, draft or {}, opts)
        else:
            r = await ai_write.scrape_ai(get_db(), kind, rid, draft or {}, opts)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"result": r, "via": "ai_scrape", "item": movie(rid) if kind == "movies" else show(rid)}


@app.post("/api/{kind}/{rid}/scrape")
async def scrape_one(kind: str, rid: int, tmdb_id: int | None = Body(None, embed=True),
                     opts: dict | None = Body(None, embed=True)):
    _kind(kind)
    s = config.get()
    tm = Tmdb(s["tmdb_key"], (opts or {}).get("language") or s["language"], int(s["concurrency"]))
    try:
        if kind == "movies":
            r = await scrape.scrape_movie(get_db(), tm, rid, tmdb_id, opts)
        else:
            r = await scrape.scrape_show(get_db(), tm, rid, tmdb_id, opts=opts)
    finally:
        await tm.close()
    return {"result": r, "item": movie(rid) if kind == "movies" else show(rid)}


@app.get("/api/tmdb/search-tv")
async def tmdb_search_tv(q: str):
    """Shows to pick the parent series of a special from (search dialog → 電視劇特別篇)."""
    tm = _tm()
    try:
        return {"results": await tm.search("tv", q.strip())}
    finally:
        await tm.close()


@app.get("/api/tmdb/tv/{tv_id}/specials")
async def tmdb_specials(tv_id: int, q: str = ""):
    tm = _tm()
    try:
        return await scrape.tv_specials(tm, tv_id, q)
    finally:
        await tm.close()


@app.post("/api/movies/{mid}/scrape-special")
async def scrape_special(mid: int, tv_id: int = Body(..., embed=True), episode: int = Body(..., embed=True)):
    _404(get_db().one("SELECT id FROM movies WHERE id=?", (mid,)))
    tm = _tm()
    try:
        r = await scrape.scrape_special(get_db(), tm, mid, tv_id, episode)
    finally:
        await tm.close()
    return {"result": r, "item": movie(mid)}


@app.get("/api/shows/{sid}/episode-orders")
async def episode_orders(sid: int, tmdb_id: int | None = None):
    """Choices for the show's episode matching: built-in orders + the TMDB episode groups (DVD order…).
    tmdb_id: groups of a search result (chosen in the search dialog before the first scrape)."""
    sh = _404(get_db().one("SELECT * FROM shows WHERE id=?", (sid,)))
    out = [{"value": k, "label": v} for k, v in scrape.EP_ORDERS.items()]
    tid = tmdb_id or sh.get("tmdb_id")
    if tid:
        tm = _tm()
        try:
            g = await tm.get(f"/tv/{tid}/episode_groups")
        except TmdbError:
            g = {}
        finally:
            await tm.close()
        types = {1: "原始播出", 2: "絕對", 3: "DVD", 4: "數位", 5: "故事線", 6: "製作", 7: "電視"}
        for x in g.get("results", []):
            out.append({"value": f"group:{x['id']}",
                        "label": f"TMDB 的另一種編法：{x.get('name')}（{types.get(x.get('type'), '其他')}順序，"
                                 f"{x.get('group_count')} 組 / {x.get('episode_count')} 集）"})
    return {"current": sh.get("ep_order") or "aired", "options": out}


def _valid_order(order: str) -> str:
    if order not in scrape.EP_ORDERS and not re.fullmatch(r"group:[0-9a-f]{8,40}", order):
        raise HTTPException(400, "未知的集數比對方式")
    return order


@app.put("/api/shows/{sid}/ep-order")
def set_ep_order(sid: int, order: str = Body(..., embed=True)):
    _404(get_db().one("SELECT id FROM shows WHERE id=?", (sid,)))
    get_db().update("shows", sid, {"ep_order": _valid_order(order)})
    return {"ok": True, "order": order}


@app.get("/api/shows/{sid}/match-preview")
async def match_preview(sid: int, order: str = "", tmdb_id: int | None = None):
    """TMM 「比較本機檔案與集數清單」: what every file would be matched to, without writing anything."""
    db = get_db()
    sh = _404(db.one("SELECT * FROM shows WHERE id=?", (sid,)))
    tid = tmdb_id or sh.get("tmdb_id")
    if not tid:
        raise HTTPException(400, "這部劇還沒對到 TMDB")
    eps = db.query("SELECT * FROM episodes WHERE show_id=?", (sid,))
    tm = _tm()
    try:
        d = await tm.tv(tid, fallback=None)
        rows = await scrape.preview_matches(tm, d, eps, _valid_order(order or sh.get("ep_order") or "aired"))
    finally:
        await tm.close()
    return {"rows": rows, "matched": sum(1 for r in rows if r["tmdb_se"])}


@app.get("/api/shows/{sid}/best-order")
async def best_order(sid: int, tmdb_id: int | None = None):
    db = get_db()
    sh = _404(db.one("SELECT * FROM shows WHERE id=?", (sid,)))
    tid = tmdb_id or sh.get("tmdb_id")
    if not tid:
        raise HTTPException(400, "這部劇還沒對到 TMDB")
    tm = _tm()
    try:
        d = await tm.tv(tid, fallback=None)
        best, n, counts = await scrape.best_order(tm, d, db.query("SELECT * FROM episodes WHERE show_id=?", (sid,)))
    finally:
        await tm.close()
    return {"best": best, "matched": n, "counts": counts}


@app.post("/api/shows/{sid}/scrape-episodes")
async def scrape_episodes(sid: int, episode_ids: list[int] | None = Body(None, embed=True),
                          opts: dict | None = Body(None, embed=True)):
    """Scrape only some episodes with the show's known TMDB id. episode_ids=None -> all unscraped episodes.
    tvshow.nfo, show artwork and the other episodes are not touched."""
    db = get_db()
    sh = _404(db.one("SELECT * FROM shows WHERE id=?", (sid,)))
    if not sh.get("tmdb_id"):
        raise HTTPException(400, "這部劇還沒對到 TMDB，請先「搜尋並刮削」整部劇")
    if episode_ids is None:
        episode_ids = [e["id"] for e in db.query("SELECT id FROM episodes WHERE show_id=? AND status!='scraped'", (sid,))]
    if not episode_ids:
        raise HTTPException(400, "沒有要刮的集數")
    tm = _tm(True, (opts or {}).get("language"))
    try:
        r = await scrape.scrape_show(db, tm, sid, sh["tmdb_id"], episode_ids=set(episode_ids), opts=opts)
    finally:
        await tm.close()
    return {"result": r, "count": len(episode_ids), "item": show(sid)}


@app.get("/api/shows/{sid}/tmdb-episodes")
async def tmdb_episodes(sid: int, refresh: bool = False):
    """Full TMDB episode list for the episode chooser (TMM 「搜尋單集」)."""
    db = get_db()
    sh = _404(db.one("SELECT * FROM shows WHERE id=?", (sid,)))
    if not sh.get("tmdb_id"):
        raise HTTPException(400, "這部劇還沒對到 TMDB")
    if refresh or not sh.get("tmdb_eps"):
        tm = _tm()
        try:
            await scrape.refresh_episode_list(db, tm, sid)
        finally:
            await tm.close()
        sh = db.one("SELECT * FROM shows WHERE id=?", (sid,))
    return {"episodes": [{"season": s, "episode": e, "title": t, "aired": a} for s, e, t, a in sh["tmdb_eps"]]}


@app.post("/api/shows/refresh-episode-lists")
async def refresh_episode_lists(ids: list[int] = Body(..., embed=True)):
    """TMM 「取得缺集資料」 for the selected shows (nothing on disk changes)."""
    async def run(t):
        db = get_db()
        tm = _tm()
        t.total = len(ids)
        try:
            for i, sid in enumerate(ids):
                if t.cancelled:
                    break
                try:
                    await scrape.refresh_episode_list(db, tm, sid)
                except TmdbError as e:
                    t.errors.append(str(e))
                t.done = i + 1
        finally:
            await tm.close()
        return {"shows": len(ids)}
    return manager.start(f"取得缺集資料 ({len(ids)})", "eplist", run).as_dict()


@app.put("/api/episodes/{eid}")
def edit_episode(eid: int, changes: dict = Body(...)):
    """Episode editor: assign a TMDB episode by hand (manual_se 'S01E05' / '' to clear), fix the file's own
    season/episode numbers, title, plot, watched — written to the episode NFO where one exists."""
    db = get_db()
    e = _404(db.one("SELECT * FROM episodes WHERE id=?", (eid,)))
    ch = {}
    if "manual_se" in changes:
        v = (changes["manual_se"] or "").strip().upper()
        if v and not scrape.parse_se(v):
            raise HTTPException(400, "格式要像 S01E05")
        ch["manual_se"] = v or None
    for k in ("season", "episode"):
        if changes.get(k) not in (None, ""):
            ch[k] = int(changes[k])
    if "episode" in ch:
        ch["episodes"] = [ch["episode"]]
    for k in ("title", "plot"):
        if k in changes:
            ch[k] = changes[k]
    db.update("episodes", eid, ch)
    nfo_ch = {k: ch[k] for k in ("season", "episode", "title", "plot") if k in ch}
    if nfo_ch and e.get("nfo") and Path(e["nfo"]).is_file():
        from . import nfo
        nfo.patch(Path(e["nfo"]), nfo_ch)
    if "watched" in changes:
        library.set_flags(db, "shows", [], watched=bool(changes["watched"]), episode_ids=[eid])
    return db.one("SELECT * FROM episodes WHERE id=?", (eid,))


def _episode_nfo_fields(e: dict) -> dict:
    """What the episode NFO editor shows: the NFO when there is one, else whatever the database knows."""
    from . import nfo
    p = Path(e["nfo"]) if e.get("nfo") else None
    d = nfo.read(p) if p and p.is_file() else None
    d = d or {}
    return {"title": d.get("title") or e.get("title") or "", "plot": d.get("plot") or e.get("plot") or "",
            "aired": d.get("premiered") or e.get("aired") or "", "runtime": d.get("runtime") or e.get("runtime"),
            "rating": d.get("rating") if d.get("rating") is not None else e.get("rating"),
            "directors": d.get("directors") or [], "writers": d.get("writers") or [],
            "season": e["season"], "episode": e["episode"], "has_nfo": bool(d), "watched": bool(e.get("watched"))}


@app.get("/api/episodes/{eid}/nfo-data")
def episode_nfo_data(eid: int):
    return _episode_nfo_fields(_404(get_db().one("SELECT * FROM episodes WHERE id=?", (eid,))))


@app.put("/api/episodes/{eid}/nfo")
def episode_nfo_save(eid: int, body: dict = Body(...)):
    """Hand-made episode NFO (title, plot, aired, runtime, rating, directors, writers): patches the existing NFO in place
    (everything else in it stays), or creates one next to the video. The episode then counts as scraped."""
    from . import nfo
    db = get_db()
    e = _404(db.one("SELECT * FROM episodes WHERE id=?", (eid,)))
    sh = _404(db.one("SELECT * FROM shows WHERE id=?", (e["show_id"],)))
    aired = (body.get("aired") or "").strip()
    if aired and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", aired):
        raise HTTPException(400, "播出日格式要像 2024-12-31")

    def num(k, lo, hi, cast):
        v = body.get(k)
        if v in (None, ""):
            return None
        try:
            v = cast(v)
        except (TypeError, ValueError):
            raise HTTPException(400, f"{k} 不是數字")
        if not lo <= v <= hi:
            raise HTTPException(400, f"{k} 要在 {lo}～{hi} 之間")
        return v

    runtime, rating = num("runtime", 0, 10000, int), num("rating", 0, 10, float)
    lst = lambda k: [str(x).strip() for x in (body.get(k) or []) if str(x).strip()]
    path = Path(e["nfo"]) if e.get("nfo") else scanner.episode_files(Path(e["path"]))["nfo"]
    if path.is_file():
        if len(nfo.read_all_episodes(path)) > 1:
            raise HTTPException(400, "這個 NFO 含多集，請用文字編輯器改")
        nfo.patch(path, {"title": (body.get("title") or "").strip(), "plot": body.get("plot") or "", "aired": aired,
                         "runtime": runtime, "rating": rating, "director": lst("directors"), "credits": lst("writers")})
    else:
        nfo.write_episode(path, {"title": (body.get("title") or "").strip(), "showtitle": sh.get("title") or sh.get("parsed_title"),
                                 "season": e["season"], "episode": e["episode"], "plot": body.get("plot") or "", "aired": aired,
                                 "runtime": runtime, "rating": rating, "directors": lst("directors"), "writers": lst("writers")})
    scanner.rescan_show(db, e["show_id"])
    return _episode_nfo_fields(_404(db.one("SELECT * FROM episodes WHERE path=?", (e["path"],))))

@app.post("/api/{kind}/scrape-batch")
async def scrape_batch(kind: str, ids: list[int] | None = Body(None, embed=True), only: str = Body("new", embed=True),
                       opts: dict | None = Body(None, embed=True), by_id: bool = Body(False, embed=True)):
    """ids=None -> all items whose status == only (new / review / error / all).
    by_id -> TMM 「刮削所選項目的資料」: re-scrape with the known TMDB id, no search."""
    _kind(kind)
    if not config.get().get("tmdb_key"):
        raise HTTPException(400, "尚未設定 TMDB API Key")
    k = "movie" if kind == "movies" else "tv"
    if manager.running(f"scrape-{k}"):
        raise HTTPException(409, "已有刮削任務在執行")
    if ids is None:  # bulk by status never touches ignored items; explicit ids (user selection) always run
        if kind == "shows":  # effective status: shows with unscraped episodes count as new
            ids = show_ids_by_status("" if only == "all" else only)
        else:
            sql = f"SELECT id FROM {kind} WHERE ignored=0" + ("" if only == "all" else " AND status=?")
            ids = [r["id"] for r in get_db().query(sql, () if only == "all" else (only,))]
    if not ids:
        raise HTTPException(400, "沒有符合的項目")
    label = f"{'用 TMDB 編號重刮' if by_id else '刮削'}{'電影' if k == 'movie' else '電視劇'} ({len(ids)})"
    t = manager.start(label, f"scrape-{k}", lambda task: scrape.batch(get_db(), k, ids, task, opts, by_id))
    return t.as_dict()


@app.post("/api/{kind}/ignore")
def set_ignored(kind: str, ids: list[int] = Body(..., embed=True), ignored: bool = Body(True, embed=True)):
    """Exclude items from the 未刮削 queue and batch scrapes (or bring them back). Survives rescans."""
    _kind(kind)
    db = get_db()
    for i in ids:
        db.update(kind, i, {"ignored": int(ignored)})
    return {"ok": True, "count": len(ids)}


@app.post("/api/{kind}/flags")
def set_flags(kind: str, ids: list[int] = Body([], embed=True), watched: bool | None = Body(None, embed=True),
              locked: bool | None = Body(None, embed=True), episode_ids: list[int] | None = Body(None, embed=True)):
    """Watched / locked (TMM 「切換已觀看」「鎖定」), written to the NFO."""
    _kind(kind)
    return {"count": library.set_flags(get_db(), kind, ids, watched, locked, episode_ids)}


@app.post("/api/{kind}/remove")
def remove_items(kind: str, ids: list[int] = Body(..., embed=True)):
    """TMM 「從資料庫移除」: files stay; they come back with the next update of the data source."""
    return {"count": library.remove(get_db(), _kind(kind), ids)}


@app.post("/api/{kind}/delete")
def delete_items(kind: str, ids: list[int] = Body([], embed=True), episode_ids: list[int] = Body([], embed=True)):
    """刪資料庫紀錄 + 附屬檔（NFO/圖片移到 .deletedByTMM）；影片本體永遠不搬、不刪。"""
    try:
        moved = library.delete(get_db(), _kind(kind), ids, episode_ids)
    except OSError as e:
        raise HTTPException(409, f"搬移失敗：{e}")
    return {"moved": moved}


@app.put("/api/{kind}/{rid}")
def edit_item(kind: str, rid: int, changes: dict = Body(...)):
    """TMM edit dialog -> DB + NFO (only the changed tags)."""
    _kind(kind)
    db = get_db()
    row = _404(db.one(f"SELECT * FROM {kind} WHERE id=?", (rid,)))
    if row.get("locked") and "locked" not in changes:
        raise HTTPException(409, "已鎖定，先解除鎖定再編輯")
    library.edit(db, kind, rid, changes)
    return movie(rid) if kind == "movies" else show(rid)


@app.post("/api/{kind}/bulk-edit")
def bulk_edit(kind: str, ids: list[int] = Body(..., embed=True), set_: dict = Body({}, embed=True, alias="set"),
              add: dict = Body({}, embed=True), remove: dict = Body({}, embed=True)):
    """TMM bulk editor: set fields / add or remove genres, tags, studios, countries on many items."""
    return {"count": library.bulk_edit(get_db(), _kind(kind), ids, set_, add, remove)}


@app.post("/api/{kind}/{rid}/rescan")
def rescan(kind: str, rid: int):
    db = get_db()
    if kind == "movies":
        scanner.rescan_movie(db, rid)
        return movie(rid)
    scanner.rescan_show(db, rid)
    return show(rid)


# ---------------------------------------------------------------- artwork chooser
@app.get("/api/{kind}/{rid}/artwork-options")
async def artwork_options(kind: str, rid: int, type: str, season: int | None = None):
    _kind(kind)
    row = _404(get_db().one(f"SELECT * FROM {kind} WHERE id=?", (rid,)))
    if not row.get("tmdb_id"):
        raise HTTPException(400, "還沒對到 TMDB，先刮削")
    tm = _tm()
    try:
        return {"options": await scrape.artwork_options(tm, kind, row, type, season)}
    finally:
        await tm.close()


@app.post("/api/{kind}/{rid}/artwork")
async def set_artwork(kind: str, rid: int, type: str = Body(..., embed=True), src: str = Body(..., embed=True),
                      season: int | None = Body(None, embed=True)):
    """Save one chosen image (from the chooser, or any image URL the user pasted)."""
    _kind(kind)
    _404(get_db().one(f"SELECT id FROM {kind} WHERE id=?", (rid,)))
    if not (src.startswith("/") or src.startswith("http")):
        raise HTTPException(400, "請給圖片網址")
    tm = _tm()
    try:
        path = await scrape.set_artwork(get_db(), tm, kind, rid, type, src, season)
    except Exception as e:  # noqa: BLE001 - bad URL / not an image
        raise HTTPException(400, f"下載失敗：{e}")
    finally:
        await tm.close()
    return {"path": path, "item": movie(rid) if kind == "movies" else show(rid)}


@app.post("/api/{kind}/download-missing-art")
async def download_missing_art(kind: str, ids: list[int] = Body(..., embed=True)):
    """TMM 「下載缺少的圖片」: only artwork types that don't exist yet are fetched (overwrite off, fields off)."""
    _kind(kind)
    s = config.get()
    opts = {"fields": [], "episode_fields": [], "overwrite": False,
            "art": s["movie_art"] if kind == "movies" else s["show_art"]}
    db = get_db()
    ids = [i for i in ids if (db.one(f"SELECT tmdb_id FROM {kind} WHERE id=?", (i,)) or {}).get("tmdb_id")]
    if not ids:
        raise HTTPException(400, "所選項目都還沒對到 TMDB")
    k = "movie" if kind == "movies" else "tv"

    async def run(task):
        if kind == "shows":  # artwork only: skip every episode
            task.total = len(ids)
            tm = _tm(True)
            try:
                for i, sid in enumerate(ids):
                    sh = db.one("SELECT * FROM shows WHERE id=?", (sid,))
                    try:
                        await _show_art_only(db, tm, sh, opts)
                    except (TmdbError, OSError) as e:
                        task.errors.append(f"{sh.get('title')}: {e}")
                    task.done = i + 1
            finally:
                await tm.close()
            return {"shows": len(ids)}
        return await scrape.batch(db, k, ids, task, opts, by_id=True)
    return manager.start(f"下載缺少的圖片 ({len(ids)})", f"art-{k}", run).as_dict()


async def _show_art_only(db, tm, sh, opts):
    d = await tm.tv(sh["tmdb_id"], fallback=None)
    s = config.get()
    fan = await scrape.fanart_tv("tv", {"tvdb_id": d.get("external_ids", {}).get("tvdb_id")})
    srcs = {k: v for k, v in scrape.art_sources(d, fan, s.get("art_language") or s["language"],
                                                bool(s.get("fanart_without_text", True))).items() if k in opts["art"]}
    show_dir = Path(sh["dir"])
    await asyncio.gather(*(scrape.save_art(tm, v, scrape.show_art_base(show_dir, k), False) for k, v in srcs.items()),
                         return_exceptions=True)
    if "season_poster" in opts["art"]:
        sns = {e["season"] for e in db.query("SELECT DISTINCT season FROM episodes WHERE show_id=?", (sh["id"],))}
        for sn in sorted(x for x in sns if x >= 0):
            data = await tm.season(sh["tmdb_id"], sn)
            await scrape.save_art(tm, data.get("poster_path"), scrape.season_art_base(show_dir, sn, "season_poster"), False)
    scanner.rescan_show(db, sh["id"])


# ---------------------------------------------------------------- rename
def _rename_targets(kind: str, ids: list[int]) -> list[tuple[dict, list[dict]]]:
    db = get_db()
    out = []
    for rid in ids:
        row = db.one(f"SELECT * FROM {kind} WHERE id=?", (rid,))
        if row:
            eps = db.query("SELECT * FROM episodes WHERE show_id=? ORDER BY season, episode", (rid,)) \
                if kind == "shows" else []
            out.append((row, eps))
    return out


def _preview(kind: str, row: dict, eps: list[dict]) -> dict:
    return renamer.preview_movie(row) if kind == "movies" else renamer.preview_show(row, eps)


@app.post("/api/{kind}/rename-preview")
def rename_preview_batch(kind: str, ids: list[int] = Body(..., embed=True)):
    """TMM 「改名預覽」 for many items at once, incl. targets that collide between items."""
    _kind(kind)
    items, seen, dup = [], {}, set()
    for row, eps in _rename_targets(kind, ids):
        p = _preview(kind, row, eps)
        targets = [b for _, b in p["ops"]] + ([p["dir_op"][1]] if p.get("dir_op") else [])
        for t in targets:
            k = os.path.normcase(t)
            if k in seen and seen[k] != row["id"]:
                dup.add(row["id"])
                dup.add(seen[k])
            seen[k] = row["id"]
        items.append({"id": row["id"], "title": row.get("title") or row.get("parsed_title"), "ops": p["ops"],
                      "dir_op": p.get("dir_op"), "error": p.get("error") or ""})
    for it in items:
        if it["id"] in dup and not it["error"]:
            it["error"] = "和另一個項目改名後的名稱重複"
    return {"items": items}


@app.post("/api/{kind}/rename-apply")
def rename_apply_batch(kind: str, ids: list[int] = Body(..., embed=True)):
    _kind(kind)
    db = get_db()
    log: list = []
    done, errors = 0, []
    for row, eps in _rename_targets(kind, ids):
        try:
            r = renamer.apply_movie(db, row, log) if kind == "movies" else renamer.apply_show(db, row, eps, log)
            if r.get("error"):
                errors.append(f"{row.get('title')}: {r['error']}")
            elif r.get("ops") or r.get("dir_op"):
                done += 1
        except OSError as e:
            errors.append(f"{row.get('title')}: {e}")
    renamer.save_history(log)
    return {"renamed": done, "errors": errors}


@app.get("/api/rename/history")
def rename_history():
    h = renamer.load_history()
    return {"available": bool(h), "time": (h or {}).get("time"),
            "count": sum(len(e["ops"]) for e in (h or {}).get("entries", []))}


@app.post("/api/rename/undo")
def rename_undo():
    r = renamer.undo(get_db())
    if r.get("error"):
        raise HTTPException(400, r["error"])
    return r


# single-item endpoints kept for the detail dialog
@app.get("/api/{kind}/{rid}/rename")
def rename_preview(kind: str, rid: int):
    _kind(kind)
    (row, eps), = _rename_targets(kind, [rid]) or [(None, None)]
    _404(row)
    return _preview(kind, row, eps)


@app.post("/api/{kind}/{rid}/rename")
def rename_apply(kind: str, rid: int):
    r = rename_apply_batch(kind, [rid])
    if r["errors"]:
        raise HTTPException(409, r["errors"][0])
    return {"ok": True}


# ---------------------------------------------------------------- images
def _allowed(p: Path) -> bool:
    rp = os.path.realpath(p)
    for root in config.allowed_roots():
        rr = os.path.realpath(root)
        if rp == rr or rp.startswith(rr.rstrip(os.sep) + os.sep):
            return True
    return False


GRID_W = 300  # poster thumbnail width used by every library view (pre-generated by the warm task)


def _thumb(p: Path, w: int) -> Path:
    """Cached JPEG thumbnail of p (key = path + mtime + size + width); created on demand."""
    st = p.stat()
    key = hashlib.sha1(f"{p}|{st.st_mtime_ns}|{st.st_size}|{w}".encode()).hexdigest()
    out = THUMBS / key[:2] / f"{key}.jpg"
    if not out.exists():
        from PIL import Image
        out.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(p) as im:
            im.draft("RGB", (w, w * 3))  # JPEG: decode at reduced scale -> several times faster on big posters
            if im.mode in ("RGBA", "LA", "P"):  # logos / clearart: keep them readable on a dark background
                im = im.convert("RGBA")
                bg = Image.new("RGBA", im.size, (40, 44, 52, 255))
                bg.alpha_composite(im)
                im = bg
            im = im.convert("RGB")
            im.thumbnail((w, w * 3))
            tmp = out.with_name(out.name + f".{os.getpid()}.tmp")
            im.save(tmp, "JPEG", quality=82, optimize=True)
            os.replace(tmp, out)
    return out


@app.get("/api/image")
def image(path: str = Query(...), w: int = 0, v: str = ""):
    p = Path(path)
    if not _allowed(p) or not p.is_file():
        raise HTTPException(404)
    # with a version in the URL the bytes never change for that URL -> let the browser keep it for a year
    cache = "public, max-age=31536000, immutable" if v else "public, max-age=86400"
    if not w:
        return FileResponse(p, headers={"Cache-Control": cache})
    try:
        out = _thumb(p, min(max(w, 64), 1280))
    except OSError:
        raise HTTPException(404)
    return FileResponse(out, headers={"Cache-Control": cache})


def _warm_thumbs(task) -> dict:
    db = get_db()
    paths = [r["poster"] for t in ("movies", "shows") for r in db.query(f"SELECT poster FROM {t} WHERE poster IS NOT NULL")]
    task.total = len(paths)
    made = failed = 0
    for i, p in enumerate(paths):
        if task.cancelled:
            break
        try:
            pp = Path(p)
            st = pp.stat()
            key = hashlib.sha1(f"{pp}|{st.st_mtime_ns}|{st.st_size}|{GRID_W}".encode()).hexdigest()
            if not (THUMBS / key[:2] / f"{key}.jpg").exists():
                _thumb(pp, GRID_W)
                made += 1
                task.message = pp.parent.name
        except Exception:  # noqa: BLE001 - a broken image must not stop the warm-up
            failed += 1
        task.done = i + 1
    return {"created": made, "failed": failed, "total": len(paths)}


def start_thumb_warm() -> None:
    if not manager.running("thumbs"):
        manager.start("產生海報縮圖", "thumbs", lambda t: asyncio.to_thread(_warm_thumbs, t))


@app.on_event("startup")
async def _startup():
    start_thumb_warm()


@app.get("/api/health")
def health():
    return {"ok": True, "version": upd.get_local_version()}


@app.get("/api/version")
def api_version():
    return {"version": upd.get_local_version()}


@app.get("/api/check-update")
def api_check_update(force: bool = False):
    return upd.check_for_update(force=force)


@app.post("/api/apply-update")
def api_apply_update(tag: str = Body("", embed=True)):
    return upd.apply_update(tag or None)


@app.post("/api/restart")
def api_restart():
    r = upd.restart_server()
    return JSONResponse(r, status_code=200 if r.get("ok") else 500)


@app.middleware("http")
async def _no_cache_static(request, call_next):
    """Static JS/CSS must never be heuristically cached (deploys must show
    immediately; browsers happily reuse a stale app.js otherwise)."""
    resp = await call_next(request)
    if request.url.path.startswith("/static/") or request.url.path == "/":
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
    return resp


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
