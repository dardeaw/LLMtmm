"""Settings: stored in DATA_DIR/settings.json, first run imports from TinyMediaManager's json files."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

DATA_DIR = Path(os.environ.get("TMMWEB_DATA", Path(__file__).resolve().parent.parent / "data"))
TMM_IMPORT_DIR = Path(os.environ.get("TMM_IMPORT_DIR", "/tmm_data"))
SETTINGS_FILE = DATA_DIR / "settings.json"

DEFAULT_VIDEO_EXT = [
    ".3gp", ".asf", ".asx", ".avc", ".avi", ".bdmv", ".bin", ".bivx", ".braw", ".dat", ".disc", ".divx",
    ".dv", ".dvr-ms", ".evo", ".fli", ".flv", ".h264", ".ifo", ".img", ".iso", ".m2ts", ".m2v", ".m4v",
    ".mk3d", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".mt2s", ".mts", ".nrg", ".nsv", ".nuv", ".ogm",
    ".pva", ".qt", ".rm", ".rmvb", ".strm", ".svq3", ".ts", ".ty", ".viv", ".vob", ".vp3", ".webm",
    ".wmv", ".xvid",
]

DEFAULTS: dict = {
    "tmdb_key": "",
    "language": "zh-TW",
    "certification_country": "US",
    "movie_sources": [],
    "tv_sources": [],
    "movie_skip": ["MAKEMKV"],
    "tv_skip": ["MAKEMKV"],
    "bad_words": [r"^(\([一-龥a-zA-Z0-9]\)\s?)+"],
    "video_ext": DEFAULT_VIDEO_EXT,
    "scraper_threshold": 0.75,
    "concurrency": 4,
    "image_size": "original",
    "movie_rename_path": "${title}${ - ,edition,} (${year})",
    "movie_rename_file": "${title}${ - ,edition,} (${year}) ${videoFormat} ${audioCodec}",
    "movie_rename_path_enabled": True,
    "movie_rename_file_enabled": True,
    "episode_rename_file": "${showTitle} - S${seasonNr2}E${episodeNr2} - ${title}",
    "episode_rename_file_enabled": True,
    "tv_rename_show_folder_enabled": True,
    "tv_rename_show_folder": "${showTitle} (${showYear})",
    "tv_rename_season_folder_enabled": True,
    "tv_rename_season_folder": "Season ${seasonNr}",
    "tv_special_season_name": True,      # season 0 folder = "Specials"
    "multi_episode_style": "REPEAT",     # REPEAT: S01E01 S01E02 · EXTEND: S01E01E02 · RANGE: S01E01-02
    "rename_colon": "-",                 # replace ':' with this (TMM renamerColonReplacement)
    "rename_first_char": "#",            # ${title;first} for titles starting with a digit
    "rename_space": "",                  # "" = keep spaces, else replace spaces with this
    "rename_ascii": False,
    # ---- scraping (TMM scraper settings)
    "fallback_language": "en-US",        # empty plots / generic episode titles are filled from this language
    "art_language": "",                  # artwork language ("" = scraping language); TMM imageScraperLanguages
    "fanart_without_text": True,         # prefer backdrops without text (TMM imageScraperPreferFanartWoText)
    "genre_language": "",                # language of <genre> in the NFO ("" = scraping language; TMM nfoLanguage)
    "fanart_key": "",                    # fanart.tv personal API key: banner / clearart / discart / characterart
    # ---- optional LLM helper for the TMDB search (any OpenAI-compatible /chat/completions endpoint)
    "llm_enabled": False,
    # NOTE: llm_auto (memory-only quick suggestions) was removed; the key is
    # kept only so old settings.json files load without migration errors.
    "llm_auto": False,
    "llm_provider": "meta",
    "llm_profiles": {},                  # per provider: {"key", "model", "base_url"} so switching providers keeps each one's setup
    "llm_base_url": "https://api.meta.ai/v1",
    "llm_model": "muse-ember-1.0",
    "llm_key": "",
    "llm_timeout": 60,
    "llm_agent": True,                   # the 「AI 協助搜尋」 button lets the model use tools (web search, TMDB lookups)
    "llm_search_provider": "free",       # web search for the tools: free (Bing/DuckDuckGo, no key) | brave | tavily | searxng
    "llm_search_key": "",
    "llm_search_url": "",                # SearXNG base url
    "create_outline": True,
    "certification_style": "LARGE",      # SHORT / MEDIUM / LARGE (TMM certificationStyle)
    "movieset_data_folder": "",          # TMM movieSetDataFolder: set artwork/NFO folder; empty = artwork in each movie's folder
    "movie_fields": ["title", "original_title", "tagline", "plot", "year", "rating", "runtime", "certification",
                     "genres", "countries", "studios", "tags", "collection", "trailer", "actors", "crew"],
    "movie_art": ["poster", "fanart", "banner", "clearart", "clearlogo", "discart", "keyart", "landscape"],
    "show_fields": ["title", "original_title", "tagline", "plot", "year", "rating", "certification", "genres",
                    "countries", "studios", "tags", "trailer", "status", "season_names", "season_overview",
                    "actors", "crew"],
    "show_art": ["poster", "fanart", "banner", "clearart", "clearlogo", "discart", "keyart", "landscape",
                 "characterart", "season_poster", "season_fanart", "season_banner", "season_landscape"],
    "episode_fields": ["title", "plot", "aired", "rating", "runtime", "actors", "crew", "thumb"],
    "imported_from_tmm": False,
    "ui": {},  # library view state per tab (view mode, sort, filters) saved by the web UI
}

_lock = threading.Lock()
_settings: dict | None = None


def _find_key(obj, key):
    """Depth-first search for a key in nested json (TMM nests renamer settings)."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            r = _find_key(v, key)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_key(v, key)
            if r is not None:
                return r
    return None


