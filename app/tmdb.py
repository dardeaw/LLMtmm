"""Minimal async TMDB v3 client (api key or v4 read-access token)."""
from __future__ import annotations

import asyncio
import difflib
import re
import unicodedata

import httpx

API = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p/"


class TmdbError(Exception):
    pass


class Tmdb:
    def __init__(self, key: str, language: str = "zh-TW", concurrency: int = 4):
        if not key:
            raise TmdbError("尚未設定 TMDB API Key（設定頁）")
        self.language = language
        headers = {"Accept": "application/json"}
        self.params = {}
        if key.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {key}"
        else:
            self.params["api_key"] = key
        self.client = httpx.AsyncClient(base_url=API, headers=headers, timeout=20)
        self.img = httpx.AsyncClient(timeout=60, follow_redirects=True)  # no auth header to the CDN
        self.sem = asyncio.Semaphore(concurrency)

    async def close(self):
        await self.client.aclose()
        await self.img.aclose()

    async def get(self, path: str, **params) -> dict:
        p = {**self.params, "language": self.language, **{k: v for k, v in params.items() if v is not None}}
        for attempt in range(4):
            async with self.sem:
                try:
                    r = await self.client.get(path, params=p)
                except httpx.HTTPError as e:
                    if attempt == 3:
                        raise TmdbError(f"連線失敗: {e}") from e
                    await asyncio.sleep(1 + attempt)
                    continue
            if r.status_code == 429:
                await asyncio.sleep(float(r.headers.get("Retry-After", 2)))
                continue
            if r.status_code == 401:
                raise TmdbError("TMDB API Key 無效")
            if r.status_code == 404:
                raise TmdbError(f"TMDB 找不到 {path}")
            r.raise_for_status()
            return r.json()
        raise TmdbError("TMDB 請求過多，稍後再試")

    # ------------------------------------------------------------ search
    async def lookup_id(self, kind: str, query: str) -> int | None:
        """TMM-style direct lookups typed into the search box: 'tmdb:603', a themoviedb.org URL, 'tt0133093' /
        'imdb:tt…' / an IMDb URL, 'tvdb:81189'. Returns the TMDB id or None if the query is no id."""
        q = query.strip()
        m = re.search(r"(?i)themoviedb\.org/(movie|tv)/(\d+)", q) or re.fullmatch(r"(?i)(tmdb)\s*[:：]\s*(\d+)", q)
        if m:
            return int(m.group(2))
        m = re.search(r"(?i)(tt\d{6,9})", q)
        if m and (re.fullmatch(r"(?i)(imdb\s*[:：]\s*)?tt\d{6,9}", q) or "imdb.com" in q.lower()):
            r = await self.find_imdb(m.group(1))
            hits = r.get("movie_results" if kind == "movie" else "tv_results") or []
            return hits[0]["id"] if hits else 0
        m = re.fullmatch(r"(?i)tvdb\s*[:：]\s*(\d+)", q)
        if m:
            r = await self.get(f"/find/{m.group(1)}", external_source="tvdb_id")
            hits = r.get("movie_results" if kind == "movie" else "tv_results") or []
            return hits[0]["id"] if hits else 0
        return None

    async def search(self, kind: str, query: str, year: int | None = None, language: str | None = None) -> list[dict]:
        """kind = movie | tv. Returns normalised candidates sorted by score (an id/URL query -> that one item)."""
        tid = await self.lookup_id(kind, query)
        if tid is not None:
            if not tid:
                return []
            d = await self.get(f"/{kind}/{tid}", language=language)
            return [self._cand(d, query, year, exact=True)]
        m = re.search(r"[\[(（]((?:19|20)\d{2})[\])）]", query)  # 「Inception (2010)」 -> year filter
        if m and not year:
            year, query = int(m.group(1)), (query[:m.start()] + query[m.end():]).strip()
        ykey = "year" if kind == "movie" else "first_air_date_year"
        data = await self.get(f"/search/{kind}", query=query, language=language, **{ykey: year})
        if year and not data.get("results"):
            data = await self.get(f"/search/{kind}", query=query, language=language)
        m = re.match(r"^((?:19|20)\d{2})\s+(.+)$", query)  # TMM: '2012 末日' found nothing -> retry without the year
        if not data.get("results") and m:
            data = await self.get(f"/search/{kind}", query=m.group(2), language=language)
            query = m.group(2)
        out = [self._cand(r, query, year) for r in data.get("results", [])[:20]]
        out.sort(key=lambda c: -c["score"])
        return out

    @staticmethod
    def _cand(r: dict, query: str, year: int | None, exact: bool = False, kind: str = "") -> dict:
        title = r.get("title") or r.get("name") or ""
        orig = r.get("original_title") or r.get("original_name") or ""
        date = r.get("release_date") or r.get("first_air_date") or ""
        ry = int(date[:4]) if date[:4].isdigit() else None
        return {"tmdb_id": r["id"], "title": title, "original_title": orig, "year": ry,
                "overview": r.get("overview", ""), "vote_count": r.get("vote_count"),
                "poster": IMG + "w185" + r["poster_path"] if r.get("poster_path") else None,
                "kind": kind or ("tv" if "name" in r and "title" not in r else ""),
                "score": 1.0 if exact else round(score(query, year, title, orig, ry), 3)}

    def _img_langs(self, language: str | None) -> str:
        lang = (language or self.language or "en").split("-")[0]
        return ",".join(dict.fromkeys([lang, "zh", "en", "ja", "null"]))

    async def movie(self, tmdb_id: int, language: str | None = None, fallback: str | None = "en-US") -> dict:
        d = await self.get(f"/movie/{tmdb_id}", language=language,
                           append_to_response="credits,external_ids,release_dates,videos,keywords,images",
                           include_image_language=self._img_langs(language),
                           include_video_language=self._img_langs(language))
        lang = language or self.language
        if fallback and fallback != lang and (not d.get("overview") or not d.get("tagline")):
            en = await self.get(f"/movie/{tmdb_id}", language=fallback)
            d["overview"] = d.get("overview") or en.get("overview", "")
            d["tagline"] = d.get("tagline") or en.get("tagline", "")
        return d

    async def tv(self, tmdb_id: int, language: str | None = None, fallback: str | None = "en-US") -> dict:
        d = await self.get(f"/tv/{tmdb_id}", language=language,
                           append_to_response="credits,external_ids,content_ratings,videos,keywords,images",
                           include_image_language=self._img_langs(language),
                           include_video_language=self._img_langs(language))
        lang = language or self.language
        if fallback and fallback != lang and not d.get("overview"):
            en = await self.get(f"/tv/{tmdb_id}", language=fallback)
            d["overview"] = en.get("overview", "")
        return d

    async def collection(self, cid: int, language: str | None = None) -> dict:
        try:
            return await self.get(f"/collection/{cid}", language=language)
        except TmdbError:
            return {}

    async def images(self, kind: str, tmdb_id: int, season: int | None = None) -> dict:
        """Every poster/backdrop/logo of a movie / show / season, in all languages (for the artwork chooser)."""
        path = f"/{kind}/{tmdb_id}" + (f"/season/{season}" if season is not None else "") + "/images"
        try:
            return await self.get(path, language=None, include_image_language="null," + ",".join(
                ["zh", "en", "ja", "ko", "fr", "de", "es", "it", "ru", "pt", "th"]))
        except TmdbError:
            return {}

    async def season(self, tmdb_id: int, season: int, language: str | None = None) -> dict:
        try:
            return await self.get(f"/tv/{tmdb_id}/season/{season}", language=language)
        except TmdbError:
            return {"episodes": []}

    async def find_imdb(self, imdb_id: str) -> dict:
        return await self.get(f"/find/{imdb_id}", external_source="imdb_id")

    async def download(self, path: str, size: str = "original") -> bytes:
        async with self.sem:
            r = await self.img.get(IMG + size + path)
        r.raise_for_status()
        return r.content


# ---------------------------------------------------------------- matching
_VARIANTS = str.maketrans({"臺": "台", "裏": "裡", "峯": "峰", "綫": "線", "：": ":", "－": "-", "・": "",
                           "·": "", "　": " "})


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").translate(_VARIANTS).lower()
    s = re.sub(r"^(the|a|an)\s+", "", s)
    return re.sub(r"[\W_]+", "", s)


def score(query: str, year: int | None, title: str, orig: str, ryear: int | None) -> float:
    q = norm(query)
    if not q:
        return 0.0
    sim = max(difflib.SequenceMatcher(None, q, norm(t)).ratio() for t in (title, orig))
    if year and ryear:
        if year == ryear:
            sim += 0.2
        elif abs(year - ryear) == 1:
            sim += 0.05
        else:
            sim -= 0.25
    return max(0.0, min(1.0, sim))
