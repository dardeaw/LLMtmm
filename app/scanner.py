"""Datasource scanning. Movie scan skips tv-like folders (SKIP_SUBTREE); tv scan recursively collects
tv-show layers (collectTvShowDirs) - same behaviour as the customised TMM 5.3.1."""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import config, detect, nfo
from .db import DB
from .tasks import Task

IMG_EXT = (".jpg", ".png", ".jpeg", ".webp")


# ---------------------------------------------------------------- artwork / nfo locations (TMM naming)
def movie_base(m: dict) -> Path:
    """FILENAME_* base: <dir>/<video stem> ; disc folder -> <dir>/movie ; stacked -> stem without cd1."""
    d = Path(m["dir"])
    if m.get("disc"):
        return d / "movie"
    stem = Path(m["path"]).stem
    if m.get("parts") and len(m["parts"]) > 1:
        stem = detect.STACK_RE.sub("", stem) or stem
    return d / stem


def movie_files(m: dict) -> dict[str, Path]:
    b = movie_base(m)
    return {"nfo": b.with_name(b.name + ".nfo"), "poster": b.with_name(b.name + "-poster.jpg"),
            "fanart": b.with_name(b.name + "-fanart.jpg")}


def show_files(show_dir: Path) -> dict[str, Path]:
    return {"nfo": show_dir / "tvshow.nfo", "poster": show_dir / "poster.jpg", "fanart": show_dir / "fanart.jpg",
            "banner": show_dir / "banner.jpg"}


def season_poster(show_dir: Path, season: int) -> Path:
    return show_dir / ("season-specials-poster.jpg" if season == 0 else f"season{season:02d}-poster.jpg")


def episode_files(ep_path: Path) -> dict[str, Path]:
    stem = ep_path.stem
    return {"nfo": ep_path.with_name(stem + ".nfo"), "thumb": ep_path.with_name(stem + "-thumb.jpg")}


def _find_existing(primary: Path, fallbacks: list[str]) -> str | None:
    cands = [primary] + [primary.with_suffix(e) for e in IMG_EXT if e != primary.suffix]
    cands += [primary.parent / f for f in fallbacks]
    for c in cands:
        if c.is_file():
            return str(c)
    return None


# ---------------------------------------------------------------- all artwork types (TMM MediaFileHelper names)
ART_TYPES = {"poster": ("poster", "cover", "folder"), "fanart": ("fanart", "backdrop", "background"),
             "banner": ("banner",), "clearart": ("clearart",), "clearlogo": ("clearlogo", "logo"),
             "discart": ("discart", "disc"), "keyart": ("keyart",), "landscape": ("landscape", "thumb"),
             "characterart": ("characterart",)}
ART_LABELS = {"poster": "海報", "fanart": "背景圖", "banner": "橫幅", "clearart": "透明圖", "clearlogo": "透明標誌",
              "discart": "光碟圖", "keyart": "主視覺", "landscape": "風景圖(縮圖)", "characterart": "角色圖"}
SUB_EXT = (".srt", ".ass", ".ssa", ".sub", ".idx", ".sup", ".vtt", ".smi")


def find_art(d: Path, stem: str | None, names: set[str] | None = None, single: bool = True) -> dict[str, str]:
    """{type: path} of every artwork file of an item: '<stem>-poster.jpg' (FILENAME_ style) or, when the item owns
    the folder, plain 'poster.jpg' / 'logo.png' … (Kodi style)."""
    names = names if names is not None else {e.name for e in _scandir(d) if e.is_file()}
    low = {n.lower(): n for n in names}
    out: dict[str, str] = {}
    for typ, words in ART_TYPES.items():
        for w in words:
            for ext in IMG_EXT:
                cands = ([f"{stem}-{w}{ext}".lower(), f"{stem}.{w}{ext}".lower()] if stem else []) + \
                        ([f"{w}{ext}"] if single else [])
                hit = next((low[c] for c in cands if c in low), None)
                if hit:
                    out[typ] = str(d / hit)
                    break
            if typ in out:
                break
    ef = d / "extrafanart"
    if single and ef.is_dir():
        n = sum(1 for e in _scandir(ef) if e.name.lower().endswith(IMG_EXT))
        if n:
            out["extrafanart"] = f"{n}"
    return out


