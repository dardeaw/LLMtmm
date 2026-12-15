"""AI 刮削 (fallback scrape): the model crawls the web for identity/plot/images,
programs verify, the user confirms, then NFO + artwork are written.

Independence rules (by design):
- Never triggered by normal scraping / batch / auto-match. Only the explicit
  「AI 刮削」button in the chooser calls this.
- Episodes are NOT handled for regular TV (tvshow.nfo only). EXCEPTION: the
  special mode (mode="special") identifies a loose movie-library file as one
  episode of a parent show's season 0 (OVA/SP) -- see SPECIAL_SYSTEM below.
- The model never writes ids (tmdb/imdb/tvdb) or votes; ratings require a
  source URL that was actually fetched/searched this round.
- Images are verified with a vision call when the model supports it
  (poster title OCR + identity cross-check); unsupported models degrade to
  text-only blind pick, flagged in the trace.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import re
from urllib.parse import urlparse

import httpx

from . import agent, config, llm
from .scrape import _cert  # noqa: F401  (certification whitelist mirrors _cert inputs)

MAX_STEPS = 10
IMG_MAX_BYTES = 15 * 1024 * 1024
IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp")

# ------------------------------------------------------------------ prompts ----
AI_SCRAPE_SYSTEM = (
    "You are a careful media researcher. Your job: identify ONE media file from messy file/folder names "
    "(Chinese, Japanese, Korean or English, with release tags, resolutions, 'special'/'OVA' noise), "
    "find its real metadata ON THE WEB, and return a draft for human confirmation. Do NOT invent facts from memory.\n"
    "Allowed sources (use these FIRST, in this order): Wikipedia (zh/ja/en), Wikidata, the official site, "
    "Bangumi (bgm.tv) and AniList for animation, TVmaze for TV shows, fanart.tv for artwork. "
    "IMDb may be used only to cross-check identity or a rating (often blocked). Do NOT use Douban, streaming "
    "platforms, piracy sites or random blogs/forums.\n"
    "Steps:\n"
    "1. Decide what it probably is from the names and runtime. If unsure of the official title, use web_search "
    "(try the original-language title too) and fetch_page to read wiki/official pages.\n"
    "2. From the pages you actually read, extract: Traditional-Chinese title, original title, year, release/premiere "
    "date, a 2-5 sentence plot in Traditional Chinese (only what sources support; if sources are thin, describe "
    "genre/setting objectively and say so in note -- NEVER invent plot details), genres, countries, studios, "
    "directors, writers, main actors with roles, certification, runtime (movies only).\n"
    "3. Rating: fill `rating` (0-10) ONLY if a page you fetched explicitly shows a score, and put that page URL in "
    "`rating_source`. Never give a score from impression. Never output `votes`.\n"
    "4. Images: use find_images to locate a poster and a backdrop direct URL (prefer official site, Wikimedia/"
    "Wikipedia infobox, Bangumi/AniList covers, fanart.tv). Put full http(s) URLs in art.poster / art.fanart / "
    "art.clearlogo; use null when not found. Never invent URLs.\n"
    "5. Do NOT look up episodes: for TV shows, produce show-level metadata only. No episode lists, no season data.\n"
    f"Use at most {MAX_STEPS - 3} tool rounds (leave rounds for images). "
    "Finish with ONE JSON object and nothing else:\n"
    '{"type":"movie"|"tv","confidence":0.85,"title":"","original_title":"","tagline":null,'
    '"plot":"","year":1994,"premiered":"1994-09-10","runtime":120,"certification":"PG-13",'
    '"genres":[],"countries":[],"studios":[],"directors":[],"writers":[],'
    '"actors":[{"name":"","role":""}],"tags":[],'
    '"status":"Ended or Returning Series (tv only, else null)",'
    '"rating":null,"rating_source":null,'
    '"art":{"poster":null,"fanart":null,"clearlogo":null},'
    '"sources":["https://..."],"note":""}\n'
    "Rules: title = Traditional Chinese title; original_title = original-language title. "
    "confidence = your honest 0-1 belief this is the right work. "
    "NEVER output tmdb_id, imdb_id, tvdb_id, trailer, collection or votes (even if a page shows them). "
    "Names (people) only if they appear on a page you read; empty arrays are fine. "
    "sources = URLs you actually read. note = Traditional Chinese, what you could not settle or what contradicts "
    "the file clues; empty string if none. If you cannot identify it, confidence must be low (<0.5) and say why in note."
)

SPECIAL_SYSTEM = (
    "You identify a LOOSE media file (scattered in a movie folder, no season folder) that is very likely ONE "
    "episode of a parent TV show's SPECIAL season (season 0: OVA / OAD / SP / extras), e.g. an anime OVA file. "
    "Your job: name the parent show, name THIS special episode, and crawl the web to verify both.\n"
    "Allowed sources (in order): Wikipedia (zh/ja/en), Wikidata, Bangumi (bgm.tv), AniList, TVmaze, the official site, "
    "fanart.tv for artwork. Do NOT use Douban, streaming platforms, piracy sites or random blogs. Do NOT invent facts.\n"
    "Steps:\n"
    "1. Decide the parent show from the file/folder names (try original-language title with web_search).\n"
    "2. Decide WHICH special episode this file is: its episode title (original language + Traditional Chinese if known), "
    "its position in the show's specials list if sources list one, and its air/release date. If sources do not number "
    "the specials, episode_hint may be null -- never invent a number the sources do not support.\n"
    "3. Extract episode-level metadata from pages you actually read (2-5 sentence Traditional-Chinese plot, year, "
    "runtime if stated, certification, genres).\n"
    "4. Images: use find_images for this episode's poster/backdrop direct URLs (official/Wikimedia/Bangumi/AniList/"
    "fanart.tv first); null when not found. Never invent URLs.\n"
    f"Use at most {MAX_STEPS - 3} tool rounds. Finish with ONE JSON object and nothing else:\n"
    '{"confidence":0.85,"show_title":"","show_original_title":"","episode_title":"","episode_original_title":"",'
    '"episode_hint":1,"episode_hint_basis":"how the number was derived, or empty",'
    '"plot":"","year":2005,"premiered":"2005-09-17","runtime":28,"certification":"PG-13",'
    '"genres":[],"actors":[{"name":"","role":""}],"rating":null,"rating_source":null,'
    '"art":{"poster":null,"fanart":null,"clearlogo":null},"sources":["https://..."],"note":""}\n'
    "Rules: episode_hint is an integer >=1 ONLY when a source supports the numbering (e.g. an episode list page); "
    "rating only with a fetched source URL in rating_source; NEVER output tmdb_id/imdb_id/tvdb_id/votes. "
    "confidence = honest 0-1 belief that parent show + this episode identification is correct. "
    "note (Traditional Chinese) = anything unsettled or contradicting the file clues."
)

# --------------------------------------------------------------- image tools ----
FIND_IMAGES_TOOL = {"type": "function", "function": {
    "name": "find_images", "description": "Find artwork direct image URLs (poster / fanart / clearlogo) for a "
    "title on the web. Returns candidate image URLs with source pages. Prefer official/Wikimedia/Bangumi/AniList/fanart.tv results.",
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string"}, "kind": {"type": "string", "enum": ["poster", "fanart", "clearlogo"]}},
        "required": ["query", "kind"]}}}

CRAWL_TOOLS = [agent.TOOLS[0], agent.TOOLS[1], FIND_IMAGES_TOOL]  # web_search, fetch_page, find_images

FANART_HINT = (
    "fanart.tv artwork is available via the existing fanart.tv API when the work has a TMDB/TVDB id; "
    "if a fetched page shows such an id, mention it in note (do not put it in the JSON)."
)


def _img_ok_url(url: str) -> bool:
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return False
    u = urlparse(url)
    if not u.hostname or not agent._public_host(u.hostname):
        return False
    path = u.path.lower().split("?")[0]
    return path.endswith(IMG_EXTS) or "/image" in path or "poster" in path or "fanart" in path


async def _extract_page_images(url: str) -> list[str]:
    """Fetch a page (SSRF-safe, same rules as fetch_page) and pull direct image URLs out of its HTML."""
    import html as _htmllib
    from urllib.parse import urljoin
    cur = url
    async with httpx.AsyncClient(timeout=25, headers=agent.UA, follow_redirects=False) as c:
        for _ in range(3):
            u = urlparse(cur)
            if u.scheme not in ("http", "https") or not u.hostname or not agent._public_host(u.hostname):
                return []
            r = await c.get(cur)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                cur = str(httpx.URL(cur).join(r.headers["location"]))
                continue
            if r.status_code != 200:
                return []
            html = r.text[:1_500_000]
            break
        else:
            return []
    found: list[str] = []
    for m in re.finditer(r'''(?i)(?:src|href|data-src)\s*=\s*["']([^"']+)["']''', html):
        cand = _htmllib.unescape(m.group(1)).strip()
        if not cand or cand.startswith(("data:", "javascript:", "#")):
            continue
        full = urljoin(cur, cand)
        path = urlparse(full).path.lower().split("?")[0]
        if path.endswith(IMG_EXTS) and _img_ok_url(full) and full not in found:
            found.append(full)
    # og:image / twitter:image often IS the poster; keep those first
    for m in re.finditer(r'(?is)<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html):
        full = urljoin(cur, _htmllib.unescape(m.group(1)).strip())
        if _img_ok_url(full) and full not in found:
            found.insert(0, full)
    return found[:8]


async def find_image_candidates(query: str, kind: str, cfg: dict) -> list[dict]:
    """Search -> fetch top pages -> extract direct image URLs.

    Returns [{kind, url, source}] with REAL direct image links (the model
    picks from these; page URLs alone are useless as artwork)."""
    word = {"poster": "poster", "fanart": "backdrop", "clearlogo": "logo"}[kind]
    hits = await agent.web_search(f"{query} {word} wikipedia wikidata bangumi anilist", cfg)
    out: list[dict] = []
    seen: set[str] = set()
    for h in hits[:4]:
        page = (h or {}).get("url") or ""
        if not page:
            continue
        try:
            imgs = await _extract_page_images(page)
        except Exception:
            imgs = []
        for u in imgs:
            if u not in seen:
                seen.add(u)
                out.append({"kind": kind, "url": u, "source": page})
        if len(out) >= 6:
            break
    return out[:6]


async def _bangumi_anilist_images(query: str) -> list[dict]:
    """Structured anime artwork: Bangumi search + AniList search (public JSON APIs, no key)."""
    out: list[dict] = []
    async with httpx.AsyncClient(timeout=20, headers={**agent.UA, "User-Agent": "tmm-web/1.0 (ai-scrape)"}) as c:
        # Bangumi subject search
        try:
            r = await c.post("https://api.bgm.tv/v0/search/subjects",
                             json={"keyword": query, "sort": "match", "filter": {"type": [2, 6]}})
            if r.status_code == 200:
                for it in (r.json().get("data") or [])[:3]:
                    img = ((it.get("images") or {}).get("large") or (it.get("images") or {}).get("common"))
                    if img and _img_ok_url(img):
                        out.append({"kind": "poster", "url": img, "source": f"https://bgm.tv/subject/{it.get('id')}"})
        except Exception:
            pass
        # AniList GraphQL search
        try:
            r = await c.post("https://graphql.anilist.co", json={
                "query": "query($s:String){Page(perPage:3){media(search:$s, type:ANIME){coverImage{extraLarge large} bannerImage title{romaji native english}}}}",
                "variables": {"s": query}})
            if r.status_code == 200:
                for m in (((r.json().get("data") or {}).get("Page") or {}).get("media") or []):
                    for slot, key in (("poster", "extraLarge"), ("poster", "large"), ("fanart", "bannerImage")):
                        u = (((m.get("coverImage") or {}).get(key)) if slot == "poster" else m.get("bannerImage"))
                        if u and _img_ok_url(u) and not any(x["url"] == u for x in out):
                            out.append({"kind": slot, "url": u, "source": "https://anilist.co"})
        except Exception:
            pass
    return out


# ------------------------------------------------------------------ vision ----
async def _download_image(url: str) -> bytes:
    async with httpx.AsyncClient(timeout=30, headers=agent.UA, follow_redirects=True) as c:
        r = await c.get(url)
        r.raise_for_status()
        data = r.content
    if len(data) > IMG_MAX_BYTES:
        raise ValueError("image too large")
    ctype = (r.headers.get("content-type") or "").lower()
    if ctype and not ctype.startswith("image/"):
        raise ValueError(f"not an image ({ctype})")
    return data


def _thumb_b64(data: bytes) -> str:
    """Downscale to <=768px JPEG q80 (Pillow is already a dependency) -> base64."""
    from PIL import Image
    img = Image.open(io.BytesIO(data))
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    img.thumbnail((768, 768))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


_VISION_SYSTEM = (
    "You verify artwork images for a media library. For each numbered image, decide whether it plausibly belongs "
    "to the target work. Read any title text visible on the image (poster text is a strong signal) and compare it "
    "with the target titles. Stock photos, wrong titles, unrelated characters = no match.\n"
    'Reply with ONE JSON array only: [{"n":1,"match":true,"score":0.9,"read_title":"text read on image or empty","reason":"one short sentence"}].'
)

_vision_cache: dict[str, dict] = {}


async def verify_images_vision(candidates: list[dict], identity: dict) -> tuple[list[dict], list[str]]:
    """candidates: [{kind, url}]. Downloads, thumbs, one multimodal call.
    Returns (kept candidates annotated with verdict, trace lines).
    Raises llm.LlmError when the model rejects images (caller degrades)."""
    kept: list[dict] = []
    parts: list[dict] = [{"type": "text", "text":
                          f"Target work:\ntitle: {identity.get('title')}\noriginal_title: {identity.get('original_title')}\n"
                          f"year: {identity.get('year')}\ntype: {identity.get('type')}\n\n"
                          "Images (numbered):"}]
    downloadable: list[dict] = []
    for cand in candidates:
        h = hashlib.sha256(cand["url"].encode()).hexdigest()
        hit = _vision_cache.get(h)
        if hit is not None:
            if hit.get("match"):
                kept.append({**cand, "vision": hit})
            continue
        try:
            data = await _download_image(cand["url"])
            b64 = await asyncio.to_thread(_thumb_b64, data)
        except Exception:
            continue
        n = len(downloadable) + 1
        downloadable.append({**cand, "n": n})
        parts.append({"type": "text", "text": f"Image {n} ({cand['kind']}):"})
        parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
    if not downloadable:
        return kept, []
    msg = await llm.chat_message(
        [{"role": "system", "content": _VISION_SYSTEM},
         {"role": "user", "content": parts}], max_tokens=1500)
    raw = msg.get("content") or ""
    verdicts: dict[int, dict] = {}
    m = re.search(r"\[.*\]", raw, re.S)
    if m:
        try:
            for v in json.loads(m.group(0)):
                if isinstance(v, dict) and isinstance(v.get("n"), int):
                    verdicts[v["n"]] = v
        except ValueError:
            pass
    trace = []
    for cand in downloadable:
        v = verdicts.get(cand["n"]) or {}
        cand2 = {k: cand[k] for k in ("kind", "url")}
        cand2["vision"] = v
        _vision_cache[hashlib.sha256(cand["url"].encode()).hexdigest()] = v
        if v.get("match") is True and float(v.get("score") or 0) >= 0.5:
            kept.append(cand2)
            trace.append(f"👁 驗圖通過（{cand['kind']}，{float(v.get('score') or 0):.2f}）讀到：{(v.get('read_title') or '')[:40]}")
        else:
            trace.append(f"👁 驗圖剔除（{cand['kind']}）：{(v.get('reason') or '未通過')[:60]}")
    return kept, trace


# --------------------------------------------------------------- validation ----
CERTS = {"G", "PG", "PG-13", "R", "NC-17", "TV-Y", "TV-Y7", "TV-G", "TV-PG", "TV-14", "TV-MA",
         "普遍級", "保護級", "輔導級", "限制級"}
GENRES = {"動畫", "劇情", "喜劇", "動作", "冒險", "愛情", "科幻", "驚悚", "恐怖", "犯罪", "紀錄",
          "音樂", "戰爭", "歷史", "家庭", "懸疑", "奇幻", "西部", "真人秀", "兒童", "短片"}
STATUSES = {"Ended", "Returning Series", "Canceled", "In Production"}
_FORBIDDEN = ("tmdb_id", "imdb_id", "tvdb_id", "tvdbid", "trailer", "collection", "collection_id", "votes")


def _str_list(v, cap: int) -> list[str]:
    out = []
    for x in v or []:
        if isinstance(x, str) and x.strip():
            out.append(x.strip())
    return out[:cap]


def validate_draft(d: dict, kind: str, sources_seen: set[str], row: dict | None = None) -> tuple[dict, list[str]]:
    """-> (meta-ish draft dict, warnings). Raises ValueError on hard failure.

    Type mismatch is a WARNING, not a rejection: e.g. a TV special filed in the
    movie library (OVA/SP) is correctly identified by the model as tv, yet the
    user explicitly chose AI-scrape on that movie item -- the draft still
    produces a usable movie NFO (title/plot/art), flagged in warnings.
    """
    want = "movie" if kind == "movies" else "tv"
    typ = d.get("type") if d.get("type") in ("movie", "tv") else None
    warnings: list[str] = []
    if typ is not None and typ != want:
        warnings.append(f"AI 判定為{'電影' if typ == 'movie' else '電視劇'}，與片庫分類（{'電影' if kind == 'movies' else '電視劇'}）不同；"
                        "若這是電視劇特別篇/OVA，請改用「電視劇特別篇」分頁刮削，或在此以電影寫入")
    title = str(d.get("title") or "").strip()[:200]
    plot = str(d.get("plot") or "").strip()[:2000]
    if not title:
        raise ValueError("AI 草稿缺少標題，已拒收")
    if not plot:
        raise ValueError("AI 草稿缺少劇情簡介，已拒收")
    year = d.get("year")
    year = int(year) if isinstance(year, (int, float)) and 1900 <= int(year) <= 2100 else None
    if d.get("year") is not None and year is None:
        warnings.append("年份格式不正確，已剔除")
    if row and year and (row.get("parsed_year") or row.get("year")) and year != (row.get("parsed_year") or row.get("year")):
        warnings.append(f"年份與檔名解析（{row.get('parsed_year') or row.get('year')}）不一致，請核對")
    premiered = str(d.get("premiered") or "")
    if premiered and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", premiered):
        warnings.append("上映日期格式不正確，已剔除")
        premiered = ""
    if premiered and year and premiered[:4].isdigit() and int(premiered[:4]) != year:
        warnings.append("上映日期年份與 year 不一致")
    cert = str(d.get("certification") or "").strip()
    if cert and cert not in CERTS:
        warnings.append(f"分級「{cert}」不在白名單，已剔除")
        cert = ""
    genres = [g for g in _str_list(d.get("genres"), 8) if g in GENRES]
    dropped = [g for g in _str_list(d.get("genres"), 8) if g not in GENRES]
    if dropped:
        warnings.append(f"類型不在白名單已剔除：{'、'.join(dropped)}")
    runtime = d.get("runtime")
    runtime = int(runtime) if isinstance(runtime, (int, float)) and 1 <= int(runtime) <= 2000 else None
    if want == "tv":
        runtime = None  # episode runtime does not describe the show
    elif runtime and row and row.get("runtime"):
        real = int(row["runtime"])
        if real and abs(runtime - real) / real > 0.15:
            warnings.append(f"片長與媒體資訊（{real} 分）差距過大，改用實測值")
            runtime = real
    status = str(d.get("status") or "").strip()
    if want != "tv" or status not in STATUSES:
        status = ""
    actors = []
    for a in d.get("actors") or []:
        if isinstance(a, dict) and str(a.get("name") or "").strip():
            actors.append({"name": str(a["name"]).strip()[:100], "role": str(a.get("role") or "").strip()[:100]})
    actors = actors[:20]
    if not actors:
        warnings.append("演員表為空")
    # rating: only with a source the program actually saw this round
    rating = d.get("rating")
    rating_source = str(d.get("rating_source") or "").strip()
    if isinstance(rating, (int, float)) and 0 <= float(rating) <= 10 and rating_source in sources_seen:
        rating = float(rating)
    else:
        if rating is not None:
            warnings.append("評分缺少可信來源（或不在本輪查證頁面內），已剔除")
        rating = None
        rating_source = ""
    conf = d.get("confidence")
    conf = float(conf) if isinstance(conf, (int, float)) and 0 <= float(conf) <= 1 else None
    if conf is not None and conf < 0.5:
        warnings.append("AI 信心偏低，請仔細核對身分")
    art_in = d.get("art") if isinstance(d.get("art"), dict) else {}
    art = {}
    for k in ("poster", "fanart", "clearlogo"):
        u = art_in.get(k)
        if u:
            if _img_ok_url(str(u)):
                art[k] = str(u)
            else:
                warnings.append(f"{k} 圖片網址未通過公開主機/圖片檢查，已剔除")
    for f in _FORBIDDEN:
        if d.get(f) not in (None, "", []):
            warnings.append(f"欄位 {f} 不允許，已剔除")
    meta = {
        "title": title, "original_title": str(d.get("original_title") or "").strip()[:200],
        "tagline": str(d.get("tagline") or "").strip()[:300], "plot": plot,
        "year": year, "premiered": premiered or None, "runtime": runtime, "mpaa": cert,
        "genres": genres, "countries": _str_list(d.get("countries"), 4),
        "studios": _str_list(d.get("studios"), 6),
        "directors": _str_list(d.get("directors"), 6), "writers": _str_list(d.get("writers"), 6),
        "actors": actors, "tags": _str_list(d.get("tags"), 10), "status": status,
        "rating": rating, "rating_source": rating_source,
    }
    return {"type": want, "confidence": conf, "meta": meta, "art": art,
            "note": str(d.get("note") or "").strip()}, warnings


def validate_special(d: dict) -> tuple[dict, list[str]]:
    """Validate a special-mode draft (mode="special"). Raises ValueError on hard failure.

    Returns ({show_title, show_original_title, episode_title, episode_original_title,
               episode_hint, episode_hint_basis, meta, art, confidence, note}, warnings).
    meta is shaped like validate_draft's meta so the write path can reuse it;
    title follows the scrape_special convention: "{母劇名}：{集名}" (or
    "{母劇名} 特別篇 {集號}" when no episode name) -- preview-editable.
    """
    warnings: list[str] = []
    show_title = str(d.get("show_title") or "").strip()[:200]
    ep_title = str(d.get("episode_title") or "").strip()[:200]
    if not show_title:
        raise ValueError("特別篇草稿缺少母劇名稱，已拒收")
    plot = str(d.get("plot") or "").strip()[:2000]
    if not plot:
        raise ValueError("特別篇草稿缺少劇情簡介，已拒收")
    hint = d.get("episode_hint")
    hint = int(hint) if isinstance(hint, (int, float)) and int(hint) >= 1 else None
    if d.get("episode_hint") is not None and hint is None:
        warnings.append("集號格式不正確，已剔除（將以母劇名＋集名對齊）")
    elif hint is not None and not str(d.get("episode_hint_basis") or "").strip():
        warnings.append("集號缺少來源依據，將以集名對齊為主")
    title = f"{show_title}：{ep_title}" if ep_title else (f"{show_title} 特別篇 {hint}" if hint else show_title)
    show_orig = str(d.get("show_original_title") or "").strip()[:200]
    ep_orig = str(d.get("episode_original_title") or "").strip()[:200]
    original_title = (f"{ep_orig} SP{hint}" if (ep_orig and hint) else
                      (f"{show_orig}：{ep_orig}" if ep_orig else (show_orig or title)))[:200]
    meta = {
        "title": title[:200], "original_title": original_title,
        "tagline": "", "plot": plot,
        "year": int(d["year"]) if isinstance(d.get("year"), (int, float)) and 1900 <= int(d["year"]) <= 2100 else None,
        "premiered": (str(d.get("premiered")) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d.get("premiered") or "")) else None),
        "runtime": int(d["runtime"]) if isinstance(d.get("runtime"), (int, float)) and 1 <= int(d["runtime"]) <= 2000 else None,
        "mpaa": str(d.get("certification") or "").strip() if str(d.get("certification") or "").strip() in CERTS else "",
        "genres": [g for g in _str_list(d.get("genres"), 8) if g in GENRES],
        "countries": _str_list(d.get("countries"), 4),
        "studios": _str_list(d.get("studios"), 6),
        "directors": _str_list(d.get("directors"), 6),
        "writers": _str_list(d.get("writers"), 6),
        "actors": [{"name": str(a["name"]).strip()[:100], "role": str(a.get("role") or "").strip()[:100]}
                   for a in (d.get("actors") or []) if isinstance(a, dict) and str(a.get("name") or "").strip()][:20],
        "tags": _str_list(d.get("tags"), 10), "status": "",
        "rating": None, "rating_source": "",
    }
    if str(d.get("certification") or "").strip() and meta["mpaa"] == "":
        warnings.append(f"分級「{d.get('certification')}」不在白名單，已剔除")
    art_in = d.get("art") if isinstance(d.get("art"), dict) else {}
    art = {}
    for k in ("poster", "fanart", "clearlogo"):
        u = art_in.get(k)
        if u:
            if _img_ok_url(str(u)):
                art[k] = str(u)
            else:
                warnings.append(f"{k} 圖片網址未通過公開主機/圖片檢查，已剔除")
    for f in _FORBIDDEN:
        if d.get(f) not in (None, "", []):
            warnings.append(f"欄位 {f} 不允許，已剔除")
    conf = d.get("confidence")
    conf = float(conf) if isinstance(conf, (int, float)) and 0 <= float(conf) <= 1 else None
    if conf is not None and conf < 0.5:
        warnings.append("AI 信心偏低，請仔細核對母劇與集數")
    return {"show_title": show_title, "show_original_title": show_orig,
            "episode_title": ep_title, "episode_original_title": ep_orig,
            "episode_hint": hint, "episode_hint_basis": str(d.get("episode_hint_basis") or "").strip()[:300],
            "meta": meta, "art": art, "confidence": conf,
            "note": str(d.get("note") or "").strip()}, warnings


# ------------------------------------------------------------------- crawl ----
async def _run_crawl_tool(name: str, args: dict, cfg: dict, seen_urls: set[str], img_cands: list[dict]):
    try:
        if name == "web_search":
            res = await agent.web_search(str(args.get("query", "")), cfg)
            return res, f"🔎 網路搜尋：{args.get('query')}（{len(res)} 筆）"
        if name == "fetch_page":
            url = str(args.get("url", ""))
            txt = await agent.fetch_page(url)
            seen_urls.add(url)
            return txt, f"📄 讀網頁：{url[:80]}"
        if name == "find_images":
            q = str(args.get("query", ""))
            k = args.get("kind") if args.get("kind") in ("poster", "fanart", "clearlogo") else "poster"
            hits = await find_image_candidates(q, k, cfg)
            hits = [h for h in hits if h.get("kind") == k]
            ba = await _bangumi_anilist_images(q)
            for h in ba:
                if h.get("kind") == k:
                    hits.append(h)
            for h in hits:
                if h.get("url"):
                    seen_urls.add(h["url"])
                img_cands.append(h)
            return hits, f"🖼 找{'海報' if k == 'poster' else ('背景圖' if k == 'fanart' else 'logo')}候選：{q}（{len(hits)} 筆）"
        return {"error": "unknown tool"}, f"（未知工具 {name}）"
    except (httpx.HTTPError, LookupError, PermissionError, ValueError, KeyError) as e:
        return {"error": str(e)[:120] or e.__class__.__name__}, f"⚠ {name} 失敗：{str(e)[:80]}"


def _extract_json_obj(text: str) -> dict | None:
    """Robust JSON-object extraction: handles markdown fences, trailing prose,
    and models that truncate or still want to call tools on the last round."""
    if not text:
        return None
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    try:
        d = json.loads(t)
        return d if isinstance(d, dict) else None
    except ValueError:
        pass
    # last resort: balanced-brace scan for the outermost object
    start = t.find("{")
    if start >= 0:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(t)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        d = json.loads(t[start:i + 1])
                        return d if isinstance(d, dict) else None
                    except ValueError:
                        return None
    return None


async def crawl_draft(row: dict, kind: str, tried: str, mode: str = "movie") -> dict:
    """Crawl-the-web draft. -> {draft(meta...), confidence, note, warnings, trace, sources, art_candidates}

    mode="movie" (default): full movie/show metadata draft.
    mode="special": loose file identified as ONE season-0 episode of a parent
    show; draft carries show/episode identity + episode_hint for TMDB
    alignment at write time (see ai_write.scrape_special_ai).
    """
    cfg = config.get()
    if mode == "special":
        system, tail = SPECIAL_SYSTEM, (
            "\n產出語言：繁體中文（台灣）。這是獨立的「AI 刮削」（特別篇模式）：請認出母劇與這一集，"
            "上網查證後產特別篇草稿（含集名、集號依據與圖片來源），結果供人工在預覽面板確認。")
    else:
        system, tail = AI_SCRAPE_SYSTEM, (
            "\n產出語言：繁體中文（台灣）。這是獨立的「AI 刮削」備位草稿：TMDB 無對應，要求上網查證後產完整 metadata 草稿（含圖片來源），結果供人工在預覽面板確認。劇集只做劇身分，不要集數。")
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": llm.build_context(row, kind, tried) + tail}]
    trace: list[str] = []
    seen_urls: set[str] = set()
    final = ""
    img_cands: list[dict] = []
    for step in range(MAX_STEPS):
        last = step == MAX_STEPS - 1
        msg = await llm.chat_message(messages, max_tokens=3000, tools=None if last else CRAWL_TOOLS)
        calls = msg.get("tool_calls") or []
        if not calls or last:
            final = msg.get("content") or ""
            break
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        parsed = []
        for call in calls:
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            parsed.append((call, args))
        results = await asyncio.gather(*(_run_crawl_tool(c["function"]["name"], a, cfg, seen_urls, img_cands)
                                         for c, a in parsed))
        for (call, _), (res, line) in zip(parsed, results):
            trace.append(line)
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": json.dumps(res, ensure_ascii=False)[:6000]})
    data = _extract_json_obj(final)
    if data is None:
        # Truncated final JSON (max_tokens hit) or model still wanted tools:
        # one forced text-only retry with MORE headroom, then give up loudly.
        trace.append("（最終 JSON 截斷或未收尾，已強制重產一次）")
        try:
            msg2 = await llm.chat_message(messages + [{"role": "user", "content":
                "不要再呼叫任何工具。立刻只回最終 JSON metadata 物件（欄位格式同 system 指示），內容精簡但完整收尾（actors 最多 8 位、plot 3 句內）。"}],
                max_tokens=6000)
            final2 = msg2.get("content") or ""
            data = _extract_json_obj(final2)
            if data is None:
                final = final2
        except llm.LlmError:
            pass
    if not isinstance(data, dict):
        tail = (final or "")[-160:]
        raise llm.LlmError(
            f"AI 回傳格式不對（找不到完整 metadata JSON，內容長 {len(final or '')} 字，"
            f"尾段：{tail!r}），請再試一次")
    if mode == "special":
        meta_pack, warnings = validate_special(data)
        meta = meta_pack["meta"]
    else:
        meta_pack, warnings = validate_draft(data, kind, seen_urls, row)
        meta = meta_pack["meta"]
    # Programmatic artwork backfill: Bangumi/AniList structured covers for the
    # identified original title (covers the common "model found no image url" case).
    try:
        ba = await _bangumi_anilist_images(meta.get("original_title") or meta.get("title") or tried)
        for h in ba:
            if h["url"] not in {c["url"] for c in img_cands}:
                img_cands.append(h)
                seen_urls.add(h["url"])
        if ba:
            trace.append(f"🖼 程式補圖（Bangumi/AniList）：{len(ba)} 筆")
    except Exception:
        pass
    # collect art candidates: model's own URLs + programmatic leftovers become preview candidates
    cands: list[dict] = []
    for k, u in (meta_pack.get("art") or {}).items():
        cands.append({"kind": k, "url": u, "from_model": True})
    for h in img_cands:
        if h.get("kind") in ("poster", "fanart", "clearlogo") and h.get("url") and h["url"] not in {c["url"] for c in cands}:
            cands.append({"kind": h["kind"], "url": h["url"], "source": h.get("source", "")})
    # vision verification (best-effort degrade)
    art: dict[str, str] = {}
    if cands:
        try:
            kept, vtrace = await verify_images_vision(cands, {"title": meta["title"],
                "original_title": meta["original_title"], "year": meta["year"],
                "type": meta_pack.get("type") or ("tv" if mode == "special" else kind)})
            trace.extend(vtrace)
            for c in kept:
                art.setdefault(c["kind"], c["url"])
            if not kept:
                warnings.append("vision 驗圖全數未通過，圖片欄位留空（文字草稿仍可寫入）")
        except llm.LlmError as e:
            trace.append(f"👁 vision 不可用，降級純文字選圖（{str(e)[:80]}）")
            for c in cands:
                art.setdefault(c["kind"], c["url"])
    out = {"draft": meta, "confidence": meta_pack["confidence"], "note": meta_pack["note"],
           "warnings": warnings, "trace": trace, "sources": sorted(seen_urls), "art": art,
           "art_candidates": cands, "mode": mode}
    if mode == "special":
        out["special"] = {"show_title": meta_pack["show_title"],
                          "show_original_title": meta_pack["show_original_title"],
                          "episode_title": meta_pack["episode_title"],
                          "episode_original_title": meta_pack["episode_original_title"],
                          "episode_hint": meta_pack["episode_hint"],
                          "episode_hint_basis": meta_pack["episode_hint_basis"]}
    return out
