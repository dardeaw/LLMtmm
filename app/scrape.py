"""Scrape movies / tv shows from TMDB, write NFO + artwork next to the media (TMM naming).

TMM behaviour carried over:
- scrape options per run: language, metadata fields, artwork types, "do not overwrite existing data"
  (fields not selected / not overwritten keep the value already in the NFO)
- all artwork types (poster, fanart, banner, clearart, clearlogo, discart, keyart, landscape, characterart,
  season poster/fanart/banner/landscape) with artwork language + "prefer fanart without text"
- fanart.tv for the types TMDB doesn't have (needs a personal key in the settings)
- automatic match refuses ties (two best results with the same score), like TMM
- episode matching: manual assignment > episode order (aired / absolute / TMDB group) > title fallback;
  multi-episode files get one NFO block per episode; the full TMDB episode list is stored for "missing episodes"
- locked items are never scraped
"""
from __future__ import annotations

import datetime as _dt

import asyncio
import os
import re
import time
from pathlib import Path

import httpx

from . import certs, config, detect, nfo, scanner
from .db import DB
from .tasks import Task
from .tmdb import IMG, Tmdb, TmdbError, norm, score

# ---------------------------------------------------------------- field / artwork catalogue (labels for the UI)
FIELD_LABELS = {
    "title": "標題", "original_title": "原文標題", "tagline": "標語", "plot": "劇情簡介", "year": "年份／上映日",
    "rating": "評分", "runtime": "片長", "certification": "分級", "genres": "類型", "countries": "國家",
    "studios": "製作公司／電視台", "tags": "標籤（關鍵字）", "collection": "電影集", "trailer": "預告片",
    "actors": "演員", "crew": "導演／編劇", "status": "播出狀態", "season_names": "季名稱",
    "season_overview": "季簡介", "aired": "播出日", "thumb": "單集縮圖",
}
ART_LABELS = {
    "poster": "海報", "fanart": "背景圖", "banner": "橫幅", "clearart": "透明圖", "clearlogo": "透明標誌",
    "discart": "光碟圖", "keyart": "主視覺(無字海報)", "landscape": "風景圖", "characterart": "角色圖",
    "season_poster": "季海報", "season_fanart": "季背景圖", "season_banner": "季橫幅", "season_landscape": "季風景圖",
}
MOVIE_FIELDS = ["title", "original_title", "tagline", "plot", "year", "rating", "runtime", "certification", "genres",
                "countries", "studios", "tags", "collection", "trailer", "actors", "crew"]
SHOW_FIELDS = ["title", "original_title", "tagline", "plot", "year", "rating", "certification", "genres",
               "countries", "studios", "tags", "trailer", "status", "season_names", "season_overview", "actors", "crew"]
EPISODE_FIELDS = ["title", "plot", "aired", "rating", "runtime", "actors", "crew", "thumb"]
MOVIE_ART = ["poster", "fanart", "banner", "clearart", "clearlogo", "discart", "keyart", "landscape"]
SHOW_ART = MOVIE_ART + ["characterart", "season_poster", "season_fanart", "season_banner", "season_landscape"]
# field -> keys in the NFO dict (nfo.read / nfo.write_*)
FIELD_KEYS = {"title": ["title"], "original_title": ["original_title"], "tagline": ["tagline"],
              "plot": ["plot", "outline"], "year": ["year", "premiered"], "rating": ["rating", "votes"],
              "runtime": ["runtime"], "certification": ["mpaa"], "genres": ["genres"], "countries": ["countries"],
              "studios": ["studios"], "tags": ["tags"], "collection": ["collection", "collection_id"],
              "trailer": ["trailer"], "actors": ["actors"], "crew": ["directors", "writers"], "status": ["status"]}


def options(kind: str, given: dict | None = None) -> dict:
    """Scrape options of one run: settings defaults overridden by what the scrape dialog sent."""
    s = config.get()
    g = given or {}
    pre = "movie" if kind == "movie" else "show"
    return {"language": g.get("language") or s["language"],
            "fields": set(g.get("fields") if g.get("fields") is not None else s[f"{pre}_fields"]),
            "art": set(g.get("art") if g.get("art") is not None else s[f"{pre}_art"]),
            "episode_fields": set(g.get("episode_fields") if g.get("episode_fields") is not None
                                  else s["episode_fields"]),
            "overwrite": bool(g.get("overwrite", True))}


def _merge(meta: dict, old: dict | None, fields: set[str], overwrite: bool) -> dict:
    """Fields not selected keep the existing NFO value; with overwrite off, existing non-empty values win."""
    old = dict(old or {})
    old.setdefault("status", old.get("aired_status"))
    for f, keys in FIELD_KEYS.items():
        if f not in fields:
            for k in keys:
                meta[k] = old.get(k)
        elif not overwrite:
            for k in keys:
                if old.get(k) not in (None, "", [], 0):
                    meta[k] = old[k]
    return meta


# ---------------------------------------------------------------- search text
def default_search_title(row: dict, kind: str) -> str:
    """Search text = the parsed name (movies: from the file name), the same for new and re-scrapes.
    The current title (from an old scrape / NFO) is deliberately NOT used."""
    if (row.get("parsed_title") or "").strip():
        return row["parsed_title"].strip()
    s = config.get()
    if kind == "movie":
        return detect.apply_bad_words(Path(row["path"]).stem, s["bad_words"]).strip()
    return detect.apply_bad_words(Path(row["dir"]).name, s["bad_words"]).strip()


def explain_search_title(row: dict, kind: str, episode_files: list[str] | None = None) -> list[str]:
    """Plain-language trace of where the default search text comes from (shown in the search dialog)."""
    q = default_search_title(row, kind)
    bw = config.get()["bad_words"]
    if kind == "tv":
        _t, _y, sample = detect.show_name_from_files(episode_files or [], bw)
        if sample:
            pre = detect.episode_prefix(sample)
            steps: list[str] = []
            detect.parse_movie_name(pre, bw, is_file=False, steps=steps)
            return ([f"來源：單集檔名「{sample}」（取集數標記 S01E02／第3集 前面的部分，多數集數相同的那個）",
                     f"集數標記前面是「{pre}」"] + steps +
                    [f"結果：搜尋「{q}」" + (f"，首播年份 {row.get('parsed_year')}" if row.get("parsed_year") else "，不限年份")])
        src_label, src = "劇集資料夾名稱（單集檔名裡沒有劇名，例如 01.mkv，只好用資料夾）", Path(row["dir"]).name
        is_file = False
    elif row.get("disc"):
        src_label, src = "光碟資料夾名稱（BDMV/VIDEO_TS 沒有單一檔名）", Path(row["dir"]).name
        is_file = False
    else:
        src_label, src = "檔名", Path(row["path"]).name
        is_file = True
    steps: list[str] = []
    detect.parse_movie_name(src, bw, is_file=is_file, steps=steps)
    lines = [f"來源：{src_label}「{src}」"] + steps
    if not steps:
        lines.append("沒有需要去掉的字，原樣拿去搜尋")
    lines.append(f"結果：搜尋「{q}」" + (f"，年份 {row.get('parsed_year')}" if row.get("parsed_year") else "，不限年份"))
    lines.append("也可以直接輸入 TMDB / IMDb 編號或網址：tmdb:603、tt0133093、tvdb:81189、https://www.themoviedb.org/movie/603")
    return lines


