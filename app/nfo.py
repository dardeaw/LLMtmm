"""Kodi-style NFO read/write, compatible with files written by tinyMediaManager."""
from __future__ import annotations

import datetime as _dt
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOTS = ("movie", "tvshow", "episodedetails")


def _parse(path: Path) -> ET.Element | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for root in ROOTS:
        m = re.search(rf"<{root}[\s>].*?</{root}>", text, re.S)
        if m:
            try:
                return ET.fromstring(m.group(0))
            except ET.ParseError:
                return None
    return None


def _t(el: ET.Element, tag: str) -> str:
    x = el.find(tag)
    return (x.text or "").strip() if x is not None and x.text else ""


def _int(v: str) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def read(path: Path) -> dict | None:
    """Read movie / tvshow / episode NFO into a flat dict; None if not parseable."""
    el = _parse(path)
    if el is None:
        return None
    ids = {}
    for u in el.findall("uniqueid"):
        if u.text:
            ids[(u.get("type") or "").lower()] = u.text.strip()
    if "tmdb" not in ids and _t(el, "tmdbid"):
        ids["tmdb"] = _t(el, "tmdbid")
    imdb = ids.get("imdb") or (_t(el, "id") if _t(el, "id").startswith("tt") else "")
    rating = None
    for r in el.findall("ratings/rating"):
        if r.get("default") == "true" or rating is None:
            rating = _t(r, "value") or rating
    if rating is None and _t(el, "rating"):
        rating = _t(el, "rating")
    year = _int(_t(el, "year")) or _int((_t(el, "premiered") or _t(el, "aired"))[:4])
    d = {
        "kind": el.tag,
        "title": _t(el, "title"),
        "original_title": _t(el, "originaltitle"),
        "year": year,
        "plot": _t(el, "plot"),
        "tagline": _t(el, "tagline"),
        "runtime": _int(_t(el, "runtime")),
        "mpaa": _t(el, "mpaa"),
        "premiered": _t(el, "premiered") or _t(el, "aired"),
        "rating": float(rating) if rating else None,
        "genres": [g.text.strip() for g in el.findall("genre") if g.text],
        "tmdb_id": _int(ids.get("tmdb", "")),
        "imdb_id": imdb or None,
        "tvdb_id": _int(ids.get("tvdb", "")),
        "edition": edition_label(_t(el, "edition")),
        "season": _int(_t(el, "season")),
        "episode": _int(_t(el, "episode")),
        "showtitle": _t(el, "showtitle"),
        # movie-library file scraped as a TV special: <uniqueid type="tmdbtv"> + <season>0 + <episode>
        "special": (f"{ids['tmdbtv']}/S{_int(_t(el, 'season')) or 0:02d}E{_int(_t(el, 'episode')) or 0:02d}"
                    if ids.get("tmdbtv") else None),
        "sorttitle": _t(el, "sorttitle"),
        # per-season title / plot kept in tvshow.nfo: <namedseason number="1">…</namedseason>, <seasonplot season="1">
        "season_names": {int(e.get("number")): (e.text or "").strip() for e in el.findall("namedseason")
                         if (e.get("number") or "").lstrip("-").isdigit() and (e.text or "").strip()},
        "season_plots": {int(e.get("season")): (e.text or "").strip() for e in el.findall("seasonplot")
                         if (e.get("season") or "").lstrip("-").isdigit() and (e.text or "").strip()},
        "votes": _int(_t(el, "votes")) or next((_int(_t(r, "votes")) for r in el.findall("ratings/rating")
                                                 if r.get("default") == "true"), None),
        "userrating": _int(_t(el, "userrating")),
        "studios": _all(el, "studio"), "countries": _all(el, "country"), "tags": _all(el, "tag"),
        "directors": _all(el, "director"), "writers": _all(el, "credits"),
        "actors": [{"name": _t(a, "name"), "role": _t(a, "role"), "thumb": _t(a, "thumb")}
                   for a in el.findall("actor") if _t(a, "name")],
        "collection": _t(el, "set/name") or _t(el, "set"),
        "collection_id": _int(_t(el, "set/tmdbcolid") or ids.get("tmdbset", "")),
        "watched": 1 if _t(el, "watched").lower() == "true" or (_int(_t(el, "playcount")) or 0) > 0 else 0,
        "locked": 1 if _t(el, "lockdata").lower() == "true" else 0,
        "dateadded": _t(el, "dateadded"),
        "aired_status": _t(el, "status"),
        "trailer": _t(el, "trailer"),
        "episode_count": len(el.findall("episode")),
    }
    return d


