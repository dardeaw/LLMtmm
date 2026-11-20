"""Renamer with TMM-style templates. Always preview first; the last rename can be undone.

Templates: ${token}, ${prefix,token,suffix} (whole block left out when the token is empty) and renderers
${title;first} (first letter, digits -> the 「首字為數字時」 setting), ${title;upper}, ${title;lower}.
Movies: folder = <datasource>/<folder pattern> (TMM), files = <file pattern> + the original suffix of every
side file (-poster.jpg, .zh.srt, -trailer.mkv, .vsmeta …).
TV: show folder = <datasource>/<show pattern>, season folder = <season pattern> ("Specials" for season 0),
episode files = <episode pattern>; multi-episode files follow the multi-episode style (REPEAT / EXTEND / RANGE)."""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from pathlib import Path

from . import config, detect, scanner
from .db import DB

ILLEGAL_DROP = re.compile(r'[\\/"<>|?*\x00-\x1f]')
TOKEN = re.compile(r"\$\{([^}]*)\}")
SIDE_RE = re.compile(
    r"(?i)^(-(poster|fanart|banner|clearlogo|clearart|discart|disc|landscape|thumb|logo|keyart|characterart|"
    r"trailer|sample|\d+-\d+))?(\.[\w-]{1,12})*\.(nfo|jpg|jpeg|png|webp|tbn|bif|srt|ass|ssa|sub|idx|sup|vtt|smi|txt|"
    r"mkv|mp4|avi|m4v|mov|webm|xml|vsmeta)$")
HISTORY = config.DATA_DIR / "rename_history.json"


def media_tokens(path: str, mi: dict | None = None) -> dict:
    """videoFormat / audioCodec … from the cached media info (or read now)."""
    if not mi:
        from .mediainfo import probe
        mi = probe(path)
    if not mi or mi.get("error"):
        return {}
    ch = mi.get("ach")
    return {"videoFormat": mi.get("res") or "", "videoResolution": f"{mi.get('w')}x{mi.get('h')}" if mi.get("w") else "",
            "videoCodec": mi.get("vcodec") or "", "audioCodec": mi.get("acodec") or "",
            "audioChannels": f"{ch}ch" if ch else "", "hdr": "HDR" if mi.get("hdr") else ""}


def _value(values: dict, key: str):
    key = key.strip()
    rend = None
    if ";" in key:
        key, rend = key.split(";", 1)
    key = {"movieSet.title": "collection", "movieSet.name": "collection"}.get(key, key)
    val = values.get(key)
    if val in (None, ""):
        return None
    s = str(val)
    if rend == "first":
        c = unicodedata.normalize("NFKD", s.lstrip())[:1].upper()
        return config.get().get("rename_first_char", "#") if c.isdigit() else c
    if rend == "upper":
        return s.upper()
    if rend == "lower":
        return s.lower()
    return s


def render(template: str, values: dict, s: dict | None = None) -> str:
    s = s or config.get()

    def rep(m):
        parts = m.group(1).split(",")
        if len(parts) == 3:
            pre, key, suf = parts
            val = _value(values, key)
            return f"{pre}{val}{suf}" if val is not None else ""
        val = _value(values, m.group(1))
        return "" if val is None else val

    out = TOKEN.sub(rep, template)
    c = s.get("rename_colon", "-") or ""
    out = re.sub(r"\s*[:：]\s*", f" {c} " if c.strip() else " ", out)  # TMM renamerColonReplacement
    out = ILLEGAL_DROP.sub("", out)
    if s.get("rename_ascii"):
        out = unicodedata.normalize("NFKD", out).encode("ascii", "ignore").decode()
    out = re.sub(r"\(\s*\)|\[\s*\]", "", out)
    out = re.sub(r"\s+", " ", out).strip(" .-_")
    if s.get("rename_space"):
        out = out.replace(" ", s["rename_space"])
    return out


def _sidecars(d: Path, old_stem: str, main_name: str) -> list[str]:
    """Files in d that belong to old_stem: '<stem>.nfo', '<stem>-poster.jpg', '<stem>.zh.srt', ..."""
    out = []
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for n in names:
        if n == main_name or not n.startswith(old_stem):
            continue
        rest = n[len(old_stem):]
        if SIDE_RE.match(rest) and (d / n).is_file():
            out.append(n)
    return out


