"""Tool-using LLM search: the model can look things up on the web and on TMDB before it proposes candidates.

Tools: web_search, fetch_page, tmdb_search, tmdb_details, tmdb_find_imdb. The model never decides alone: every
TMDB id it names must have come out of a TMDB tool (or is verified on TMDB), and the candidates go to the normal
chooser where the user confirms."""
from __future__ import annotations

import asyncio
import base64
import html as htmllib
import ipaddress
import json
import re
import socket
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from . import config, llm
from .tmdb import Tmdb, TmdbError

MAX_STEPS = 8
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}

TOOLS = [
    {"type": "function", "function": {
        "name": "web_search", "description": "Search the web (titles, release info, wiki pages, streaming listings). "
        "Use it to learn the official title in Japanese / Chinese / English of a release you do not recognise.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "fetch_page", "description": "Download a web page (from a web_search result) and return its text, shortened.",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "tmdb_search", "description": "Search TMDB. kind is movie or tv. Returns id, title, original title, year, short overview.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "kind": {"type": "string", "enum": ["movie", "tv"]},
                                                         "year": {"type": "integer"}}, "required": ["query", "kind"]}}},
    {"type": "function", "function": {
        "name": "tmdb_details", "description": "TMDB details of one id: runtime, year, seasons, overview, imdb id.",
        "parameters": {"type": "object", "properties": {"kind": {"type": "string", "enum": ["movie", "tv"]}, "tmdb_id": {"type": "integer"}},
                       "required": ["kind", "tmdb_id"]}}},
    {"type": "function", "function": {
        "name": "tmdb_tv_specials", "description": "Season 0 (specials / OVA / extras) episode list of a TMDB TV show: episode number, title, air date. "
        "Anime OVAs and TV specials are often listed there instead of as movies.",
        "parameters": {"type": "object", "properties": {"tv_id": {"type": "integer"}}, "required": ["tv_id"]}}},
    {"type": "function", "function": {
        "name": "tmdb_find_imdb", "description": "TMDB id of an IMDb id (tt1234567).",
        "parameters": {"type": "object", "properties": {"imdb_id": {"type": "string"}, "kind": {"type": "string", "enum": ["movie", "tv"]}},
                       "required": ["imdb_id", "kind"]}}},
]

SYSTEM = (
    "You identify a media file for the TMDB database. The file/folder names may be Chinese, Japanese, Korean or English and "
    "contain noise (release tags, 'special', 'OVA', collection names). Work like a careful researcher:\n"
    "1. Decide what it probably is from the names and the runtime. 2. If you are not sure of the official title, use "
    "web_search (try the Japanese/original title too) and fetch_page when a snippet is not enough. 3. Check TMDB with "
    "tmdb_search using the original-language title, the English title and the Traditional Chinese title; verify with "
    "tmdb_details (runtime, year). 4. Anime specials and OVAs are often movies on TMDB, but often season-0 episodes of the TV show: check tmdb_tv_specials of the parent show before giving up.\n"
    f"Use at most {MAX_STEPS - 2} tool rounds. Finish with ONE JSON object and nothing else: "
    '{"candidates":[{"kind":"movie"|"tv","tmdb_id":123,"reason":"one short sentence in Traditional Chinese"}],'
    '"specials":[{"tv_id":123,"episode":4,"reason":"..."}] (season-0 episodes of a TV show, only when the file is such a special),'
    '"note":"what you could not settle, in Traditional Chinese, or empty"}. '
    "Best candidate first, at most 4. Only use tmdb_id values that a TMDB tool returned. If nothing fits, return an empty list and say why in note."
)