_SEASON_ART = re.compile(r"(?i)^season(\d{1,4}|-specials|-all)(?:-(poster|fanart|backdrop|banner|thumb|landscape))?"
                         r"\.(jpe?g|png|webp)$")


def season_art(show_dir: Path) -> dict[str, str]:
    """Season artwork {'s1-poster': path, 's0-banner': …}: 'season01-poster.jpg' in the show folder (TMM) or
    'poster.jpg' inside a season folder."""
    out: dict[str, str] = {}
    norm = {"backdrop": "fanart", "thumb": "landscape", None: "poster"}
    for e in _scandir(show_dir):
        if e.is_file():
            m = _SEASON_ART.match(e.name)
            if m and m.group(1).lower() != "-all":
                sn = 0 if m.group(1).lower() == "-specials" else int(m.group(1))
                out[f"s{sn}-{norm.get(m.group(2) and m.group(2).lower(), m.group(2) and m.group(2).lower())}"] = e.path
        elif e.is_dir(follow_symlinks=False):
            sn = detect.season_from_folder(e.name)
            if sn is not None:
                for k, v in find_art(Path(e.path), None).items():
                    if k in ("poster", "fanart", "banner", "landscape"):
                        out.setdefault(f"s{sn}-{k}", v)
    return out


def find_subs(d: Path, stem: str, names: set[str] | None = None) -> list[str]:
    """External subtitle files of a video: '<stem>.srt', '<stem>.zh-TW.ass', '<stem>.cht.srt' -> ['zh-TW', 'cht', '']."""
    names = names if names is not None else {e.name for e in _scandir(d) if e.is_file()}
    out = []
    for n in names:
        if n.startswith(stem) and n.lower().endswith(SUB_EXT):
            mid = n[len(stem):].rsplit(".", 1)[0].strip(".-_ ")
            out.append(mid)
    return sorted(out)


def meta_from_nfo(info: dict) -> dict:
    """NFO fields kept in the library row (shared by movies and shows)."""
    return {k: info.get(k) for k in ("tagline", "mpaa", "premiered", "votes", "studios", "countries", "directors",
                                     "writers", "actors", "tags", "sorttitle", "userrating", "watched", "locked",
                                     "dateadded", "trailer")}


# ---------------------------------------------------------------- helpers
def mtime(p: str | Path | None) -> float | None:
    try:
        return os.stat(p).st_mtime if p else None
    except OSError:
        return None


def _scandir(d: Path):
    try:
        return list(os.scandir(d))
    except OSError:
        return []


def source_offline(root: Path) -> bool:
    """TMM: a data source that is missing OR whose root is empty (unmounted share / bind mount) is skipped —
    otherwise the cleanup would wipe every item of that source (incl. ignore flags) from the library."""
    if not root.is_dir():
        return True
    try:
        return not any(True for _ in os.scandir(root))
    except OSError:
        return True


def _skip_dir(name: str, skip: set[str]) -> bool:
    return detect.is_hidden_or_system(name) or name in skip or name.lower() in detect.EXTRA_DIRS