_EDITION_NAMES = {"NONE": "", "DIRECTORS_CUT": "Director's Cut", "EXTENDED_EDITION": "Extended Edition",
                  "THEATRICAL_EDITION": "Theatrical Edition", "UNRATED": "Unrated", "UNCUT": "Uncut",
                  "IMAX": "IMAX", "REMASTERED": "Remastered", "COLLECTORS_EDITION": "Collectors Edition",
                  "ULTIMATE_EDITION": "Ultimate Edition", "SPECIAL_EDITION": "Special Edition",
                  "CRITERION_COLLECTION": "Criterion Collection", "FINAL_CUT": "Final Cut"}


def edition_label(v: str) -> str:
    """TMM writes the edition's enum name (NONE / DIRECTORS_CUT …) -> readable label, NONE -> ''."""
    v = (v or "").strip()
    if v in _EDITION_NAMES:
        return _EDITION_NAMES[v]
    if re.fullmatch(r"[A-Z0-9_]+", v):
        return v.replace("_", " ").title()
    return v


def _all(el: ET.Element, tag: str) -> list[str]:
    return [x.text.strip() for x in el.findall(tag) if x.text and x.text.strip()]


def read_all_episodes(path: Path) -> list[dict]:
    """A multi-episode NFO holds several <episodedetails> blocks (one per episode in the file)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for m in re.finditer(r"<episodedetails[\s>].*?</episodedetails>", text, re.S):
        try:
            el = ET.fromstring(m.group(0))
        except ET.ParseError:
            continue
        out.append({"title": _t(el, "title"), "season": _int(_t(el, "season")), "episode": _int(_t(el, "episode")),
                    "plot": _t(el, "plot"), "aired": _t(el, "aired")})
    return out


# ---------------------------------------------------------------- writing
def _sub(parent: ET.Element, tag: str, text=None, **attrs) -> ET.Element:
    e = ET.SubElement(parent, tag, {k: str(v) for k, v in attrs.items()})
    if text is not None and text != "":
        e.text = str(text)
    return e


def _common(root: ET.Element, m: dict) -> None:
    _sub(root, "title", m.get("title"))
    _sub(root, "originaltitle", m.get("original_title"))
    if m.get("year"):
        _sub(root, "year", m["year"])
    if m.get("rating") is not None:
        ratings = _sub(root, "ratings")
        r = _sub(ratings, "rating", default="true", max="10", name="themoviedb")
        _sub(r, "value", m["rating"])
        _sub(r, "votes", m.get("votes", 0))
    _sub(root, "plot", m.get("plot"))
    if m.get("outline"):
        _sub(root, "outline", m["outline"])
    _sub(root, "tagline", m.get("tagline"))
    if m.get("runtime"):
        _sub(root, "runtime", m["runtime"])
    urls = dict(m.get("art_urls") or {})
    if m.get("poster_url"):
        urls.setdefault("poster", m["poster_url"])
    for kind in ("poster", "banner", "clearart", "clearlogo", "discart", "landscape", "keyart", "characterart"):
        if urls.get(kind):
            _sub(root, "thumb", urls[kind], aspect=kind)
    for sn, kind, url in m.get("season_urls") or []:
        _sub(root, "thumb", url, aspect=kind, type="season", season=sn)
    if m.get("fanart_url"):
        fa = _sub(root, "fanart")
        _sub(fa, "thumb", m["fanart_url"])
    if m.get("mpaa"):
        _sub(root, "mpaa", m["mpaa"])
        _sub(root, "certification", m["mpaa"])
    if m.get("imdb_id") and root.tag == "movie":
        _sub(root, "id", m["imdb_id"])
    if m.get("tmdb_id"):
        _sub(root, "uniqueid", m["tmdb_id"], default="true", type="tmdb")
    if m.get("imdb_id"):
        _sub(root, "uniqueid", m["imdb_id"], default="false", type="imdb")
    if m.get("tvdb_id"):
        _sub(root, "uniqueid", m["tvdb_id"], default="false", type="tvdb")
    for g in m.get("genres") or []:
        _sub(root, "genre", g)
    for c in m.get("countries") or []:
        _sub(root, "country", c)
    for s in m.get("studios") or []:
        _sub(root, "studio", s)
    for d in m.get("directors") or []:
        _sub(root, "director", d)
    for w in m.get("writers") or []:
        _sub(root, "credits", w)
    if m.get("premiered"):
        _sub(root, "premiered", m["premiered"])
    for i, a in enumerate(m.get("actors") or []):
        ae = _sub(root, "actor")
        _sub(ae, "name", a.get("name"))
        _sub(ae, "role", a.get("role"))
        _sub(ae, "order", i)
        if a.get("thumb"):
            _sub(ae, "thumb", a["thumb"])
        if a.get("tmdb_id"):
            _sub(ae, "tmdbid", a["tmdb_id"])


# Tags tmm-web produces itself. Everything else already in an NFO (tags, watched/playcount, userrating, lockdata,
# fileinfo, trailer, sorttitle, outline, top250 …) is carried over on re-scrape instead of being lost.
MANAGED = {"title", "originaltitle", "year", "ratings", "rating", "votes", "plot", "tagline", "runtime", "thumb",
           "fanart", "mpaa", "certification", "uniqueid", "id", "tmdbid", "imdbid", "tvdbid", "genre", "country",
           "studio", "director", "credits", "premiered", "releasedate", "aired", "actor", "edition", "set",
           "dateadded", "showtitle", "season", "episode", "status", "namedseason", "displayseason",
           "displayepisode", "outline", "episodeguide", "seasonplot", "trailer"}


def _carry_over(root: ET.Element, path: Path) -> None:
    """Append the elements of an existing NFO that we don't manage; keep its original dateadded."""
    old = _parse(path) if path.is_file() else None
    if old is None or old.tag != root.tag:
        return
    da = old.find("dateadded")
    if da is not None and da.text:
        cur = root.find("dateadded")
        if cur is not None:
            cur.text = da.text
    written = {e.tag for e in root}
    for el in old:
        if el.tag not in MANAGED and el.tag not in written:
            root.append(el)