def _check(ops: list[tuple[str, str]]) -> str:
    srcs = {os.path.normcase(s) for s, _ in ops}
    dsts = set()
    for s, d in ops:
        nd = os.path.normcase(d)
        if nd in dsts:
            return f"目標重複: {d}"
        dsts.add(nd)
        if os.path.exists(d) and nd not in srcs and nd != os.path.normcase(s):
            return f"目標已存在: {d}"
    return ""


# ---------------------------------------------------------------- movies
def movie_values(m: dict, s: dict, need_media: bool) -> dict:
    y = m.get("year")
    vals = {"title": m.get("title") or m.get("parsed_title"), "originalTitle": m.get("original_title"),
            "sorttitle": m.get("sorttitle") or m.get("title"), "year": y, "edition": m.get("edition"),
            "imdb": m.get("imdb_id"), "tmdb": m.get("tmdb_id"), "certification": m.get("mpaa"),
            "collection": m.get("collection"), "genre": (m.get("genres") or [None])[0],
            "rating": m.get("rating"), "decade": f"{y // 10 * 10}s" if y else None}
    if need_media:
        vals.update(media_tokens(m["path"], m.get("mi")))
    return vals


def preview_movie(m: dict) -> dict:
    s = config.get()
    if m.get("locked"):
        return {"ops": [], "file_ops": [], "dir_op": None, "error": "已鎖定，不改名"}
    tpl = s["movie_rename_file"] + s["movie_rename_path"]
    vals = movie_values(m, s, any(t in tpl for t in ("videoFormat", "audioCodec", "videoCodec", "audioChannels",
                                                       "videoResolution", "hdr")))
    ops: list[tuple[str, str]] = []
    d = Path(m["dir"])
    new_dir = d
    if s["movie_rename_path_enabled"] and not m["multi"] and str(d) != m["datasource"]:
        nd = render(s["movie_rename_path"], vals, s)
        if nd:
            new_dir = Path(m["datasource"]) / nd  # TMM: <datasource>/<pattern>
    if m.get("disc"):  # BDMV / VIDEO_TS: only the folder is renamed
        dir_op = (str(d), str(new_dir)) if new_dir != d else None
        err = f"目標資料夾已存在: {new_dir}" if dir_op and os.path.exists(new_dir) else ""
        return {"ops": [], "file_ops": [], "dir_op": dir_op, "error": err}
    parts = m.get("parts") or [m["path"]]
    if s["movie_rename_file_enabled"]:
        new_stem = render(s["movie_rename_file"], vals, s)
        old_base = scanner.movie_base(m).name
        stacked = len(parts) > 1
        for p in parts:
            p = Path(p)
            suffix = ""
            if stacked:
                mm = detect.STACK_RE.search(p.stem)
                suffix = mm.group(0) if mm else ""
            ops.append((str(p), str(d / f"{new_stem}{suffix}{p.suffix}")))
        for n in _sidecars(d, old_base, Path(parts[0]).name):
            if any(n == Path(p).name for p in parts):
                continue
            ops.append((str(d / n), str(d / (new_stem + n[len(old_base):]))))
    ops = [(a, b) for a, b in ops if a != b]
    final = [(a, str(new_dir / Path(b).name)) for a, b in ops]
    dir_op = (str(d), str(new_dir)) if new_dir != d else None
    err = _check(ops)
    if not err and dir_op and os.path.exists(dir_op[1]) and os.path.normcase(dir_op[0]) != os.path.normcase(dir_op[1]):
        err = f"目標資料夾已存在: {dir_op[1]}"
    return {"ops": final, "file_ops": ops, "dir_op": dir_op, "error": err}


def apply_movie(db: DB, m: dict, log: list | None = None) -> dict:
    p = preview_movie(m)
    if p["error"]:
        return p
    done: list[tuple[str, str]] = []
    for a, b in p["file_ops"]:
        os.rename(a, b)
        done.append((a, b))
    new_dir = Path(m["dir"])
    if p["dir_op"]:
        Path(p["dir_op"][1]).parent.mkdir(parents=True, exist_ok=True)
        os.rename(*p["dir_op"])
        done.append(tuple(p["dir_op"]))
        new_dir = Path(p["dir_op"][1])
        _remove_empty_parents(Path(p["dir_op"][0]).parent, m["datasource"])
    if m.get("disc"):
        db.update("movies", m["id"], {"path": str(new_dir / Path(m["path"]).name), "dir": str(new_dir),
                                      "parts": [str(new_dir / Path(m["path"]).name)]})
    else:
        fo = dict(p["file_ops"])
        mp = fo.get(m["path"], m["path"])
        parts = [fo.get(x, x) for x in (m.get("parts") or [m["path"]])]
        db.update("movies", m["id"], {"path": str(new_dir / Path(mp).name), "dir": str(new_dir),
                                      "parts": [str(new_dir / Path(x).name) for x in parts]})
    scanner.rescan_movie(db, m["id"])
    if log is not None:
        log.append({"kind": "movies", "id": m["id"], "ops": done})
    return p