# ---------------------------------------------------------------- movies
def _register_movie(db: DB, src: str, d: Path, files: list[str], multi: bool, disc: bool, s: dict) -> str:
    main = files[0]
    # Title/year always come from the video FILE name (user rule: never the folder name).
    # Only disc folders (BDMV / VIDEO_TS) have no file name, so they use their folder name.
    parsed_from = Path(d).name if disc else Path(main).name
    title, year = detect.parse_movie_name(parsed_from, s["bad_words"], is_file=not disc)
    row = {"path": main, "dir": str(d), "datasource": src, "multi": int(multi), "disc": int(disc),
           "parts": files, "parsed_title": title, "parsed_year": year}
    existing = db.one("SELECT * FROM movies WHERE path=?", (main,))
    m = {**(existing or {}), **row}
    f = movie_files(m)
    info = nfo.read(f["nfo"]) if f["nfo"].is_file() else None
    if info is None and not multi and not disc:
        for alt in ("movie.nfo",):
            if (d / alt).is_file():
                info = nfo.read(d / alt)
                f["nfo"] = d / alt
    names = {e.name for e in _scandir(d) if e.is_file()}
    art = find_art(d, movie_base(m).name, names, single=not multi)
    row["art"] = art
    row["poster"] = art.get("poster")
    row["fanart"] = art.get("fanart")
    row["subs"] = [] if disc else find_subs(d, movie_base(m).name, names)
    row["art_v"] = int(mtime(row["poster"]) or 0) or None
    row["added"] = mtime(main)
    size = 0
    if not disc:
        for p in files:
            try:
                size += os.stat(p).st_size
            except OSError:
                pass
    row["size"] = size or None
    if info:
        row.update({"nfo": str(f["nfo"]), "title": info["title"], "original_title": info["original_title"],
                    "year": info["year"], "tmdb_id": info["tmdb_id"], "imdb_id": info["imdb_id"],
                    "plot": info["plot"], "rating": info["rating"], "runtime": info["runtime"],
                    "genres": info["genres"], "edition": info["edition"], "special": info.get("special"),
                    "collection": info.get("collection") or None, "collection_id": info.get("collection_id"),
                    **meta_from_nfo(info)})
        if info["tmdb_id"] or info["imdb_id"] or info.get("special"):
            row["status"] = "scraped"
    else:
        row["nfo"] = None
        if existing and existing["status"] == "scraped":
            row["status"] = "new"
        # no NFO: show the parsed name; refresh it when the parse rule changes, unless edited by hand
        if not existing or (existing.get("title") or "") == (existing.get("parsed_title") or "") \
                or existing["status"] == "scraped":
            row.update({"title": title, "year": year, "edition": detect.detect_edition(parsed_from)})
    db.upsert("movies", "path", row)
    return main


def scan_movies(db: DB, task: Task | None = None, only_source: str | None = None) -> dict:
    s = config.get()
    vext = set(s["video_ext"])
    skip = set(s["movie_skip"])
    stats = {"movies": 0, "skipped_tv": 0, "missing_sources": []}

    for src in s["movie_sources"]:
        if only_source and src != only_source:
            continue
        root = Path(src)
        if source_offline(root):
            stats["missing_sources"].append(src)
            continue
        seen: set[str] = set()
        stack = [root]
        while stack:
            if task and task.cancelled:
                return stats
            d = stack.pop()
            if task:
                task.message = str(d)
                task.done += 1
            entries = _scandir(d)
            names = {e.name for e in entries}
            if ".nomedia" in names or ".tmmignore" in names:
                continue
            if d != root and detect.looks_like_tv_show_layer(d, vext):
                stats["skipped_tv"] += 1
                continue
            sub = [e for e in entries if e.is_dir(follow_symlinks=False)]
            disc_dirs = [e for e in sub if e.name.upper() in ("BDMV", "VIDEO_TS")]
            if disc_dirs and d != root:
                seen.add(_register_movie(db, src, d, [str(Path(disc_dirs[0].path))], False, True, s))
                stats["movies"] += 1
                continue
            videos = sorted(e.name for e in entries if e.is_file() and detect.is_video(e.name, vext)
                            and not detect.EXTRA_FILE_RE.search(os.path.splitext(e.name)[0]))
            groups: dict[str, list[str]] = {}
            for v in videos:
                groups.setdefault(detect.stack_base(v), []).append(str(d / v))
            multi = len(groups) > 1 or d == root
            for files in groups.values():
                seen.add(_register_movie(db, src, d, sorted(files), multi, False, s))
                stats["movies"] += 1
            for e in sub:
                if not _skip_dir(e.name, skip):
                    stack.append(Path(e.path))
        # drop rows of this source that disappeared
        for r in db.query("SELECT id, path, locked FROM movies WHERE datasource=?", (src,)):
            if r["path"] not in seen and not r["locked"]:  # TMM: locked items are never cleaned up
                db.execute("DELETE FROM movies WHERE id=?", (r["id"],))
    # drop rows of sources removed from settings
    srcs = s["movie_sources"]
    if srcs and not only_source:
        db.execute(f"DELETE FROM movies WHERE datasource NOT IN ({','.join('?' * len(srcs))})", tuple(srcs))
    return stats