# ---------------------------------------------------------------- artwork
def _lang2(lang: str | None) -> str | None:
    return (lang or "").split("-")[0].lower() or None


def pick_image(items: list[dict], lang: str | None, no_text: bool = False) -> dict | None:
    """TMM-style choice: preferred language > English > no text (or no-text first for fanart) > anything;
    then highest vote, then biggest."""
    if not items:
        return None
    pref = [None, _lang2(lang), "en"] if no_text else [_lang2(lang), "en", None]

    def rank(i):
        lg = i.get("iso_639_1")
        r = pref.index(lg) if lg in pref else len(pref)
        return (r, -(i.get("vote_average") or 0), -(i.get("width") or 0))
    return sorted(items, key=rank)[0]


async def fanart_tv(kind: str, ids: dict) -> dict:
    """fanart.tv artwork {type: [ {url, lang, likes, season} ]} (movies by tmdb id, tv by tvdb id)."""
    key = config.get().get("fanart_key")
    if not key:
        return {}
    if kind == "movie":
        url = f"https://webservice.fanart.tv/v3/movies/{ids.get('tmdb_id')}"
        mp = {"moviebanner": "banner", "hdmovieclearart": "clearart", "movieart": "clearart",
              "hdmovielogo": "clearlogo", "movielogo": "clearlogo", "moviedisc": "discart",
              "moviethumb": "landscape", "movieposter": "poster", "moviebackground": "fanart"}
    else:
        if not ids.get("tvdb_id"):
            return {}
        url = f"https://webservice.fanart.tv/v3/tv/{ids['tvdb_id']}"
        mp = {"tvbanner": "banner", "hdclearart": "clearart", "clearart": "clearart", "hdtvlogo": "clearlogo",
              "clearlogo": "clearlogo", "characterart": "characterart", "tvthumb": "landscape", "tvposter": "poster",
              "showbackground": "fanart", "seasonposter": "season_poster", "seasonbanner": "season_banner",
              "seasonthumb": "season_landscape"}
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(url, params={"api_key": key})
            if r.status_code != 200:
                return {}
            data = r.json()
    except (httpx.HTTPError, ValueError):
        return {}
    out: dict[str, list] = {}
    for src, typ in mp.items():
        for it in data.get(src) or []:
            out.setdefault(typ, []).append({"url": it.get("url"), "lang": it.get("lang") if it.get("lang") != "00" else None,
                                            "likes": int(it.get("likes") or 0), "season": it.get("season"),
                                            "source": "fanart.tv"})
    for v in out.values():
        v.sort(key=lambda x: -x["likes"])
    return out


def _fan_pick(lst: list[dict], lang: str | None, season: int | None = None) -> str | None:
    if season is not None:
        lst = [x for x in lst if str(x.get("season")) in (str(season), "all")]
    if not lst:
        return None
    l2 = _lang2(lang)
    for want in (l2, "en", None):
        for x in lst:
            if x["lang"] == want:
                return x["url"]
    return lst[0]["url"]


async def _download(tm: Tmdb, src: str) -> bytes:
    if src.startswith("http"):
        async with tm.sem:
            r = await tm.img.get(src)
        r.raise_for_status()
        return r.content
    return await tm.download(src, config.get()["image_size"])


async def save_art(tm: Tmdb, src: str | None, base: Path, overwrite: bool = True) -> str | None:
    """Download a TMDB path ('/abc.jpg') or URL to '<base><ext>' (keeps the real extension, e.g. logos are .png);
    other-extension copies of the same artwork are removed so a type never exists twice."""
    if not src:
        return None
    ext = os.path.splitext(src.split("?")[0])[1].lower() or ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    dest = base.with_name(base.name + ext)
    others = [base.with_name(base.name + e) for e in scanner.IMG_EXT if e != ext]
    if not overwrite and (dest.exists() or any(o.exists() for o in others)):
        return str(dest) if dest.exists() else next(str(o) for o in others if o.exists())
    data = await _download(tm, src)
    tmp = dest.with_name(dest.name + ".part")
    await asyncio.to_thread(tmp.write_bytes, data)
    await asyncio.to_thread(os.replace, tmp, dest)
    for o in others:
        if o.exists():
            try:
                o.unlink()
            except OSError:
                pass
    return str(dest)


async def _save_image(tm: Tmdb, tmdb_path: str | None, dest: Path, overwrite: bool = True) -> str | None:
    """Old helper (fixed file name incl. extension) — kept for the special / season poster code paths."""
    if not tmdb_path:
        return None
    if dest.exists() and not overwrite:
        return str(dest)
    data = await _download(tm, tmdb_path)
    tmp = dest.with_name(dest.name + ".part")
    await asyncio.to_thread(tmp.write_bytes, data)
    await asyncio.to_thread(os.replace, tmp, dest)
    return str(dest)


def art_sources(d: dict, fan: dict, art_lang: str | None, no_text: bool) -> dict[str, str]:
    """Best source per artwork type from a TMDB detail response (append images) + fanart.tv."""
    im = d.get("images") or {}
    out: dict[str, str] = {}
    p = pick_image(im.get("posters") or [], art_lang)
    out["poster"] = (p or {}).get("file_path") or d.get("poster_path")
    f = pick_image(im.get("backdrops") or [], art_lang, no_text=no_text)
    out["fanart"] = (f or {}).get("file_path") or d.get("backdrop_path")
    land = pick_image([b for b in im.get("backdrops") or [] if b.get("iso_639_1")], art_lang)
    out["landscape"] = (land or {}).get("file_path") or d.get("backdrop_path")
    lg = pick_image(im.get("logos") or [], art_lang)
    if lg:
        out["clearlogo"] = lg["file_path"]
    key = pick_image([x for x in im.get("posters") or [] if not x.get("iso_639_1")], None)
    if key:
        out["keyart"] = key["file_path"]
    for typ in ("banner", "clearart", "discart", "characterart", "clearlogo", "landscape"):
        u = _fan_pick(fan.get(typ) or [], art_lang)
        if u and (typ not in out or typ in ("banner", "clearart", "discart", "characterart")):
            out[typ] = u
    return {k: v for k, v in out.items() if v}