def _load_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


_TMM_FIELDS = {"TITLE": "title", "ORIGINAL_TITLE": "original_title", "TAGLINE": "tagline", "PLOT": "plot",
               "YEAR": "year", "RELEASE_DATE": "year", "AIRED": "aired", "RATING": "rating", "RUNTIME": "runtime",
               "CERTIFICATION": "certification", "GENRES": "genres", "COUNTRY": "countries",
               "PRODUCTION_COMPANY": "studios", "STUDIO": "studios", "TAGS": "tags", "COLLECTION": "collection",
               "TRAILER": "trailer", "ACTORS": "actors", "CREW": "crew", "STATUS": "status",
               "SEASON_NAMES": "season_names", "SEASON_OVERVIEW": "season_overview"}
_TMM_ART = {"POSTER": "poster", "FANART": "fanart", "BANNER": "banner", "CLEARART": "clearart", "THUMB": "landscape",
            "CLEARLOGO": "clearlogo", "DISCART": "discart", "KEYART": "keyart", "CHARACTERART": "characterart",
            "SEASON_POSTER": "season_poster", "SEASON_FANART": "season_fanart", "SEASON_BANNER": "season_banner",
            "SEASON_THUMB": "season_landscape"}


def _fields_from_tmm(cfg: list[str]) -> tuple[list[str], list[str]]:
    """TMM scraperMetadataConfig enum list -> (our field keys, our artwork types)."""
    fields = list(dict.fromkeys(_TMM_FIELDS[x] for x in cfg if x in _TMM_FIELDS))
    art = list(dict.fromkeys(_TMM_ART[x] for x in cfg if x in _TMM_ART))
    return fields, art