# ---------------------------------------------------------------- tv
def _episode_name(s: dict, sh: dict, e: dict, vals_base: dict) -> str:
    eps = e.get("episodes") or [e["episode"]]
    vals = dict(vals_base, title=e.get("title") or "", seasonNr=e["season"], seasonNr2=f"{e['season']:02d}",
                episodeNr=eps[0], episodeNr2=f"{eps[0]:02d}", airedDate=e.get("aired") or "")
    name = render(s["episode_rename_file"], vals, s)
    if len(eps) > 1:
        one = f"S{e['season']:02d}E{eps[0]:02d}"
        style = s.get("multi_episode_style", "REPEAT")
        if style == "EXTEND":
            many = one + "".join(f"E{n:02d}" for n in eps[1:])
        elif style == "RANGE":
            many = f"{one}-E{eps[-1]:02d}"
        else:
            many = " ".join(f"S{e['season']:02d}E{n:02d}" for n in eps)
        name = name.replace(one, many, 1)
    return name


def preview_show(sh: dict, eps: list[dict]) -> dict:
    """Show folder + season folders + episode files (TMM TvShowRenamer)."""
    s = config.get()
    if sh.get("locked"):
        return {"ops": [], "dir_op": None, "error": "已鎖定，不改名"}
    show_dir = Path(sh["dir"])
    vals_base = {"showTitle": sh.get("title") or sh.get("parsed_title"), "showYear": sh.get("year"),
                 "showOriginalTitle": sh.get("original_title"), "showTmdb": sh.get("tmdb_id"),
                 "showImdb": sh.get("imdb_id"), "year": sh.get("year")}
    new_show = show_dir
    if s.get("tv_rename_show_folder_enabled") and str(show_dir) != sh["datasource"]:
        nd = render(s["tv_rename_show_folder"], vals_base, s)
        if nd:
            new_show = Path(sh["datasource"]) / nd
    ops: list[tuple[str, str]] = []   # paths inside the OLD show folder -> paths inside the OLD show folder
    for e in eps:
        if e["season"] < 0:  # uncategorized: nothing to name it after
            continue
        p = Path(e["path"])
        target_dir = p.parent
        if s.get("tv_rename_season_folder_enabled"):
            if e["season"] == 0 and s.get("tv_special_season_name", True):
                sf = "Specials"
            else:
                sf = render(s["tv_rename_season_folder"], dict(vals_base, seasonNr=e["season"],
                                                                seasonNr2=f"{e['season']:02d}"), s)
            target_dir = show_dir / sf if sf else show_dir
        stem = _episode_name(s, sh, e, vals_base) if s.get("episode_rename_file_enabled", True) else p.stem
        if not stem:
            continue
        if (target_dir / (stem + p.suffix)) != p:
            ops.append((str(p), str(target_dir / (stem + p.suffix))))
            for n in _sidecars(p.parent, p.stem, p.name):
                ops.append((str(p.parent / n), str(target_dir / (stem + n[len(p.stem):]))))
    dir_op = (str(show_dir), str(new_show)) if new_show != show_dir else None
    err = _check(ops)
    if not err and dir_op and os.path.exists(dir_op[1]) and os.path.normcase(dir_op[0]) != os.path.normcase(dir_op[1]):
        err = f"目標資料夾已存在: {dir_op[1]}"

    def shown(x: str) -> str:  # express paths in the final show folder
        return str(new_show / Path(x).relative_to(show_dir)) if dir_op else x
    return {"ops": [(a, shown(b)) for a, b in ops], "file_ops": ops, "dir_op": dir_op, "error": err}


# kept for the old endpoint / tests
def preview_episodes(sh: dict, eps: list[dict]) -> dict:
    return preview_show(sh, eps)