def _url(src: str | None) -> str | None:
    if not src:
        return None
    return src if src.startswith("http") else IMG + "original" + src


# ---------------------------------------------------------------- shared metadata
def _people(credits: dict) -> dict:
    crew = credits.get("crew", [])
    return {
        "actors": [{"name": a.get("name"), "role": a.get("character"), "tmdb_id": a.get("id"),
                    "thumb": IMG + "h632" + a["profile_path"] if a.get("profile_path") else None}
                   for a in credits.get("cast", [])],
        "directors": list(dict.fromkeys(c["name"] for c in crew if c.get("job") == "Director")),
        "writers": list(dict.fromkeys(c["name"] for c in crew if c.get("department") == "Writing")),
    }


def _trailer(d: dict) -> str | None:
    vids = [v for v in (d.get("videos") or {}).get("results", []) if v.get("site") == "YouTube"]
    vids.sort(key=lambda v: (v.get("type") != "Trailer", not v.get("official"), -(v.get("size") or 0)))
    return f"plugin://plugin.video.youtube/play/?video_id={vids[0]['key']}" if vids else None


_GENRES: dict[tuple[str, str], dict[int, str]] = {}


# TMDB has no zh-TW genre translations and answers with simplified Chinese
GENRE_TW = {"动作": "動作", "冒险": "冒險", "动画": "動畫", "喜剧": "喜劇", "纪录": "紀錄", "剧情": "劇情", "历史": "歷史",
            "音乐": "音樂", "悬疑": "懸疑", "爱情": "愛情", "电视电影": "電視電影", "惊悚": "驚悚", "战争": "戰爭",
            "动作冒险": "動作冒險", "儿童": "兒童", "新闻": "新聞", "肥皂剧": "肥皂劇", "脱口秀": "脫口秀",
            "战争与政治": "戰爭與政治", "Sci-Fi & Fantasy": "科幻奇幻", "Action & Adventure": "動作冒險",
            "War & Politics": "戰爭與政治", "Kids": "兒童", "News": "新聞", "Reality": "真人秀", "Soap": "肥皂劇",
            "Talk": "脫口秀"}


def _tw(names: list[str], lang: str) -> list[str]:
    return [GENRE_TW.get(n, n) for n in names] if lang in ("zh-TW", "zh-HK") else names


async def _genres(tm: Tmdb, kind: str, d: dict, lang: str) -> list[str]:
    """Genre names, in the NFO language when one is set (TMM nfoLanguage)."""
    gl = config.get().get("genre_language") or ""
    names = [g["name"] for g in d.get("genres", [])]
    if not gl or gl == lang:
        return _tw(names, lang)
    key = (kind, gl)
    if key not in _GENRES:
        try:
            r = await tm.get(f"/genre/{kind}/list", language=gl)
            _GENRES[key] = {g["id"]: g["name"] for g in r.get("genres", [])}
        except TmdbError:
            return names
    return _tw([_GENRES[key].get(g["id"], g["name"]) for g in d.get("genres", [])], gl)


def _cert(d: dict, country: str, kind: str) -> str:
    """Certification of `country` written in the configured TMM style (LARGE: US:PG-13 / US:Rated PG-13)."""
    raw = ""
    if kind == "movie":
        for rd in d.get("release_dates", {}).get("results", []):
            if rd.get("iso_3166_1") == country:
                raw = next((x["certification"] for x in rd.get("release_dates", []) if x.get("certification")), "")
    else:
        raw = next((c["rating"] for c in d.get("content_ratings", {}).get("results", [])
                    if c.get("iso_3166_1") == country), "")
    return certs.format_cert(country, raw, config.get().get("certification_style", "LARGE"))


def _read_old(path: Path | None) -> dict | None:
    return nfo.read(path) if path and path.is_file() else None


async def _pick(tm: Tmdb, kind: str, row: dict, language: str | None = None) -> tuple[int | None, str]:
    """Automatic match: always a fresh search with the same rule for new items and re-scrapes
    (no shortcut through an old tmdb/imdb id; reusing the id is the explicit 「用目前 ID 重刮」 action).
    Like TMM, a tie between the two best results is never decided automatically."""
    q = default_search_title(row, kind)
    year = row.get("parsed_year")
    cands = await tm.search(kind, q, year, language)
    if not cands:
        return None, f"TMDB 搜尋「{q}」沒有結果"
    top = cands[0]
    thr = float(config.get()["scraper_threshold"])
    if top["score"] < thr:
        return None, f"最佳候選「{top['title']} ({top['year']})」分數 {top['score']} < {thr}，需人工確認"
    if len(cands) > 1 and cands[1]["score"] == top["score"] and cands[1]["tmdb_id"] != top["tmdb_id"]:
        return None, (f"「{top['title']} ({top['year']})」和「{cands[1]['title']} ({cands[1]['year']})」"
                      f"分數相同 ({top['score']})，需人工確認")
    return top["tmdb_id"], ""


# ---------------------------------------------------------------- movies
def movie_art_base(m: dict, typ: str) -> Path:
    """'<stem>-poster' (FILENAME_POSTER); disc folders use plain 'poster' like TMM."""
    b = scanner.movie_base(m)
    if m.get("disc"):
        return Path(m["dir"]) / typ
    return b.with_name(f"{b.name}-{typ}")