def import_from_tmm(base: dict, tmm_dir: Path = TMM_IMPORT_DIR) -> tuple[dict, list[str]]:
    """Merge TMM movies.json / tvShows.json / tmm.json into settings. Returns (settings, notes)."""
    s = dict(base)
    notes: list[str] = []
    mv = _load_json(tmm_dir / "movies.json")
    tv = _load_json(tmm_dir / "tvShows.json")
    tm = _load_json(tmm_dir / "tmm.json")
    if mv:
        s["movie_sources"] = mv.get("movieDataSource", s["movie_sources"])
        s["movie_skip"] = mv.get("skipFolder", s["movie_skip"])
        if mv.get("badWord"):
            s["bad_words"] = mv["badWord"]
        if mv.get("scraperLanguage"):
            s["language"] = mv["scraperLanguage"].replace("_", "-")
        s["certification_country"] = mv.get("certificationCountry", s["certification_country"])
        s["scraper_threshold"] = mv.get("scraperThreshold", s["scraper_threshold"])
        prof = (mv.get("renamerProfiles") or {}).get("Default") or {}
        for src, dst in (("renamerPathname", "movie_rename_path"), ("renamerFilename", "movie_rename_file"),
                         ("renamerPathnameEnabled", "movie_rename_path_enabled"),
                         ("renamerFilenameEnabled", "movie_rename_file_enabled"),
                         ("renamerColonReplacement", "rename_colon"),
                         ("renamerFirstCharacterNumberReplacement", "rename_first_char"),
                         ("asciiReplacement", "rename_ascii")):
            v = prof.get(src, _find_key(mv, src))
            if v is not None:
                s[dst] = v
        if prof.get("renamerFilenameSpaceSubstitution"):
            s["rename_space"] = prof.get("renamerFilenameSpaceReplacement") or "_"
        langs = mv.get("imageScraperLanguages") or []
        if langs:
            s["art_language"] = langs[0]
        s["fanart_without_text"] = mv.get("imageScraperPreferFanartWoText", s["fanart_without_text"])
        if mv.get("nfoLanguage"):
            s["genre_language"] = mv["nfoLanguage"].replace("_", "-")
        s["create_outline"] = mv.get("createOutline", s["create_outline"])
        if mv.get("certificationStyle") in ("SHORT", "MEDIUM", "LARGE"):
            s["certification_style"] = mv["certificationStyle"]
        s["movieset_data_folder"] = mv.get("movieSetDataFolder", s["movieset_data_folder"]) or ""
        if mv.get("scraperMetadataConfig"):
            s["movie_fields"], s["movie_art"] = _fields_from_tmm(mv["scraperMetadataConfig"])
        notes.append("movies.json")
    if tv:
        s["tv_sources"] = tv.get("tvShowDataSource", s["tv_sources"])
        s["tv_skip"] = tv.get("skipFolder", s["tv_skip"])
        prof = (tv.get("renamerProfiles") or {}).get("Default") or {}
        for src, dst in (("renamerFilename", "episode_rename_file"),
                         ("renamerFilenameEnabled", "episode_rename_file_enabled"),
                         ("renamerTvShowFoldername", "tv_rename_show_folder"),
                         ("renamerTvShowFoldernameEnabled", "tv_rename_show_folder_enabled"),
                         ("renamerSeasonFoldername", "tv_rename_season_folder"),
                         ("renamerSeasonFoldernameEnabled", "tv_rename_season_folder_enabled"),
                         ("specialSeason", "tv_special_season_name"),
                         ("renamerMultiEpisodeStyle", "multi_episode_style")):
            v = prof.get(src, _find_key(tv, src))
            if v not in (None, ""):
                s[dst] = v
        if tv.get("tvShowScraperMetadataConfig"):
            s["show_fields"], s["show_art"] = _fields_from_tmm(tv["tvShowScraperMetadataConfig"])
        if tv.get("episodeScraperMetadataConfig"):
            s["episode_fields"] = [f for f in _fields_from_tmm(tv["episodeScraperMetadataConfig"])[0]] + \
                (["thumb"] if "THUMB" in tv["episodeScraperMetadataConfig"] else [])
        notes.append("tvShows.json")
    if tm and tm.get("videoFileType"):
        s["video_ext"] = [e.lower() for e in tm["videoFileType"]]
        notes.append("tmm.json")
    if notes:
        s["imported_from_tmm"] = True
    return s, notes


def get() -> dict:
    global _settings
    with _lock:
        if _settings is None:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            s = dict(DEFAULTS)
            stored = _load_json(SETTINGS_FILE)
            if stored:
                s.update(stored)
                missing = [k for k in DEFAULTS if k not in stored]
                if missing and TMM_IMPORT_DIR.is_dir():
                    # settings added by a newer version: take the user's TMM value where TMM has one
                    imp, _ = import_from_tmm(dict(DEFAULTS))
                    for k in missing:
                        s[k] = imp.get(k, DEFAULTS[k])
                    _write(s)
            elif TMM_IMPORT_DIR.is_dir():
                s, _ = import_from_tmm(s)
                _write(s)
            _settings = s
        return _settings


def _write(s: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, SETTINGS_FILE)


def update(changes: dict) -> dict:
    global _settings
    cur = dict(get())
    for k, v in changes.items():
        if k in DEFAULTS:
            cur[k] = v
    with _lock:
        _write(cur)
        _settings = cur
    return cur


def reimport() -> tuple[dict, list[str]]:
    s, notes = import_from_tmm(dict(get()))
    return update(s), notes


def allowed_roots() -> list[Path]:
    s = get()
    return [Path(p) for p in s["movie_sources"] + s["tv_sources"]]