def patch(path: Path, changes: dict) -> None:
    """Change single text fields of an existing NFO in place (manual edits) — every other tag stays as it was.
    changes: {nfo tag: value}; value None/"" removes the tag; lists replace all tags of that name."""
    el = _parse(path)
    if el is None:
        return
    for tag, val in changes.items():
        if tag == "set":  # <set><name>…</name><overview>…</overview></set> + <uniqueid type="tmdbset">
            # val: movie set name, or {"name", "overview", "tmdb_id"}; None/"" takes the movie out of its set
            olds = el.findall("set")
            old_ov = next((o.findtext("overview") for o in olds if o.findtext("overview")), None)
            for o in olds:
                el.remove(o)
            name = val.get("name") if isinstance(val, dict) else val
            if isinstance(val, dict) or not name:  # a plain rename (movie edit dialog) keeps the TMDB collection id
                for u in [u for u in el.findall("uniqueid") if (u.get("type") or "").lower() == "tmdbset"]:
                    el.remove(u)
            if name:
                ov = val.get("overview") if isinstance(val, dict) and "overview" in val else old_ov
                tid = val.get("tmdb_id") if isinstance(val, dict) else None
                s = ET.SubElement(el, "set")
                ET.SubElement(s, "name").text = str(name)
                if ov:
                    ET.SubElement(s, "overview").text = str(ov)
                if tid:
                    ET.SubElement(el, "uniqueid", {"type": "tmdbset", "default": "false"}).text = str(tid)
            continue
        if tag.startswith(("namedseason:", "seasonplot:")):  # per-season title / plot in tvshow.nfo
            name, sn = tag.split(":", 1)
            attr = "number" if name == "namedseason" else "season"
            for o in [x for x in el.findall(name) if x.get(attr) == sn]:
                el.remove(o)
            if val:
                e = ET.SubElement(el, name, {attr: sn})
                e.text = str(val)
            continue
        if tag == "rating":  # <ratings><rating default="true"><value>: change the default rating, create the block if missing
            rs = el.find("ratings")
            if val in (None, ""):
                if rs is not None:
                    el.remove(rs)
                continue
            if rs is None:
                rs = ET.SubElement(el, "ratings")
            r = next((x for x in rs.findall("rating") if x.get("default") == "true"), None)
            if r is None:
                r = rs.find("rating")
            if r is None:
                r = ET.SubElement(rs, "rating", {"default": "true", "max": "10", "name": "themoviedb"})
            v = r.find("value")
            if v is None:
                v = ET.SubElement(r, "value")
            v.text = str(val)
            continue
        if tag.startswith("uniqueid:"):  # uniqueid:tmdb / uniqueid:imdb
            typ = tag.split(":", 1)[1]
            for o in [u for u in el.findall("uniqueid") if (u.get("type") or "").lower() == typ]:
                el.remove(o)
            if val:
                u = ET.SubElement(el, "uniqueid", {"type": typ, "default": "true" if typ == "tmdb" else "false"})
                u.text = str(val)
            continue
        olds = el.findall(tag)
        pos = list(el).index(olds[0]) if olds else len(el)
        for o in olds:
            el.remove(o)
        vals = val if isinstance(val, list) else [val]
        for i, v in enumerate(x for x in vals if x not in (None, "")):
            e = ET.Element(tag)
            e.text = str(v)
            el.insert(pos + i, e)
    _write(el, path, keep=False)