async def scrape_movie(db: DB, tm: Tmdb, movie_id: int, tmdb_id: int | None = None, opts: dict | None = None) -> str:
    m = db.one("SELECT * FROM movies WHERE id=?", (movie_id,))
    if not m:
        return "missing"
    if m.get("locked"):
        db.update("movies", movie_id, {"message": "已鎖定，不會刮削（先解除鎖定）"})
        return "locked"
    o = options("movie", opts)
    lang = o["language"]
    try:
        if tmdb_id is None:
            tmdb_id, msg = await _pick(tm, "movie", m, lang)
            if tmdb_id is None:
                db.update("movies", movie_id, {"status": "review", "message": msg})
                return "review"
        s = config.get()
        d = await tm.movie(tmdb_id, lang, s.get("fallback_language") or None)
        date = d.get("release_date") or ""
        col = d.get("belongs_to_collection") or {}
        files = scanner.movie_files(m)
        old = _read_old(files["nfo"])
        meta = {
            "title": d.get("title"), "original_title": d.get("original_title"),
            "year": int(date[:4]) if date[:4].isdigit() else None, "premiered": date,
            "plot": d.get("overview"), "tagline": d.get("tagline"), "runtime": d.get("runtime"),
            "rating": d.get("vote_average"), "votes": d.get("vote_count"),
            "mpaa": _cert(d, s["certification_country"], "movie"),
            "tmdb_id": d["id"], "imdb_id": d.get("imdb_id") or d.get("external_ids", {}).get("imdb_id"),
            "genres": await _genres(tm, "movie", d, lang),
            "countries": [c["name"] for c in d.get("production_countries", [])],
            "studios": [c["name"] for c in d.get("production_companies", [])],
            "tags": [k["name"] for k in (d.get("keywords") or {}).get("keywords", [])],
            "collection": col.get("name"), "collection_id": col.get("id"),
            "trailer": _trailer(d),
            "edition": m.get("edition") or "",
            **_people(d.get("credits", {})),
        }
        if col.get("id") and "collection" in o["fields"]:
            # TMM getMovieSet: a set already in the library (found by TMDB id, then name) keeps its own name / plot,
            # so renaming a set sticks across re-scrapes and Emby's collection name does not flip back
            local = (db.one("SELECT * FROM moviesets WHERE tmdb_id=?", (col["id"],))
                     or db.one("SELECT * FROM moviesets WHERE title=?", (col.get("name"),)))
            if local:
                meta["collection"] = local["title"]
                meta["collection_overview"] = local.get("plot") or \
                    (await tm.collection(col["id"], lang)).get("overview")
            else:
                meta["collection_overview"] = (await tm.collection(col["id"], lang)).get("overview")
        _merge(meta, old, o["fields"], o["overwrite"])
        if s.get("create_outline") and meta.get("plot"):
            meta["outline"] = meta["plot"]
        # artwork
        fan = await fanart_tv("movie", meta) if o["art"] & {"banner", "clearart", "discart"} else {}
        srcs = art_sources(d, fan, s.get("art_language") or lang, bool(s.get("fanart_without_text", True)))
        srcs = {k: v for k, v in srcs.items() if k in o["art"]}
        meta["art_urls"] = {k: _url(v) for k, v in srcs.items()}
        meta["poster_url"], meta["fanart_url"] = _url(srcs.get("poster")), _url(srcs.get("fanart"))
        await asyncio.to_thread(nfo.write_movie, files["nfo"], meta)
        saved = await asyncio.gather(*(save_art(tm, v, movie_art_base(m, k), o["overwrite"]) for k, v in srcs.items()),
                                     return_exceptions=True)
        db.update("movies", movie_id, {"nfo": str(files["nfo"]), "status": "scraped", "message": "", "special": None,
                                       "art_v": int(time.time()) if srcs.get("poster") else m.get("art_v")})
        scanner.rescan_movie(db, movie_id)  # NFO + artwork on disk are the truth -> library row follows them
        bad = [str(x) for x in saved if isinstance(x, Exception)]
        if bad:
            db.update("movies", movie_id, {"message": "部分圖片下載失敗：" + bad[0][:120]})
        return "scraped"
    except (TmdbError, OSError) as e:
        db.update("movies", movie_id, {"status": "error", "message": str(e)})
        return "error"


# ---------------------------------------------------------------- tv specials kept in the movie library
async def tv_specials(tm: Tmdb, tv_id: int, query: str = "") -> dict:
    """Season 0 of a TMDB show, each episode scored against `query` (the item's search text)."""
    show = await tm.get(f"/tv/{tv_id}")
    s0 = await tm.season(tv_id, 0)
    eps = []
    for e in s0.get("episodes", []):
        name = e.get("name") or ""
        eps.append({"episode": e["episode_number"], "name": name, "air_date": e.get("air_date") or "",
                    "overview": e.get("overview") or "",
                    "still": IMG + "w300" + e["still_path"] if e.get("still_path") else None,
                    "score": round(score(query, None, name, f"{show.get('name', '')} {name}", None), 3)
                    if query else None})
    return {"tv_id": tv_id, "name": show.get("name"), "original_name": show.get("original_name"),
            "poster": IMG + "w185" + show["poster_path"] if show.get("poster_path") else None,
            "season0_poster": IMG + "w185" + s0["poster_path"] if s0.get("poster_path") else None,
            "episodes": eps}


async def scrape_special(db: DB, tm: Tmdb, movie_id: int, tv_id: int, episode: int) -> str:
    """Scrape a movie-library file as special S00E<episode> of TMDB show <tv_id>.
    The file stays where it is; a <movie> NFO is written (so Kodi/TMM movie libraries still show it) that also
    records the show id, season 0 and the episode number. Poster = special-season / show poster,
    fanart = the episode still (or show backdrop)."""
    m = db.one("SELECT * FROM movies WHERE id=?", (movie_id,))
    if not m:
        return "missing"
    try:
        show = await tm.tv(tv_id)
        s0 = await tm.season(tv_id, 0)
        ep = next((e for e in s0.get("episodes", []) if e["episode_number"] == episode), None)
        if not ep:
            raise TmdbError(f"《{show.get('name')}》特別篇沒有第 {episode} 集")
        aired = ep.get("air_date") or ""
        title = f"{show.get('name')}：{ep.get('name')}" if ep.get("name") else f"{show.get('name')} 特別篇 {episode}"
        poster_path = s0.get("poster_path") or show.get("poster_path")
        fanart_path = ep.get("still_path") or show.get("backdrop_path")
        meta = {
            "title": title, "original_title": f"{show.get('original_name')} SP{episode}",
            "year": int(aired[:4]) if aired[:4].isdigit() else None, "premiered": aired,
            "plot": ep.get("overview") or show.get("overview"), "runtime": ep.get("runtime"),
            "rating": ep.get("vote_average") or None, "votes": ep.get("vote_count"),
            "genres": [g["name"] for g in show.get("genres", [])],
            "studios": [n["name"] for n in show.get("networks", [])],
            "poster_url": IMG + "original" + poster_path if poster_path else None,
            "fanart_url": IMG + "original" + fanart_path if fanart_path else None,
            "special_tv_id": tv_id, "showtitle": show.get("name"), "season": 0, "episode": episode,
            "edition": m.get("edition") or "",
            **_people({"cast": ep.get("guest_stars", []), "crew": ep.get("crew", [])}),
        }
        files = scanner.movie_files(m)
        await asyncio.to_thread(nfo.write_movie, files["nfo"], meta)
        poster, fanart = await asyncio.gather(_save_image(tm, poster_path, files["poster"]),
                                              _save_image(tm, fanart_path, files["fanart"]))
        db.update("movies", movie_id, {
            "title": title, "original_title": meta["original_title"], "year": meta["year"],
            "tmdb_id": None, "imdb_id": None, "plot": meta["plot"], "rating": meta["rating"],
            "runtime": meta["runtime"], "genres": meta["genres"],
            "poster": poster or m.get("poster"), "fanart": fanart or m.get("fanart"),
            "art_v": int(time.time()) if poster else m.get("art_v"),
            "nfo": str(files["nfo"]), "status": "scraped", "message": "",
            "special": f"{tv_id}/S00E{episode:02d}"})
        return "scraped"
    except (TmdbError, OSError) as e:
        db.update("movies", movie_id, {"status": "error", "message": str(e)})
        return "error"


