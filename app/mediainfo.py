"""Media information (TMM 「更新媒體資訊」): resolution, codecs, audio / subtitle languages, duration via libmediainfo.
Results are cached per file (key = size + mtime) so only new or changed files are read again."""
from __future__ import annotations

import os

from .db import DB
from .tasks import Task


def video_format(w: int, h: int) -> str:
    """TMM MediaFileHelper.getVideoFormat buckets (by width or height, whichever says more)."""
    if not w or not h:
        return ""
    for name, mw, mh in (("4320p", 7680, 4320), ("2160p", 3840, 2160), ("1440p", 2560, 1440), ("1080p", 1920, 1080),
                         ("720p", 1280, 720), ("576p", 1024, 576), ("540p", 960, 540), ("480p", 720, 480)):
        if w >= mw * 0.9 or h >= mh * 0.9:
            return name
    return "SD"


def audio_codec(fmt: str, prof: str, comm: str) -> str:
    fmt, txt = (fmt or "").upper(), f"{prof} {comm}".upper()
    if "MLP" in fmt or "TRUEHD" in fmt:
        return "TrueHD/Atmos" if "ATMOS" in txt else "TrueHD"
    if fmt == "DTS":
        if "DTS:X" in txt or "XLL X" in txt:
            return "DTS-X"
        if "MA" in txt.split() or "MASTER AUDIO" in txt or "XLL" in txt:
            return "DTSHD-MA"
        if "HRA" in txt or "HIGH RESOLUTION" in txt:
            return "DTSHD-HRA"
        return "DTS"
    if fmt == "E-AC-3":
        return "EAC3/Atmos" if "ATMOS" in txt else "EAC3"
    if fmt == "AC-3":
        return "AC3"
    return fmt.replace("-", "")


def probe(path: str) -> dict:
    try:
        from pymediainfo import MediaInfo  # type: ignore
        mi = MediaInfo.parse(path)
    except Exception as e:  # noqa: BLE001 - lib missing / unreadable file
        return {"error": str(e)[:200]}
    g = next((t for t in mi.tracks if t.track_type == "General"), None)
    vs = [t for t in mi.tracks if t.track_type == "Video"]
    aus = [t for t in mi.tracks if t.track_type == "Audio"]
    ts = [t for t in mi.tracks if t.track_type == "Text"]
    out: dict = {}
    if vs:
        v = vs[0]
        w, h = int(v.width or 0), int(v.height or 0)
        out.update({"w": w, "h": h, "res": video_format(w, h), "vcodec": (v.format or "").replace("-", ""),
                    "hdr": (v.hdr_format_commercial or v.hdr_format or "")[:40] or None,
                    "bitdepth": v.bit_depth, "fps": v.frame_rate})
    if aus:
        a = aus[0]
        out.update({"acodec": audio_codec(a.format, a.format_profile or "", a.commercial_name or ""),
                    "ach": a.channel_s, "alangs": [x.language or "" for x in aus]})
    out["slangs"] = [t.language or "" for t in ts]
    if g:
        dur = g.duration or (vs[0].duration if vs else None)
        out.update({"container": (g.format or "").lower(), "minutes": round(float(dur) / 60000) if dur else None,
                    "bitrate": round(int(g.overall_bit_rate) / 1000) if g.overall_bit_rate else None})
    return out


def _key(path: str) -> str | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return f"{st.st_size}:{int(st.st_mtime)}"


def update(db: DB, task: Task, kind: str = "all", ids: list[int] | None = None, force: bool = False) -> dict:
    """Read media info for movies and/or episodes whose file is new or changed (force: all of them)."""
    jobs: list[tuple[str, int, str, str | None]] = []
    if kind in ("all", "movies"):
        q = "SELECT id, path, mi_key FROM movies WHERE disc=0"
        rows = db.query(q + (f" AND id IN ({','.join('?' * len(ids))})" if ids else ""), tuple(ids or ()))
        jobs += [("movies", r["id"], r["path"], r["mi_key"]) for r in rows]
    if kind in ("all", "shows"):
        q = "SELECT id, path, mi_key FROM episodes"
        rows = db.query(q + (f" WHERE show_id IN ({','.join('?' * len(ids))})" if ids else ""), tuple(ids or ()))
        jobs += [("episodes", r["id"], r["path"], r["mi_key"]) for r in rows]
    todo = [(t, i, p, k) for t, i, p, k in jobs if force or _key(p) != k]
    task.total = len(todo)
    done = 0
    for t, i, p, _k in todo:
        if task.cancelled:
            break
        task.message = os.path.basename(p)
        info = probe(p)
        db.update(t, i, {"mi": info, "mi_key": _key(p)})
        done += 1
        task.done = done
    return {"read": done, "unchanged": len(jobs) - len(todo)}