def _write(root: ET.Element, path: Path, keep: bool = True) -> None:
    if keep:
        _carry_over(root, path)
    ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode")
    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f"<!--created on {now} by tmm-web for KODI-->\n{body}\n")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_movie(path: Path, m: dict) -> None:
    root = ET.Element("movie")
    _common(root, m)
    if m.get("special") or m.get("special_tv_id"):  # a TV special kept in the movie library (see scrape.scrape_special / ai_write.scrape_special_ai draft path)
        if m.get("special_tv_id"):
            _sub(root, "uniqueid", m["special_tv_id"], default="true", type="tmdbtv")
        _sub(root, "showtitle", m.get("showtitle"))
        _sub(root, "season", m.get("season", 0))
        _sub(root, "episode", m.get("episode"))
    if m.get("edition"):
        _sub(root, "edition", m["edition"])
    if m.get("collection"):
        s = _sub(root, "set")
        _sub(s, "name", m["collection"])
        _sub(s, "overview", m.get("collection_overview"))
        if m.get("collection_id"):
            _sub(root, "uniqueid", m["collection_id"], default="false", type="tmdbset")
    for t in m.get("tags") or []:
        _sub(root, "tag", t)
    if m.get("trailer"):
        _sub(root, "trailer", m["trailer"])
    _sub(root, "dateadded", _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    _write(root, path)


def write_collection(path: Path, m: dict) -> None:
    """Movie set NFO, Kodi/TMM style: <collection> with title, sorttitle, plot, artwork URLs and the TMDB id."""
    root = ET.Element("collection")
    _sub(root, "title", m.get("title"))
    _sub(root, "sorttitle", m.get("sorttitle") or m.get("title"))
    _sub(root, "plot", m.get("plot"))
    for kind, url in (m.get("art_urls") or {}).items():
        if url and kind != "fanart":
            _sub(root, "thumb", url, aspect=kind)
    if (m.get("art_urls") or {}).get("fanart"):
        _sub(_sub(root, "fanart"), "thumb", m["art_urls"]["fanart"])
    if m.get("tmdb_id"):
        _sub(root, "uniqueid", m["tmdb_id"], default="true", type="tmdbSet")
    _sub(root, "dateadded", _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    _write(root, path)


def write_tvshow(path: Path, m: dict) -> None:
    root = ET.Element("tvshow")
    _common(root, m)
    if m.get("status"):
        _sub(root, "status", m["status"])
    for t in m.get("tags") or []:
        _sub(root, "tag", t)
    if m.get("trailer"):
        _sub(root, "trailer", m["trailer"])
    for sn, name in sorted((m.get("season_names") or {}).items()):
        _sub(root, "namedseason", name, number=sn)
    for sn, plot in sorted((m.get("season_plots") or {}).items()):
        _sub(root, "seasonplot", plot, season=sn)
    ids = {k: str(m[f"{k}_id"]) for k in ("tmdb", "imdb", "tvdb") if m.get(f"{k}_id")}
    if ids:  # Kodi v20 "new style" episode guide (nfoWriteNewEpisodeguideStyle)
        import json as _json
        _sub(root, "episodeguide", _json.dumps(ids, separators=(",", ":")))
    _sub(root, "dateadded", _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    _write(root, path)


def write_episodes(path: Path, ms: list[dict]) -> None:
    """One file holding several episodes (S01E01E02): one <episodedetails> block per episode, like TMM/Kodi."""
    if len(ms) == 1:
        return write_episode(path, ms[0])
    blocks = []
    for m in ms:
        root = _episode_el(m)
        ET.indent(root, space="  ")
        blocks.append(ET.tostring(root, encoding="unicode"))
    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f"<!--created on {now} by tmm-web for KODI-->\n" + "\n".join(blocks) + "\n")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_episode(path: Path, m: dict) -> None:
    _write(_episode_el(m), path)


def _episode_el(m: dict) -> ET.Element:
    root = ET.Element("episodedetails")
    _sub(root, "title", m.get("title"))
    _sub(root, "showtitle", m.get("showtitle"))
    _sub(root, "season", m.get("season"))
    _sub(root, "episode", m.get("episode"))
    if m.get("rating") is not None:
        ratings = _sub(root, "ratings")
        r = _sub(ratings, "rating", default="true", max="10", name="themoviedb")
        _sub(r, "value", m["rating"])
        _sub(r, "votes", m.get("votes", 0))
    _sub(root, "plot", m.get("plot"))
    if m.get("runtime"):
        _sub(root, "runtime", m["runtime"])
    if m.get("thumb_url"):
        _sub(root, "thumb", m["thumb_url"])
    if m.get("tmdb_id"):
        _sub(root, "uniqueid", m["tmdb_id"], default="true", type="tmdb")
    if m.get("aired"):
        _sub(root, "aired", m["aired"])
    for d in m.get("directors") or []:
        _sub(root, "director", d)
    for w in m.get("writers") or []:
        _sub(root, "credits", w)
    for a in m.get("actors") or []:
        ae = _sub(root, "actor")
        _sub(ae, "name", a.get("name"))
        _sub(ae, "role", a.get("role"))
        if a.get("thumb"):
            _sub(ae, "thumb", a["thumb"])
    _sub(root, "dateadded", _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    return root