# ---------------------------------------------------------------- episode matching (TMM-style episode orders)
EP_ORDERS = {"aired": "播出順序（預設，檔名的季/集 = TMDB 的季/集）",
             "absolute": "絕對集數（檔名集數 1…N 連續編號，不分季）",
             "title": "依集名比對（用檔名裡的集名找 TMDB 的集）"}
TITLE_MIN = 0.6  # similarity needed for a title match
GENERIC_EP = re.compile(r"(?i)^\s*(第\s*\d+\s*[集話话回]|episode\s*\d+|エピソード\s*\d+|ep\s*\d+|)\s*$")


def parse_se(se: str | None) -> tuple[int, int] | None:
    m = re.fullmatch(r"(?i)s(\d{1,4})e(\d{1,4})", (se or "").strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


class EpisodeMatcher:
    """Maps a file (season, episode, filename) to a TMDB episode.
    aired: season/episode as is · absolute: Nth episode over all regular seasons · group:<id>: a TMDB episode
    group (DVD / digital / story-arc order…) · title: episode-title similarity.
    A manual assignment (episode chooser) always wins. In every order, a file whose number finds nothing falls
    back to the title match (incl. specials, season 0)."""

    def __init__(self, tm: Tmdb, show: dict, order: str, language: str | None = None):
        self.tm, self.show, self.order, self.language = tm, show, order, language
        self.seasons: dict[int, dict] = {}
        self.group: dict[tuple[int, int], dict] = {}
        self.tail: tuple[int, int, dict] | None = None  # (season, episodes, last episode) of the last real group
        self.absolute: list[dict] = []

    async def _load(self, sns) -> None:
        sns = [sn for sn in sns if sn not in self.seasons and sn is not None and sn >= 0]
        for sn, data in zip(sns, await asyncio.gather(*(self.tm.season(self.show["id"], sn, self.language)
                                                         for sn in sns))):
            for ep in data.get("episodes", []):
                ep.setdefault("season_number", sn)
            self.seasons[sn] = data

    def _all_numbers(self) -> list[int]:
        return sorted(x["season_number"] for x in self.show.get("seasons", []))

    async def load_all(self) -> None:
        await self._load(self._all_numbers())

    async def prepare(self, file_seasons: set[int]) -> None:
        if self.order == "aired":
            await self._load(sorted(file_seasons))
        elif self.order in ("absolute", "title"):
            await self.load_all()
            self.absolute = [ep for sn in sorted(self.seasons) if sn > 0 for ep in self.seasons[sn].get("episodes", [])]
        elif self.order.startswith("group:"):
            g = await self.tm.get(f"/tv/episode_group/{self.order[6:]}")
            nth = 0  # season number = position among the NON-special groups (a leading "Specials" group must not shift it)
            for grp in sorted(g.get("groups", []), key=lambda x: x.get("order", 0)):
                if re.search(r"(?i)special|特別", grp.get("name", "")):
                    gs = 0
                else:
                    nth += 1
                    gs = nth
                eps_sorted = sorted(grp.get("episodes", []), key=lambda x: x.get("order", 0))
                for ei, ep in enumerate(eps_sorted):
                    self.group[(gs, ei + 1)] = ep
                if gs > 0 and eps_sorted and (self.tail is None or gs >= self.tail[0]):
                    self.tail = (gs, len(eps_sorted), eps_sorted[-1])

    async def by_number(self, sn: int, en: int) -> dict | None:
        """Aired S/E lookup (manual assignments)."""
        await self._load([sn])
        return next((x for x in self.seasons.get(sn, {}).get("episodes", []) if x["episode_number"] == en), None)

    async def match(self, season: int, episode: int, filename: str, manual: str | None = None,
                    title_fallback: bool = True) -> tuple[dict | None, str]:
        if manual and parse_se(manual):
            te = await self.by_number(*parse_se(manual))
            if te:
                return te, "手動"
        te = None
        if season >= 0 and episode >= 0:
            if self.order == "aired":
                te = next((x for x in self.seasons.get(season, {}).get("episodes", [])
                           if x["episode_number"] == episode), None)
            elif self.order == "absolute":
                te = self.absolute[episode - 1] if 0 < episode <= len(self.absolute) and season != 0 else None
                if season == 0:
                    te = await self.by_number(0, episode)
            elif self.order.startswith("group:"):
                te = self.group.get((season, episode))
                if te is None and self.tail and season == self.tail[0] and episode > self.tail[1]:
                    # community groups lag behind: files after the group's last episode continue in TMDB's own numbering
                    last = self.tail[2]
                    nxt = await self.by_number(last["season_number"], last["episode_number"] + (episode - self.tail[1]))
                    if nxt and (nxt.get("air_date") or "9999") <= (_dt.date.today() + _dt.timedelta(days=7)).isoformat():
                        return nxt, "接續"
        if te:
            # group entries don't carry the full episode -> fetch it from its aired season
            if self.order.startswith("group:") and "overview" not in te:
                te = await self.by_number(te["season_number"], te["episode_number"]) or te
            return te, "集數"
        if not title_fallback:
            return None, "找不到"
        hit = await self._by_title(filename)
        return (hit, "集名") if hit else (None, "找不到")

    async def _by_title(self, filename: str) -> dict | None:
        q = detect.episode_title_part(filename)
        if len(norm(q)) < 2:
            return None
        await self.load_all()  # every season incl. specials
        best, best_s = None, 0.0
        for data in self.seasons.values():
            for ep in data.get("episodes", []):
                s_ = score(q, None, ep.get("name") or "", "", None)
                if s_ > best_s:
                    best, best_s = ep, s_
        return best if best_s >= TITLE_MIN else None

    def episode_list(self) -> list[list]:
        """[[season, episode, title, aired], …] of every loaded season (for missing episodes)."""
        return [[sn, ep["episode_number"], ep.get("name") or "", ep.get("air_date") or ""]
                for sn in sorted(self.seasons) for ep in self.seasons[sn].get("episodes", [])]


async def preview_matches(tm: Tmdb, show_tmdb: dict, eps: list[dict], order: str,
                          language: str | None = None) -> list[dict]:
    """Dry run of the episode matching (TMM 「比較本機檔案與集數清單」): file -> TMDB episode, nothing written."""
    m = EpisodeMatcher(tm, show_tmdb, order, language)
    await m.prepare({e["season"] for e in eps})
    out = []
    for e in sorted(eps, key=lambda x: (x["season"], x["episode"])):
        name = Path(e["path"]).name
        te, how = await m.match(e["season"], e["episode"], name, e.get("manual_se"))
        local = detect.episode_title_part(name)
        out.append({"id": e["id"], "file": name, "season": e["season"], "episode": e["episode"],
                    "tmdb_se": f"S{te['season_number']:02d}E{te['episode_number']:02d}" if te else None,
                    "tmdb_title": (te or {}).get("name"), "how": how, "local_title": local,
                    "similarity": round(score(local, None, (te or {}).get("name") or "", "", None), 2)
                    if te and len(norm(local)) >= 2 else None})
    return out


async def best_order(tm: Tmdb, show_tmdb: dict, eps: list[dict], language: str | None = None) -> tuple[str, int, dict]:
    """TMM findBestMatchingEpisodeGroup: the order in which most numbered files find their episode by number."""
    numbered = [e for e in eps if e["season"] >= 0 and e["episode"] >= 0]
    # "absolute" ignores the season number, so it would "match" every file and always win -> never auto-picked
    opts = ["aired"]
    try:
        g = await tm.get(f"/tv/{show_tmdb['id']}/episode_groups")
        opts += [f"group:{x['id']}" for x in g.get("results", [])]
    except TmdbError:
        pass
    counts = {}
    for o in opts:
        m = EpisodeMatcher(tm, show_tmdb, o, language)
        await m.prepare({e["season"] for e in numbered})
        n = 0
        for e in numbered:
            te, _ = await m.match(e["season"], e["episode"], "", title_fallback=False)
            n += te is not None
        counts[o] = n
    best = max(opts, key=lambda o: (counts[o], o == "aired"))
    return best, counts[best], counts


# ---------------------------------------------------------------- tv shows
def show_art_base(show_dir: Path, typ: str) -> Path:
    if typ.startswith("season"):  # handled per season
        raise ValueError(typ)
    return show_dir / typ


def season_art_base(show_dir: Path, sn: int, typ: str) -> Path:
    t = {"season_poster": "poster", "season_fanart": "fanart", "season_banner": "banner",
         "season_landscape": "landscape"}[typ]
    return show_dir / (f"season-specials-{t}" if sn == 0 else f"season{sn:02d}-{t}")


async def _episode_fallback(tm: Tmdb, show_id: int, sn: int, lang: str, cache: dict) -> dict[int, dict]:
    fb = config.get().get("fallback_language")
    if not fb or fb == lang:
        return {}
    if sn not in cache:
        data = await tm.season(show_id, sn, fb)
        cache[sn] = {e["episode_number"]: e for e in data.get("episodes", [])}
    return cache[sn]


async def scrape_show(db: DB, tm: Tmdb, show_id: int, tmdb_id: int | None = None,
                      overwrite_thumbs: bool | None = None, episode_ids: set[int] | None = None,
                      opts: dict | None = None) -> str:
    """Whole show (tvshow.nfo, artwork, every episode) — or, with episode_ids, ONLY those episodes."""
    sh = db.one("SELECT * FROM shows WHERE id=?", (show_id,))
    if not sh:
        return "missing"
    if sh.get("locked"):
        db.update("shows", show_id, {"message": "已鎖定，不會刮削（先解除鎖定）"})
        return "locked"
    o = options("tv", opts)
    lang = o["language"]
    if overwrite_thumbs is None:
        overwrite_thumbs = o["overwrite"]
    s = config.get()
    try:
        first_scrape = not sh.get("tmdb_id")
        if tmdb_id is None:
            tmdb_id, msg = await _pick(tm, "tv", sh, lang)
            if tmdb_id is None:
                db.update("shows", show_id, {"status": "review", "message": msg})
                return "review"
        d = await tm.tv(tmdb_id, lang, s.get("fallback_language") or None)
        date = d.get("first_air_date") or ""
        show_dir = Path(sh["dir"])
        f = scanner.show_files(show_dir)
        old = _read_old(f["nfo"])
        ext = d.get("external_ids", {})
        meta = {
            "title": d.get("name"), "original_title": d.get("original_name"),
            "year": int(date[:4]) if date[:4].isdigit() else None, "premiered": date,
            "plot": d.get("overview"), "tagline": d.get("tagline"), "rating": d.get("vote_average"),
            "votes": d.get("vote_count"), "mpaa": _cert(d, s["certification_country"], "tv"),
            "status": d.get("status"), "tmdb_id": d["id"], "imdb_id": ext.get("imdb_id"), "tvdb_id": ext.get("tvdb_id"),
            "genres": await _genres(tm, "tv", d, lang),
            "studios": [n["name"] for n in d.get("networks", [])],
            "countries": d.get("origin_country", []),
            "tags": [k["name"] for k in (d.get("keywords") or {}).get("results", [])],
            "trailer": _trailer(d),
            **_people(d.get("credits", {})),
        }
        _merge(meta, old, o["fields"], o["overwrite"])
        old_names, old_plots = (old or {}).get("season_names") or {}, (old or {}).get("season_plots") or {}
        if "season_names" in o["fields"]:
            new = {x["season_number"]: x["name"] for x in d.get("seasons", []) if x.get("name")}
            meta["season_names"] = new if o["overwrite"] else {**new, **old_names}
        else:
            meta["season_names"] = old_names  # not selected / hand-edited titles stay
        eps = db.query("SELECT * FROM episodes WHERE show_id=?", (show_id,))
        only_eps = episode_ids is not None
        if only_eps:
            eps = [e for e in eps if e["id"] in episode_ids]
        order = sh.get("ep_order") or "aired"
        note = ""
        if first_scrape and not only_eps and order == "aired":
            best, n_best, counts = await best_order(tm, d, eps, lang)
            if best != "aired" and n_best > counts.get("aired", 0):
                order = best
                db.update("shows", show_id, {"ep_order": order})
                note = "（已自動改用最吻合的集數順序）"
        matcher = EpisodeMatcher(tm, d, order, lang)
        await matcher.prepare({e["season"] for e in eps})
        if not only_eps:
            await matcher.load_all()  # full TMDB episode list -> missing episodes + all season artwork
            if "season_overview" in o["fields"]:
                new = {sn: x.get("overview") for sn, x in matcher.seasons.items() if x.get("overview")}
                meta["season_plots"] = new if o["overwrite"] else {**new, **old_plots}
            else:
                meta["season_plots"] = old_plots
            # artwork
            need_fan = o["art"] & {"banner", "clearart", "discart", "characterart", "season_banner", "season_landscape"}
            fan = await fanart_tv("tv", meta) if need_fan else {}
            art_lang = s.get("art_language") or lang
            srcs = {k: v for k, v in art_sources(d, fan, art_lang, bool(s.get("fanart_without_text", True))).items()
                    if k in o["art"]}
            season_srcs: list[tuple[int, str, str]] = []
            local_seasons = {e["season"] for e in eps}
            for sn, data in matcher.seasons.items():
                if sn not in local_seasons:  # TMM only has season objects (and artwork) for seasons you have
                    continue
                if "season_poster" in o["art"]:
                    p = data.get("poster_path") or _fan_pick(fan.get("season_poster") or [], art_lang, sn)
                    if p:
                        season_srcs.append((sn, "season_poster", p))
                for typ in ("season_banner", "season_landscape"):
                    if typ in o["art"]:
                        u = _fan_pick(fan.get(typ) or [], art_lang, sn)
                        if u:
                            season_srcs.append((sn, typ, u))
                if "season_fanart" in o["art"] and sn > 0:
                    pass  # TMDB/fanart.tv have no per-season backgrounds
            meta["art_urls"] = {k: _url(v) for k, v in srcs.items()}
            meta["poster_url"], meta["fanart_url"] = _url(srcs.get("poster")), _url(srcs.get("fanart"))
            meta["season_urls"] = [(sn, t.replace("season_", ""), _url(u)) for sn, t, u in season_srcs]
            await asyncio.to_thread(nfo.write_tvshow, f["nfo"], meta)
            await asyncio.gather(*(save_art(tm, v, show_art_base(show_dir, k), o["overwrite"]) for k, v in srcs.items()),
                                 *(save_art(tm, u, season_art_base(show_dir, sn, t), o["overwrite"])
                                   for sn, t, u in season_srcs), return_exceptions=True)
        missing = 0
        ef_ = o["episode_fields"]
        fb_cache: dict = {}

        async def do_ep(e):
            nonlocal missing
            name = Path(e["path"]).name
            nums = e.get("episodes") or [e["episode"]]
            blocks, first = [], None
            for i, n in enumerate(nums):
                te, how = await matcher.match(e["season"], n, name, e.get("manual_se") if i == 0 else None,
                                              title_fallback=len(nums) == 1)
                if not te:
                    continue
                first = first or (te, how)
                by_num = how in ("集數", "接續")  # a continued file keeps its own S/E in the NFO too
                title, plot = te.get("name") or "", te.get("overview") or ""
                if GENERIC_EP.match(title) or not plot:
                    fb = (await _episode_fallback(tm, d["id"], te["season_number"], lang, fb_cache)).get(
                        te["episode_number"]) or {}
                    if GENERIC_EP.match(title) and fb.get("name") and not GENERIC_EP.match(fb["name"]):
                        title = fb["name"]
                    plot = plot or fb.get("overview") or ""
                em = {"title": title, "showtitle": meta["title"],
                      # NFO numbering: the file's own numbers when matched by number (aired/absolute/group);
                      # TMDB's numbers when matched by title or assigned by hand
                      "season": e["season"] if by_num else te["season_number"],
                      "episode": n if by_num else te["episode_number"],
                      "plot": plot, "aired": te.get("air_date"), "rating": te.get("vote_average"),
                      "votes": te.get("vote_count"), "runtime": te.get("runtime"), "tmdb_id": te.get("id"),
                      "thumb_url": IMG + "original" + te["still_path"] if te.get("still_path") else None,
                      "directors": [c["name"] for c in te.get("crew", []) if c.get("job") == "Director"],
                      "writers": [c["name"] for c in te.get("crew", []) if c.get("department") == "Writing"],
                      "actors": [{"name": a.get("name"), "role": a.get("character"),
                                  "thumb": IMG + "h632" + a["profile_path"] if a.get("profile_path") else None}
                                 for a in te.get("guest_stars", [])]}
                for fld, keys in (("title", ["title"]), ("plot", ["plot"]), ("aired", ["aired"]),
                                  ("rating", ["rating", "votes"]), ("runtime", ["runtime"]), ("actors", ["actors"]),
                                  ("crew", ["directors", "writers"]), ("thumb", ["thumb_url"])):
                    if fld not in ef_:
                        for k in keys:
                            em[k] = None
                blocks.append(em)
            if not first:
                missing += 1
                db.update("episodes", e["id"], {"status": "review", "tmdb_se": None, "match": "找不到"})
                return
            te, how = first
            ef = scanner.episode_files(Path(e["path"]))
            if not o["overwrite"] and ef["nfo"].is_file():
                old_e = nfo.read(ef["nfo"]) or {}
                for k in ("title", "plot"):
                    if old_e.get(k):
                        blocks[0][k] = old_e[k]
            await asyncio.to_thread(nfo.write_episodes, ef["nfo"], blocks)
            thumb = None
            if "thumb" in ef_:
                thumb = await _save_image(tm, te.get("still_path"), ef["thumb"], overwrite=overwrite_thumbs)
            db.update("episodes", e["id"], {"title": blocks[0]["title"], "plot": blocks[0]["plot"],
                                            "aired": blocks[0]["aired"], "rating": blocks[0]["rating"],
                                            "runtime": blocks[0]["runtime"],
                                            "thumb": thumb or e.get("thumb"), "nfo": str(ef["nfo"]),
                                            "status": "scraped", "match": how,
                                            "tmdb_se": f"S{te['season_number']:02d}E{te['episode_number']:02d}"})

        await asyncio.gather(*(do_ep(e) for e in eps))
        msg = (f"{missing} 集在 TMDB 找不到對應" if missing else "") + note
        if only_eps:
            db.update("shows", show_id, {"message": msg})
            scanner.rescan_show(db, show_id)
            return "scraped"
        db.update("shows", show_id, {"nfo": str(f["nfo"]), "status": "scraped", "message": msg,
                                     "tmdb_eps": matcher.episode_list(), "art_v": int(time.time())})
        scanner.rescan_show(db, show_id)
        return "scraped"
    except (TmdbError, OSError) as e:
        db.update("shows", show_id, {"status": "error", "message": str(e)})
        return "error"


async def refresh_episode_list(db: DB, tm: Tmdb, show_id: int) -> int:
    """TMM 「取得缺集資料」: store the full TMDB episode list (nothing on disk changes)."""
    sh = db.one("SELECT * FROM shows WHERE id=?", (show_id,))
    if not sh or not sh.get("tmdb_id"):
        return 0
    d = await tm.tv(sh["tmdb_id"], fallback=None)
    m = EpisodeMatcher(tm, d, "aired")
    await m.load_all()
    lst = m.episode_list()
    db.update("shows", show_id, {"tmdb_eps": lst})
    return len(lst)


# ---------------------------------------------------------------- batch
async def batch(db: DB, kind: str, ids: list[int], task: Task, opts: dict | None = None,
                by_id: bool = False) -> dict:
    """Scrape many items. by_id=True: TMM 「刮削所選項目的資料（不搜尋）」 — only items with a known TMDB id,
    using that id. Items that need a human decision are collected in result['review_ids'] (smart scrape)."""
    s = config.get()
    o = options("movie" if kind == "movie" else "tv", opts)
    tm = Tmdb(s["tmdb_key"], o["language"], int(s["concurrency"]))
    task.total = len(ids)
    counts: dict[str, int] = {}
    review: list[int] = []
    sem = asyncio.Semaphore(max(1, int(s["concurrency"]) // 2) if kind == "tv" else int(s["concurrency"]))
    table = "movies" if kind == "movie" else "shows"

    async def one(i):
        if task.cancelled:
            return
        async with sem:
            if task.cancelled:
                return
            row = db.one(f"SELECT * FROM {table} WHERE id=?", (i,))
            if not row:
                return
            if by_id:
                if not row.get("tmdb_id"):
                    r = "no_id"
                elif kind == "movie":
                    r = await scrape_movie(db, tm, i, row["tmdb_id"], opts)
                else:
                    r = await scrape_show(db, tm, i, row["tmdb_id"], opts=opts)
            elif kind == "movie":
                r = await scrape_movie(db, tm, i, None, opts)
            else:
                # show already identified, only new episodes missing -> fill the episodes with the known id
                # (re-searching could swap e.g. one 光之美少女 series for another)
                known = row["tmdb_id"] if row["status"] == "scraped" and row["tmdb_id"] else None
                if not known and row["status"] == "scraped" and row.get("dir"):
                    known = await _tmdb_from_tvdb(tm, row)  # scraped by TMM with TVDB only
                if known:
                    todo = {e["id"] for e in db.query(
                        "SELECT id FROM episodes WHERE show_id=? AND status!='scraped'", (i,))}
                    r = await scrape_show(db, tm, i, known, episode_ids=todo, opts=opts) if todo else "scraped"
                else:
                    r = await scrape_show(db, tm, i, opts=opts)
            counts[r] = counts.get(r, 0) + 1
            task.done += 1
            row = db.one(f"SELECT title, message FROM {table} WHERE id=?", (i,))
            if row:
                task.message = row["title"] or ""
                if r in ("error", "review", "no_id", "locked"):
                    task.errors.append(f"{row['title']}: {row['message'] or ('沒有 TMDB 編號' if r == 'no_id' else '')}")
                if r == "review":
                    review.append(i)
    try:
        await asyncio.gather(*(one(i) for i in ids))
    finally:
        await tm.close()
    return {**counts, "review_ids": review, "kind": table}


async def _tmdb_from_tvdb(tm: Tmdb, row: dict) -> int | None:
    """A show TMM scraped with TVDB has only a tvdb uniqueid: translate it to TMDB instead of searching again."""
    info = nfo.read(Path(row["nfo"])) if row.get("nfo") and Path(row["nfo"]).is_file() else None
    tvdb = (info or {}).get("tvdb_id")
    if not tvdb:
        return None
    try:
        r = await tm.get(f"/find/{tvdb}", external_source="tvdb_id")
    except TmdbError:
        return None
    hits = r.get("tv_results") or []
    return hits[0]["id"] if hits else None


# ---------------------------------------------------------------- artwork chooser
async def artwork_options(tm: Tmdb, kind: str, row: dict, typ: str, season: int | None = None) -> list[dict]:
    """Every candidate for one artwork type (TMM image chooser): TMDB images in all languages + fanart.tv."""
    tk = "movie" if kind == "movies" else "tv"
    tid = row.get("tmdb_id")
    if not tid:
        return []
    out = []
    tm_key = {"poster": "posters", "keyart": "posters", "fanart": "backdrops", "landscape": "backdrops",
              "clearlogo": "logos", "season_poster": "posters"}.get(typ)
    if tm_key:
        im = await tm.images(tk, tid, season if typ.startswith("season") else None)
        for i in im.get(tm_key, []):
            if typ == "keyart" and i.get("iso_639_1"):
                continue
            out.append({"src": i["file_path"], "preview": IMG + ("w300" if tm_key != "posters" else "w185") + i["file_path"],
                        "lang": i.get("iso_639_1"), "w": i.get("width"), "h": i.get("height"),
                        "votes": i.get("vote_average"), "source": "TMDB"})
    ids = {"tmdb_id": tid}
    if tk == "tv":
        ids["tvdb_id"] = (await tm.get(f"/tv/{tid}/external_ids")).get("tvdb_id")
    fan = await fanart_tv(tk, ids)
    for x in fan.get(typ, []):
        if season is not None and str(x.get("season")) not in (str(season), "all"):
            continue
        out.append({"src": x["url"], "preview": x["url"].replace("/fanart/", "/preview/"), "lang": x["lang"],
                    "w": None, "h": None, "votes": x["likes"], "source": "fanart.tv"})
    return out


async def set_artwork(db: DB, tm: Tmdb, kind: str, rid: int, typ: str, src: str, season: int | None = None) -> str:
    """Save one chosen image (TMDB path or URL) under the TMM file name for that type, then refresh the row."""
    if kind == "movies":
        m = db.one("SELECT * FROM movies WHERE id=?", (rid,))
        path = await save_art(tm, src, movie_art_base(m, typ))
        scanner.rescan_movie(db, rid)
    else:
        sh = db.one("SELECT * FROM shows WHERE id=?", (rid,))
        base = season_art_base(Path(sh["dir"]), season or 0, typ) if typ.startswith("season") \
            else show_art_base(Path(sh["dir"]), typ)
        path = await save_art(tm, src, base)
        scanner.rescan_show(db, rid)
    if typ == "poster":
        db.update(kind, rid, {"art_v": int(time.time())})
    return path or ""
