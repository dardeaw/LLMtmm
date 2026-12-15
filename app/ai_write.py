"""Write an AI-scrape draft to NFO + artwork (see ai_scrape.py for the crawl side).

Movies -> write_movie; TV -> write_tvshow ONLY (episodes untouched, season/episode
numbers stay the filename-parsed values in the DB). No TMDB ids are ever written.

Special mode (mode="special", movie-library file = one episode of a parent
show's season 0): the write resolves the episode against TMDB first --
  * TMDB has it  -> scrape.scrape_special (show/episode from TMDB, S00 poster
    + episode still), DB special="{tv_id}/S00E{ep:02d}".
  * TMDB lacks it -> the crawler draft's own titles/plot/art, written as a
    <movie> NFO carrying showtitle + (when the parent show resolved on TMDB)
    special_tv_id/season 0/episode; DB special="待確認/S00E{ep:02d}" (or the
    tmdb form when resolved). Nothing is invented: unresolvable = draft only.
"""
from __future__ import annotations

import asyncio
import time

import re

from . import config, nfo, scanner, scrape
from .ai_scrape import validate_draft, validate_special
from .db import DB
from .tmdb import Tmdb, TmdbError

ART_FIELDS = ("poster", "fanart", "clearlogo")


async def scrape_ai(db: DB, kind: str, rid: int, draft: dict, opts: dict | None = None) -> str:
    """Validate (again -- never trust the frontend) -> download chosen art -> write NFO -> rescan."""
    row = db.one(f"SELECT * FROM {kind} WHERE id=?", (rid,))
    if not row:
        return "missing"
    if row.get("locked"):
        db.update(kind, rid, {"message": "已鎖定，不會刮削（先解除鎖定）"})
        return "locked"
    opts = opts or {}
    # sources_seen: the write call re-validates rating against rating_source presence only;
    # the draft endpoint already checked the source was actually fetched this round.
    meta_pack, _w = validate_draft(draft, kind, {draft.get("rating_source") or ""} if draft.get("rating_source") else set(), row) \
        if draft.get("rating_source") else validate_draft(draft, kind, set(), row)
    meta = dict(meta_pack["meta"])
    o = scrape.options("movie" if kind == "movies" else "show", opts)
    if kind == "movies":
        files = scanner.movie_files(row)
        nfo_path = files["nfo"]
        art_base = lambda k: scrape.movie_art_base(row, k)  # noqa: E731
        write_fn = nfo.write_movie
    else:
        files = scanner.show_files(row["dir"])
        nfo_path = files["nfo"]
        art_base = lambda k: scrape.show_art_base(row["dir"], k)  # noqa: E731
        write_fn = nfo.write_tvshow
    old = scrape._read_old(nfo_path)
    meta.pop("rating_source", None)
    if meta.get("rating") is None:
        meta.pop("rating", None)  # _merge restores old value only when rating not selected
    scrape._merge(meta, old, o["fields"], o["overwrite"])
    if config.get().get("create_outline") and meta.get("plot"):
        meta["outline"] = meta["plot"]
    # artwork URLs (validated draft art + URLs the user pasted in preview)
    art_in = draft.get("art") or {}
    art_urls = {k: art_in[k] for k in ART_FIELDS if art_in.get(k) and k in o["art"]}
    meta["art_urls"] = art_urls
    meta["poster_url"] = art_urls.get("poster")
    meta["fanart_url"] = art_urls.get("fanart")
    await asyncio.to_thread(write_fn, nfo_path, meta)
    tm = Tmdb(config.get().get("tmdb_key") or "unused", config.get()["language"])
    try:
        saved = await asyncio.gather(*(scrape.save_art(tm, v, art_base(k), o["overwrite"])
                                       for k, v in art_urls.items()), return_exceptions=True) if art_urls else []
    finally:
        await tm.close()
    db.update(kind, rid, {"nfo": str(nfo_path), "status": "scraped",
                          "message": "AI 刮削（爬網草稿，無 TMDB 編號）",
                          **({"art_v": int(time.time())} if art_urls.get("poster") else {})})
    (scanner.rescan_movie if kind == "movies" else scanner.rescan_show)(db, rid)
    bad = [str(x) for x in saved if isinstance(x, Exception)]
    if bad:
        db.update(kind, rid, {"message": "AI 刮削完成，部分圖片下載失敗：" + bad[0][:120]})
    return "scraped"