# ------------------------------------------------------------------ web tools
def _public_host(host: str) -> bool:
    """False for localhost / LAN / link-local / reserved addresses (the server must not be used to reach the intranet)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


def _strip(s: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


async def web_search(query: str, cfg: dict) -> list[dict]:
    prov = cfg.get("llm_search_provider") or "free"
    async with httpx.AsyncClient(timeout=25, headers=UA, follow_redirects=True) as c:
        if prov == "brave":
            r = await c.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": 6},
                            headers={"X-Subscription-Token": cfg.get("llm_search_key") or "", "Accept": "application/json"})
            r.raise_for_status()
            return [{"title": x.get("title"), "url": x.get("url"), "snippet": _strip(x.get("description"))}
                    for x in r.json().get("web", {}).get("results", [])[:6]]
        if prov == "tavily":
            r = await c.post("https://api.tavily.com/search", json={"api_key": cfg.get("llm_search_key") or "", "query": query, "max_results": 6})
            r.raise_for_status()
            return [{"title": x.get("title"), "url": x.get("url"), "snippet": (x.get("content") or "")[:300]} for x in r.json().get("results", [])[:6]]
        if prov == "searxng":
            base = (cfg.get("llm_search_url") or "").rstrip("/")
            if not base:
                raise LookupError("沒有設定 SearXNG 網址")
            r = await c.get(base + "/search", params={"q": query, "format": "json"})
            r.raise_for_status()
            return [{"title": x.get("title"), "url": x.get("url"), "snippet": (x.get("content") or "")[:300]} for x in r.json().get("results", [])[:6]]
        out = await _bing(c, query)  # free, no key: Bing first (works from server IPs), DuckDuckGo as a second try
        return out or await _duckduckgo(c, query)


def _bing_url(href: str) -> str:
    """Bing wraps result links as .../ck/a?...&u=a1<base64 of the real url>."""
    q = parse_qs(urlparse(href).query).get("u", [""])[0]
    if q.startswith("a1"):
        try:
            return base64.urlsafe_b64decode(q[2:] + "=" * (-len(q[2:]) % 4)).decode("utf-8", "replace")
        except ValueError:
            pass
    return href


async def _bing(c: httpx.AsyncClient, query: str) -> list[dict]:
    try:
        r = await c.get("https://www.bing.com/search", params={"q": query, "setlang": "ja"},
                        headers={"Accept-Language": "ja,zh-TW;q=0.8,en;q=0.6"})
        r.raise_for_status()
    except httpx.HTTPError:
        return []
    out = []
    for blk in r.text.split('<li class="b_algo')[1:]:
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', blk, re.S)
        if not m:
            continue
        sn = re.search(r'<p[^>]*class="b_lineclamp[^"]*"[^>]*>(.*?)</p>', blk, re.S) or re.search(r"<p[^>]*>(.*?)</p>", blk, re.S)
        out.append({"title": _strip(m.group(2)), "url": _bing_url(htmllib.unescape(m.group(1))), "snippet": _strip(sn.group(1)) if sn else ""})
        if len(out) >= 6:
            break
    return out


async def _duckduckgo(c: httpx.AsyncClient, query: str) -> list[dict]:
    try:
        r = await c.post("https://html.duckduckgo.com/html/", data={"q": query})
        r.raise_for_status()
    except httpx.HTTPError:
        return []
    out = []
    for m in re.finditer(r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]*class="result__a"|$)', r.text, re.S):
        href = m.group(1)
        if "uddg=" in href:
            href = unquote(parse_qs(urlparse(href if href.startswith("http") else "https:" + href).query).get("uddg", [href])[0])
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', m.group(3), re.S)
        out.append({"title": _strip(m.group(2)), "url": href, "snippet": _strip(sn.group(1)) if sn else ""})
        if len(out) >= 6:
            break
    return out

async def fetch_page(url: str) -> str:
    cur = url
    async with httpx.AsyncClient(timeout=25, headers=UA, follow_redirects=False) as c:
        for _ in range(4):
            u = urlparse(cur)
            if u.scheme not in ("http", "https") or not u.hostname or not _public_host(u.hostname):
                raise PermissionError("只能讀公開網站的網頁")
            r = await c.get(cur)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                cur = str(httpx.URL(cur).join(r.headers["location"]))
                continue
            r.raise_for_status()
            text = r.text[:1_500_000]
            text = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", text)
            return _strip(text)[:5000]
    raise PermissionError("轉址太多次")


# ------------------------------------------------------------------ the loop
def _brief(c: dict) -> dict:
    return {"tmdb_id": c["tmdb_id"], "title": c["title"], "original_title": c["original_title"], "year": c["year"],
            "overview": (c.get("overview") or "")[:110]}


async def run_tool(name: str, args: dict, tm: Tmdb, cfg: dict, seen: set[tuple[str, int]]):
    """-> (result for the model, short line for the user's trace)"""
    try:
        if name == "web_search":
            res = await web_search(str(args.get("query", "")), cfg)
            return res, f"🔎 網路搜尋：{args.get('query')}（{len(res)} 筆）"
        if name == "fetch_page":
            txt = await fetch_page(str(args.get("url", "")))
            return txt, f"📄 讀網頁：{args.get('url')}"
        kind = args.get("kind") if args.get("kind") in ("movie", "tv") else "movie"
        if name == "tmdb_search":
            res = [_brief(c) for c in (await tm.search(kind, str(args.get("query", "")), args.get("year") or None))[:6]]
            seen.update((kind, c["tmdb_id"]) for c in res)
            return res, f"TMDB 搜尋（{'電影' if kind == 'movie' else '劇'}）：{args.get('query')}（{len(res)} 筆）"
        if name == "tmdb_details":
            tid = int(args["tmdb_id"])
            d = await tm.get(f"/{kind}/{tid}", append_to_response="external_ids")
            seen.add((kind, tid))
            out = {"tmdb_id": tid, "title": d.get("title") or d.get("name"), "original_title": d.get("original_title") or d.get("original_name"),
                   "year": (d.get("release_date") or d.get("first_air_date") or "")[:4], "runtime": d.get("runtime") or d.get("episode_run_time"),
                   "seasons": d.get("number_of_seasons"), "overview": (d.get("overview") or "")[:300],
                   "imdb_id": (d.get("external_ids") or {}).get("imdb_id")}
            return out, f"TMDB 詳細資料：{kind} {tid}"
        if name == "tmdb_tv_specials":
            tid = int(args["tv_id"])
            sp = await tm.season(tid, 0)
            seen.add(("tv", tid))
            eps = [{"episode": e["episode_number"], "name": e.get("name"), "air_date": e.get("air_date"), "overview": (e.get("overview") or "")[:80]}
                   for e in sp.get("episodes", [])[:80]]
            return eps, f"TMDB 特別篇（第 0 季）清單：tv {tid}（{len(eps)} 集）"
        if name == "tmdb_find_imdb":
            tid = await tm.lookup_id(kind, str(args.get("imdb_id", "")))
            if tid:
                seen.add((kind, tid))
            return {"tmdb_id": tid or None}, f"以 IMDb 編號查 TMDB：{args.get('imdb_id')}"
        return {"error": "unknown tool"}, f"（未知工具 {name}）"
    except (httpx.HTTPError, TmdbError, LookupError, PermissionError, ValueError, KeyError) as e:
        return {"error": str(e) or e.__class__.__name__}, f"⚠ {name} 失敗：{str(e)[:80] or e.__class__.__name__}"


async def investigate(row: dict, kind: str, tried: str, tm: Tmdb, language: str | None = None) -> dict:
    """-> {"results": [candidates incl. reason], "trace": [lines], "note": str}"""
    cfg = config.get()
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": llm.build_context(row, kind, tried)}]
    trace, seen = [], set()
    final = ""
    for step in range(MAX_STEPS):
        last = step == MAX_STEPS - 1
        msg = await llm.chat_message(messages, max_tokens=3000, tools=None if last else TOOLS)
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
        results = await asyncio.gather(*(run_tool(c["function"]["name"], a, tm, cfg, seen) for c, a in parsed))
        for (call, _), (res, line) in zip(parsed, results):
            trace.append(line)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(res, ensure_ascii=False)[:6000]})
    note, cands, specials_raw = "", [], []
    m = re.search(r"\{.*\}", final, re.S)
    if m:
        try:
            d = json.loads(m.group(0))
            note = str(d.get("note") or "")
            specials_raw = [x for x in (d.get("specials") or []) if isinstance(x, dict)]
            for c in d.get("candidates") or []:
                k = c.get("kind") if c.get("kind") in ("movie", "tv") else None
                try:
                    tid = int(c.get("tmdb_id"))
                except (TypeError, ValueError):
                    continue
                if k:
                    cands.append((k, tid, str(c.get("reason") or "")))
        except ValueError:
            pass
    results, other = [], []
    want = "movie" if kind == "movies" else "tv"
    for k, tid, reason in cands[:4]:  # every id is fetched from TMDB again: nothing the model made up gets through
        try:
            d = await tm.get(f"/{k}/{tid}", language=language)
        except TmdbError:
            continue
        c = Tmdb._cand(d, tried, None)
        if k != want:  # e.g. a movie file that is really a TV special: the chooser has its own tab for that
            other.append(f"{c['title']}（TMDB {tid}，{'電影' if k == 'movie' else '電視劇'}）{reason}")
            continue
        c.update({"via_ai": True, "reason": reason, "kind": k, "verified_seen": (k, tid) in seen})
        results.append(c)
    specials = []
    if kind == "movies":  # season-0 episodes, verified against the real season-0 list (same as the chooser's TV-special tab)
        for x in specials_raw[:3]:
            try:
                tv_id, ep = int(x.get("tv_id")), int(x.get("episode"))
                sp = await tm.season(tv_id, 0, language)
                show = await tm.get(f"/tv/{tv_id}", language=language)
            except (TypeError, ValueError, TmdbError):
                continue
            e = next((e for e in sp.get("episodes", []) if e.get("episode_number") == ep), None)
            if e:
                specials.append({"tv_id": tv_id, "tv_title": show.get("name"), "episode": ep, "name": e.get("name"),
                                 "air_date": e.get("air_date"), "overview": e.get("overview") or "", "reason": str(x.get("reason") or "")})
    if other:
        note = (note + "　" if note else "") + "AI 另外認為可能是：" + "；".join(other)
    return {"results": results, "specials": specials, "trace": trace, "note": note}