def apply_show(db: DB, sh: dict, eps: list[dict], log: list | None = None) -> dict:
    p = preview_show(sh, eps)
    if p["error"]:
        return p
    done = []
    old_dirs = set()
    for a, b in p["file_ops"]:
        Path(b).parent.mkdir(parents=True, exist_ok=True)
        os.rename(a, b)
        done.append((a, b))
        old_dirs.add(Path(a).parent)
    for d in sorted(old_dirs, key=lambda x: -len(str(x))):
        _remove_empty_parents(d, sh["dir"], include_stop=False)
    if p["dir_op"]:
        Path(p["dir_op"][1]).parent.mkdir(parents=True, exist_ok=True)
        os.rename(*p["dir_op"])
        done.append(tuple(p["dir_op"]))
        newd = p["dir_op"][1]
        db.update("shows", sh["id"], {"dir": newd})
        for e in db.query("SELECT id, path FROM episodes WHERE show_id=?", (sh["id"],)):
            db.update("episodes", e["id"], {"path": newd + e["path"][len(sh["dir"]):]})
        _remove_empty_parents(Path(p["dir_op"][0]).parent, sh["datasource"])
    fo = {a: b for a, b in p["file_ops"]}
    if not p["dir_op"]:
        for e in db.query("SELECT id, path FROM episodes WHERE show_id=?", (sh["id"],)):
            if e["path"] in fo:
                db.update("episodes", e["id"], {"path": fo[e["path"]]})
    scanner.rescan_show(db, sh["id"])
    if log is not None:
        log.append({"kind": "shows", "id": sh["id"], "ops": done})
    return p


def apply_episodes(db: DB, sh: dict, eps: list[dict]) -> dict:
    return apply_show(db, sh, eps)


def _remove_empty_parents(d: Path, stop: str, include_stop: bool = False) -> None:
    """Remove now-empty folders upwards (TMM removeEmptySubfolders), never the data source / show root."""
    stop_p = Path(stop)
    while d != stop_p and str(d).startswith(str(stop_p)) and d.is_dir():
        try:
            if any(d.iterdir()):
                return
            d.rmdir()
        except OSError:
            return
        d = d.parent


# ---------------------------------------------------------------- history / undo
def save_history(entries: list[dict]) -> None:
    if not entries:
        return
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps({"time": time.time(), "entries": entries}, ensure_ascii=False), encoding="utf-8")


def load_history() -> dict | None:
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def undo(db: DB) -> dict:
    """Reverse the last rename batch (TMM 「復原上次改名」)."""
    h = load_history()
    if not h:
        return {"error": "沒有可以復原的改名"}
    errors, n = [], 0
    for ent in reversed(h["entries"]):
        for a, b in reversed(ent["ops"]):
            try:
                if os.path.exists(b) and not os.path.exists(a):
                    Path(a).parent.mkdir(parents=True, exist_ok=True)
                    os.rename(b, a)
                    n += 1
            except OSError as e:
                errors.append(f"{b}: {e}")
        for a, b in ent["ops"]:  # season folders the rename had created and that are empty again
            d = Path(b).parent
            try:
                if d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass
        table = ent["kind"]
        row = db.one(f"SELECT * FROM {table} WHERE id=?", (ent["id"],))
        if not row:
            continue
        dir_ops = [(a, b) for a, b in ent["ops"] if os.path.isdir(a)]
        if table == "movies":
            newdir = next((a for a, b in dir_ops if b == row["dir"]), row["dir"])
            name_rev = {Path(b).name: a for a, b in ent["ops"] if (a, b) not in dir_ops}

            def back(x: str) -> str:
                return str(Path(newdir) / Path(name_rev.get(Path(x).name, x)).name)
            db.update("movies", row["id"], {"dir": newdir, "path": back(row["path"]),
                                            "parts": [back(x) for x in (row.get("parts") or [row["path"]])]})
            scanner.rescan_movie(db, row["id"])
        else:
            for a, b in dir_ops:
                if row["dir"] == b:
                    db.update("shows", row["id"], {"dir": a})
                    for e in db.query("SELECT id, path FROM episodes WHERE show_id=?", (row["id"],)):
                        db.update("episodes", e["id"], {"path": a + e["path"][len(b):]})
            rev = {b: a for a, b in ent["ops"]}
            for e in db.query("SELECT id, path FROM episodes WHERE show_id=?", (row["id"],)):
                if e["path"] in rev:
                    db.update("episodes", e["id"], {"path": rev[e["path"]]})
            scanner.rescan_show(db, row["id"])
    HISTORY.unlink(missing_ok=True)
    return {"restored": n, "errors": errors}