def _norm_title(s: str) -> str:
    # Keep CJK too: [^a-z0-9] alone would erase Chinese/Japanese titles entirely
    # (「被封印的狂亂之劍」-> ""), making exact/fuzzy matching impossible.
    return re.sub(r"[^\w]+", "", (s or "").lower(), flags=re.UNICODE)


async def _resolve_special_on_tmdb(tm, show_title: str, show_orig: str, ep_title: str, ep_orig: str, hint) -> tuple[int | None, int | None, str]:
    """Find (tv_id, episode_no, how) on TMDB season 0, or (None, None, why).

    Order: hint number exists in S00 -> exact normalized episode-title match ->
    unique fuzzy containment. Ambiguity always degrades to draft-only.
    """
    q = (show_orig or show_title or "").strip()
    if not q:
        return None, None, "no show title to search"
    try:
        hits = await tm.search("tv", q, None)
    except TmdbError as e:
        return None, None, f"TMDB search failed: {e}"
    show = None
    for h in hits[:5]:
        # Tmdb.search candidates are normalized: title/original_title (not name/original_name)
        if _norm_title(h.get("title") or h.get("name") or "") in (_norm_title(show_title), _norm_title(show_orig)) or \
           _norm_title(h.get("original_title") or h.get("original_name") or "") in (_norm_title(show_title), _norm_title(show_orig)):
            show = h
            break
    if show is None and hits:
        show = hits[0]  # best-scored candidate; S00 existence check below still gates
    if show is None:
        return None, None, "TMDB 找不到母劇"
    tv_id = show["tmdb_id"]
    try:
        s0 = await tm.season(tv_id, 0, language="en-US")
    except TmdbError as e:
        return tv_id, None, f"TMDB 第 0 季讀取失敗：{e}"
    eps = s0.get("episodes") or []
    # zh-TW S00 names are often generic (「第 N 集」) -- also pull ja/en names so
    # the model's original-language episode title can match.
    alt_titles: dict[int, set[str]] = {}
    for lang in ("ja-JP",):
        try:
            alt = await tm.season(tv_id, 0, language=lang)
            for e in alt.get("episodes") or []:
                alt_titles.setdefault(int(e.get("episode_number")), set()).add(_norm_title(e.get("name") or ""))
        except TmdbError:
            pass
    if hint:
        if any(e.get("episode_number") == hint for e in eps):
            return tv_id, int(hint), "hint 存在於第 0 季清單"
    want = {_norm_title(ep_title), _norm_title(ep_orig)} - {""}
    def _names(e):
        out = {_norm_title(e.get("name") or "")}
        out |= alt_titles.get(int(e.get("episode_number")), set())
        return out - {""}
    exact = [e for e in eps if _names(e) & want]
    if len(exact) == 1:
        return tv_id, int(exact[0]["episode_number"]), "集名完全一致"
    fuzzy = [e for e in eps if want and any(w and any(w in n or n in w for n in _names(e)) for w in want)]
    if len(fuzzy) == 1:
        return tv_id, int(fuzzy[0]["episode_number"]), "集名近似唯一命中"
    # Keyword-overlap fallback (translated titles rarely match literally:
    # 「被封印的狂亂之劍」vs TMDB "The Sealed Sword Frenzy" share no tokens).
    def _toks(s: str) -> set[str]:
        return {t for t in re.split(r"[^a-z0-9]+", (s or "").lower()) if len(t) >= 3}
    want_toks = _toks(ep_title) | _toks(ep_orig)
    scored = []
    for e in eps:
        toks: set[str] = set()
        for n_name in _names(e):
            toks |= _toks(n_name)
        inter = len(want_toks & toks)
        if inter:
            scored.append((inter, e))
    if scored:
        scored.sort(key=lambda x: -x[0])
        if len(scored) == 1 or scored[0][0] > scored[1][0]:
            return tv_id, int(scored[0][1]["episode_number"]), "集名關鍵字重合唯一命中"
    # CJK character-bigram similarity: translated titles often share kanji
    # bigrams even when wording differs (「封印されし狂乱の剣」vs
    # 「封印された剣フレンジー」share 封印/剣). Unique best above threshold wins.
    def _bigrams(s: str) -> set[str]:
        s = _norm_title(s)
        return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) >= 2 else ({s} if s else set())
    want_bg = _bigrams(ep_title) | _bigrams(ep_orig)
    best: list[tuple[float, object]] = []
    for e in eps:
        # Score per candidate name (not union): the EN name inflates the
        # denominator and hides a real CJK overlap (0.075 vs ja-only 0.14).
        sim = 0.0
        for n_name in _names(e):
            cand_bg = _bigrams(n_name)
            if not cand_bg or not want_bg:
                continue
            sim = max(sim, len(want_bg & cand_bg) / max(1, min(len(want_bg), len(cand_bg))))
        best.append((sim, e))
    if best:
        best.sort(key=lambda x: -x[0])
        # Overlap-coefficient floor: translated CJK titles often share only
        # 2-4 kanji bigrams (封印されし狂乱の剣 vs 封印された剣フレンジー).
        if best[0][0] >= 0.20 and (len(best) == 1 or best[0][0] > best[1][0] + 0.05):
            return tv_id, int(best[0][1]["episode_number"]), f"集名 bigram 相似（{best[0][0]:.2f}）唯一命中"
    return tv_id, None, f"TMDB 第 0 季共 {len(eps)} 集，無唯一對應（hint={hint}, title={ep_title!r}）"