# ---------------------------------------------------------------- tv shows
def collect_tv_show_dirs(d: Path, vext: set[str], skip: set[str], out: list[Path]) -> None:
    if detect.looks_like_tv_show_layer(d, vext):
        out.append(d)
        return
    for e in _scandir(d):
        if e.is_dir(follow_symlinks=False) and not _skip_dir(e.name, skip):
            collect_tv_show_dirs(Path(e.path), vext, skip, out)


def _show_episodes(show_dir: Path, vext: set[str], skip: set[str]) -> list[tuple[Path, int, list[int], float]]:
    """All episode videos below a show folder: (path, season, [episodes], mtime)."""
    res = []

    def walk(d: Path, folder_season: int | None):
        for e in _scandir(d):
            if e.is_dir(follow_symlinks=False):
                if _skip_dir(e.name, skip):
                    continue
                fs = detect.season_from_folder(e.name)
                walk(Path(e.path), fs if fs is not None else folder_season)
            elif e.is_file() and detect.is_video(e.name, vext):
                if detect.EXTRA_FILE_RE.search(os.path.splitext(e.name)[0]):
                    continue
                season, eps = detect.parse_episode(e.name, specials=True)
                if not eps:
                    # TMM: a video without a season/episode number is still part of the show ("uncategorized",
                    # -1/-1) so it can be matched by title or assigned by hand later — never silently dropped
                    season, eps = -1, [-1]
                elif season is None:
                    season = folder_season if folder_season is not None else 1
                try:
                    mt = e.stat().st_mtime
                except OSError:
                    mt = 0.0
                res.append((Path(e.path), season, eps, mt))

    walk(show_dir, None)
    return res


def _season_dirs(d: Path) -> list[Path]:
    return sorted(Path(e.path) for e in _scandir(d) if e.is_dir(follow_symlinks=False) and detect.is_season_folder(e.name))


def _register_show(db: DB, src: str, d: Path, s: dict, vext: set[str], skip: set[str]) -> int:
    episodes = _show_episodes(d, vext, skip)
    # show name/year from the episode FILE names (user rule); folder name only if no file carries a name (01.mkv)
    title, year, _sample = detect.show_name_from_files([p.name for p, *_ in episodes], s["bad_words"])
    if not title:
        title, year = detect.parse_movie_name(d.name, s["bad_words"], is_file=False)
    f = show_files(d)
    existing = db.one("SELECT * FROM shows WHERE dir=?", (str(d),))
    art = find_art(d, None)
    art.update(season_art(d))
    row = {"dir": str(d), "datasource": src, "parsed_title": title, "parsed_year": year}
    nfo_path = f["nfo"] if f["nfo"].is_file() else None
    seasons = _season_dirs(d)
    if nfo_path is None:
        # seasons kept as 「東京食種Season 1..4」 each with its own tvshow.nfo/poster (old TMM layout): borrow them
        for sd in seasons:
            if (sd / "tvshow.nfo").is_file():
                nfo_path = sd / "tvshow.nfo"
                break
    for sd in seasons:  # show-level artwork missing in the show folder -> borrow from a season folder
        for k, v in find_art(sd, None).items():
            art.setdefault(k, v)
    row["art"] = art
    row["poster"], row["fanart"] = art.get("poster"), art.get("fanart")
    info = nfo.read(nfo_path) if nfo_path else None
    if info:
        row.update({"nfo": str(nfo_path), "title": info["title"], "original_title": info["original_title"],
                    "year": info["year"], "tmdb_id": info["tmdb_id"], "imdb_id": info["imdb_id"],
                    "plot": info["plot"], "rating": info["rating"], "genres": info["genres"],
                    "aired_status": info.get("aired_status"), **meta_from_nfo(info),
                    "season_meta": {str(sn): {"name": info["season_names"].get(sn, ""), "plot": info["season_plots"].get(sn, "")}
                                    for sn in set(info["season_names"]) | set(info["season_plots"])}})
        if info["tmdb_id"] or info["imdb_id"] or info["tvdb_id"]:
            row["status"] = "scraped"
    else:
        row["nfo"] = None
        if existing and existing["status"] == "scraped":
            row["status"] = "new"
        if not existing or (existing.get("title") or "") == (existing.get("parsed_title") or "") \
                or existing["status"] == "scraped":
            row.update({"title": title, "year": year})
    row["art_v"] = int(mtime(row["poster"]) or 0) or None
    row["added"] = max((x[3] for x in episodes), default=None) or mtime(d)
    sid = db.upsert("shows", "dir", row)

    seen = set()
    old_eps = {r["path"]: r["status"] for r in db.query("SELECT path, status FROM episodes WHERE show_id=?", (sid,))}
    dir_names: dict[Path, set[str]] = {}
    for p, season, eps, _mt in episodes:
        ef = episode_files(p)
        names = dir_names.setdefault(p.parent, {e.name for e in _scandir(p.parent) if e.is_file()})
        er = {"show_id": sid, "path": str(p), "season": season, "episode": eps[0], "episodes": eps,
              "thumb": _find_existing(ef["thumb"], []), "nfo": None, "subs": find_subs(p.parent, p.stem, names)}
        einfo = nfo.read(ef["nfo"]) if ef["nfo"].is_file() else None
        if einfo:
            er.update({"nfo": str(ef["nfo"]), "title": einfo["title"], "plot": einfo["plot"],
                       "aired": einfo["premiered"], "status": "scraped", "rating": einfo["rating"],
                       "runtime": einfo["runtime"], "watched": einfo["watched"]})
            # TMM: the episode NFO's season/episode beat the file name (e.g. a special filed as S01E65 that was
            # matched to S00E01 by its title); a multi-episode NFO lists every episode of the file
            blocks = nfo.read_all_episodes(ef["nfo"])
            nums = [b["episode"] for b in blocks if b["episode"] is not None]
            if einfo["season"] is not None and nums:
                er.update({"season": einfo["season"], "episode": nums[0], "episodes": nums})
        elif old_eps.get(str(p)) == "scraped":  # its NFO was deleted -> not scraped any more
            er.update({"status": "new", "title": None, "plot": None, "aired": None, "tmdb_se": None, "match": None})
        db.upsert("episodes", "path", er)
        seen.add(str(p))
    for r in db.query("SELECT id, path FROM episodes WHERE show_id=?", (sid,)):
        if r["path"] not in seen:
            db.execute("DELETE FROM episodes WHERE id=?", (r["id"],))
    return sid


def scan_tv(db: DB, task: Task | None = None, only_source: str | None = None) -> dict:
    s = config.get()
    vext = set(s["video_ext"])
    skip = set(s["tv_skip"])
    stats = {"shows": 0, "missing_sources": []}
    for src in s["tv_sources"]:
        if only_source and src != only_source:
            continue
        root = Path(src)
        if source_offline(root):
            stats["missing_sources"].append(src)
            continue
        show_dirs: list[Path] = []
        for e in _scandir(root):
            if e.is_dir(follow_symlinks=False) and not _skip_dir(e.name, skip):
                collect_tv_show_dirs(Path(e.path), vext, skip, show_dirs)
        if task:
            task.total += len(show_dirs)
        seen = set()
        for d in show_dirs:
            if task and task.cancelled:
                return stats
            if task:
                task.message = str(d)
            _register_show(db, src, d, s, vext, skip)
            seen.add(str(d))
            stats["shows"] += 1
            if task:
                task.done += 1
        for r in db.query("SELECT id, dir, locked FROM shows WHERE datasource=?", (src,)):
            if r["dir"] not in seen and not r["locked"]:
                db.execute("DELETE FROM shows WHERE id=?", (r["id"],))
    srcs = s["tv_sources"]
    if srcs and not only_source:
        db.execute(f"DELETE FROM shows WHERE datasource NOT IN ({','.join('?' * len(srcs))})", tuple(srcs))
    return stats


def rescan_show(db: DB, show_id: int) -> None:
    sh = db.one("SELECT * FROM shows WHERE id=?", (show_id,))
    if sh:
        s = config.get()
        _register_show(db, sh["datasource"], Path(sh["dir"]), s, set(s["video_ext"]), set(s["tv_skip"]))


def rescan_movie(db: DB, movie_id: int) -> None:
    m = db.one("SELECT * FROM movies WHERE id=?", (movie_id,))
    if m:
        _register_movie(db, m["datasource"], Path(m["dir"]), m["parts"] or [m["path"]], bool(m["multi"]),
                        bool(m["disc"]), config.get())