async def scrape_special_ai(db: DB, rid: int, draft: dict, opts: dict | None = None) -> str:
    """特別篇 AI 刮削寫入: TMDB 對齊優先 (scrape_special), 無對齊走草稿電影 NFO。

    draft shape: the special draft dict ({show_title, episode_title,
    episode_hint, meta:{...}, art:{...}, ...}) as returned by crawl_draft.
    """
    opts = opts or {}
    row = db.one("SELECT * FROM movies WHERE id=?", (rid,))
    if not row:
        return "missing"
    if row.get("locked"):
        db.update("movies", rid, {"message": "已鎖定，不會刮削（先解除鎖定）"})
        return "locked"
    sp = draft.get("special") or {}
    # The endpoint passes the full crawl output; validate from its fields.
    src = draft.get("meta") or draft.get("draft") or {}
    pack, _w = validate_special({
        "show_title": sp.get("show_title") or draft.get("show_title") or src.get("title") or "",
        "show_original_title": sp.get("show_original_title") or draft.get("show_original_title") or "",
        "episode_title": sp.get("episode_title") or draft.get("episode_title") or "",
        "episode_original_title": sp.get("episode_original_title") or draft.get("episode_original_title") or "",
        "episode_hint": sp.get("episode_hint") if sp.get("episode_hint") is not None else draft.get("episode_hint"),
        "episode_hint_basis": sp.get("episode_hint_basis") or draft.get("episode_hint_basis") or "",
        "plot": src.get("plot") or draft.get("plot") or "",
        "year": src.get("year") or draft.get("year"),
        "premiered": src.get("premiered") or draft.get("premiered"),
        "runtime": src.get("runtime") or draft.get("runtime"),
        "certification": src.get("mpaa") or draft.get("certification"),
        "genres": src.get("genres") or draft.get("genres") or [],
        "countries": src.get("countries") or [], "studios": src.get("studios") or [],
        "directors": src.get("directors") or [], "writers": src.get("writers") or [],
        "actors": src.get("actors") or [], "tags": src.get("tags") or [],
        "art": draft.get("art") or {},
        "note": draft.get("note") or "",
    })
    show_title = pack["show_title"]
    ep_title = pack["episode_title"]
    hint = pack["episode_hint"]
    s = config.get()
    tm = Tmdb(s.get("tmdb_key") or "unused", s.get("language") or "zh-TW", int(s.get("concurrency") or 4))
    try:
        tv_id, ep_no, how = await _resolve_special_on_tmdb(
            tm, show_title, pack["show_original_title"], ep_title,
            pack["episode_original_title"], hint)
        if tv_id and ep_no:
            # TMDB path: identical write to the manual 特別篇 scrape.
            r = await scrape.scrape_special(db, tm, rid, tv_id, ep_no)
            if r == "scraped":
                db.update("movies", rid, {"message": f"AI 特別篇刮削（TMDB 對齊：{how}）"})
            return r
        # Draft-only path: movie NFO carrying the special identity.
        meta = dict(pack["meta"])
        # honor fields the user edited in preview (title/plot/etc. in draft.meta)
        for k in ("title", "original_title", "tagline", "plot", "year", "premiered", "runtime",
                  "mpaa", "genres", "countries", "studios", "directors", "writers", "actors", "tags"):
            if src.get(k) not in (None, "", []):
                meta[k] = src[k]
        meta["showtitle"] = show_title
        meta["season"] = 0
        meta["episode"] = ep_no or hint
        meta["special"] = True  # nfo.write_movie gates showtitle/season/episode on this (or special_tv_id)
        if tv_id:
            meta["special_tv_id"] = tv_id
        meta["edition"] = row.get("edition") or ""
        o = scrape.options("movie", opts)
        files = scanner.movie_files(row)
        old = scrape._read_old(files["nfo"])
        scrape._merge(meta, old, o["fields"], o["overwrite"])
        # _merge may have blanked special keys (not in FIELD_KEYS) -- restore identity
        meta["showtitle"] = show_title
        meta["season"] = 0
        meta["episode"] = ep_no or hint
        meta["special"] = True
        if tv_id:
            meta["special_tv_id"] = tv_id
        if s.get("create_outline") and meta.get("plot"):
            meta["outline"] = meta["plot"]
        art_in = draft.get("art") or pack["art"]
        art_urls = {k: art_in[k] for k in ART_FIELDS if art_in.get(k) and k in o["art"]}
        meta["art_urls"] = art_urls
        meta["poster_url"] = art_urls.get("poster")
        meta["fanart_url"] = art_urls.get("fanart")
        await asyncio.to_thread(nfo.write_movie, files["nfo"], meta)
        saved = await asyncio.gather(*(scrape.save_art(tm, v, scrape.movie_art_base(row, k), o["overwrite"])
                                       for k, v in art_urls.items()), return_exceptions=True) if art_urls else []
        special_val = f"{tv_id}/S00E{meta['episode']:02d}" if (tv_id and meta.get("episode")) else \
            (f"待確認/S00E{meta['episode']:02d}" if meta.get("episode") else "待確認")
        db.update("movies", rid, {"nfo": str(files["nfo"]), "status": "scraped",
                                  "message": f"AI 特別篇刮削（草稿，未對齊 TMDB：{how}）",
                                  "special": special_val,
                                  **({"art_v": int(time.time())} if art_urls.get("poster") else {})})
        scanner.rescan_movie(db, rid)
        # rescan_movie reloads from NFO; keep the special marker/lock semantics
        db.update("movies", rid, {"special": special_val})
        bad = [str(x) for x in saved if isinstance(x, Exception)]
        if bad:
            db.update("movies", rid, {"message": "AI 特別篇完成，部分圖片下載失敗：" + bad[0][:120]})
        return "scraped"
    finally:
        await tm.close()
