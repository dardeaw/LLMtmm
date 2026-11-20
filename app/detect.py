"""Filename / folder detection. Port of the custom rules in TvShowUpdateDatasourceTask.looksLikeTvShowLayer
plus movie title/year parsing and episode number parsing (SxxEyy / 1x02 / 第X集 / 第X話 / EP01 / [01])."""
from __future__ import annotations

import os
import re
from pathlib import Path

CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}
CN_UNITS = {"十": 10, "百": 100, "千": 1000}


def cn2int(s: str) -> int | None:
    """'12' / '十二' / '二十三' / '一百零五' -> int."""
    s = s.strip()
    if s.isdigit():
        return int(s)
    total, num = 0, 0
    for ch in s:
        if ch in CN_DIGITS:
            num = CN_DIGITS[ch]
        elif ch in CN_UNITS:
            total += (num or 1) * CN_UNITS[ch]
            num = 0
        else:
            return None
    return total + num


CN_NUM = r"[0-9一二三四五六七八九十百零〇兩两]+"

# season folders may carry the show name in front: 「Season 1」 and 「東京食種Season 1」 / 「BLEACH 第2季」 / 「Show S02」
SEASON_FOLDER_RE = re.compile(r"(?i)(?:^|(?<![a-z]))(season|staffel|series|saison)[\s_.-]*(\d{1,4}|specials?)$")
SEASON_FOLDER_CN_RE = re.compile(rf"第\s*({CN_NUM})\s*季$")
SEASON_FOLDER_S_RE = re.compile(r"(?i)(?:^|[\s_.\-])s(\d{1,2})$")
SEASON_NFO_RE = re.compile(r"(?i)^season(\d{1,4}|-specials|-all)?\.nfo$")
# specials folders inside a show -> season 0 (TMM: "Specials"; anime library layouts also use SP / 特典 / OVA)
SPECIALS_RE = re.compile(r"(?i)^(specials?|sps?|ova|oad|ovas|特典|特別篇|特别篇|番外篇?|bonus)$")

EXTRA_DIRS = {"extras", "extra", "featurettes", "behind the scenes", "behindthescenes", "deleted scenes",
              "deletedscenes", "interviews", "scenes", "shorts", "trailers", "trailer", "sample", "samples",
              "other", "others", "bloopers", "trickplay", "花絮", "預告", "预告"}
EXTRA_FILE_RE = re.compile(r"(?i)([_.\- ](trailer|sample|featurette|extra|behindthescenes|deleted)\d?$)")
STACK_RE = re.compile(r"(?i)[ _.\-]*(cd|dvd|part|pt|disc|disk)[ _.\-]*([0-9]{1,2}|[a-d])$")


def season_from_folder(name: str) -> int | None:
    m = SEASON_FOLDER_RE.search(name)
    if m:
        v = m.group(2).lower()
        return 0 if v.startswith("special") else int(v)
    m = SEASON_FOLDER_CN_RE.search(name)
    if m:
        return cn2int(m.group(1))
    m = SEASON_FOLDER_S_RE.search(name)
    if m:
        return int(m.group(1))
    if SPECIALS_RE.match(name):
        return 0
    return None


def is_season_folder(name: str) -> bool:
    return season_from_folder(name) is not None and not SPECIALS_RE.match(name)


def _marker_span(base: str) -> tuple[int, int] | None:
    """(start, end) of the episode marker block (S01E02 / 1x02 / 第2季第3集 / EP03 / - 07 / [07]) in a file stem."""
    spans = []
    for rx in (_EP_PATTERNS[0], _EP_PATTERNS[1], _SEASON_CN, _EP_CN, _EP_EP):
        m = rx.search(base)
        if m:
            spans.append((m.start(), m.end()))
    padded = f" {base} "
    for rx in (_EP_DASH, _EP_BRACKET):
        for m in rx.finditer(padded):
            n = int(m.group(1))
            if n in _NOT_EP or 1900 <= n <= 2099 or not padded[:m.start(1)].strip(" [【(（_.-"):
                continue
            spans.append((max(0, m.start() - 1), min(len(base), m.end() - 1)))
            break
    if not spans:
        return None
    start = min(s for s, _ in spans)
    end = max(e for s, e in spans if s - start < 12)  # 「第2季第3集」: marker parts next to each other
    return start, end


def episode_prefix(filename: str) -> str | None:
    """Text in front of the episode marker: 「全職獵人(2011) S02E37.mp4」 -> 「全職獵人(2011)」.
    None when the name has no marker or nothing in front of it (e.g. 「01.mkv」)."""
    base = os.path.splitext(os.path.basename(filename))[0]
    sp = _marker_span(base)
    if not sp:
        return None
    prefix = base[:sp[0]].strip(" -_.[【(（")
    return prefix or None


def episode_title_part(filename: str) -> str:
    """Episode title written after the marker, brackets removed:
    「龍珠gt S01e65 (特別版)悟空外傳 勇氣的證明四星球.mkv」 -> 「悟空外傳 勇氣的證明四星球」."""
    base = os.path.splitext(os.path.basename(filename))[0]
    sp = _marker_span(base)
    tail = base[sp[1]:] if sp else ""
    tail = re.sub(r"[\[(（【][^\])）】]*[\])）】]", " ", tail)
    tail = _STOP_RE.split(re.sub(r"[._]", " ", tail))[0]
    return re.sub(r"\s+", " ", tail).strip(" -_.,")


def is_hidden_or_system(name: str) -> bool:
    return name.startswith((".", "@", "#")) or name in ("lost+found", "$RECYCLE.BIN", "System Volume Information")


def is_video(name: str, video_ext: set[str]) -> bool:
    ext = os.path.splitext(name)[1].lower()
    return ext in video_ext


# ---------------------------------------------------------------- episodes
_EP_PATTERNS = [
    # S01E02, s1e2, S01E02E03, S01E02-E03, S01EP02
    re.compile(r"(?i)(?<![a-z0-9])s(\d{1,4})[ ._\-]*e[p]?(\d{1,4})((?:[ ._\-]*e[p]?\d{1,4})*)"),
    # 1x02 (not 1920x1080)
    re.compile(r"(?i)(?<![\dx])(\d{1,2})x(\d{2,3})(?![\dp])"),
]
_EP_CN = re.compile(rf"第\s*({CN_NUM})\s*[集話话回]")
_SEASON_CN = re.compile(rf"第\s*({CN_NUM})\s*季")
_EP_EP = re.compile(r"(?i)(?<![a-z])ep[ ._\-]?(\d{1,4})(?!\d)")
_EP_BRACKET = re.compile(r"[\[【(（ _.\-](\d{2,3})(?:v\d)?[\]】)） _.\-]")
_EP_DASH = re.compile(r" - (\d{2,4})(?:v\d)?(?:\s|$|\[)")
_EP_PURE = re.compile(r"^(\d{1,4})$")
# specials written in the name: 「海賊王 SP01」 / 「OVA 2」 / 「特別篇3」 -> season 0
_EP_SP = re.compile(r"(?i)(?<![a-z])(?:sp|ova|oad|special)[ ._\-]?(\d{1,3})(?!\d)|特[別别]篇\s*(\d{1,3})")
_EP_RANGE = re.compile(r"^-(\d{1,4})(?![\d.])")  # no spaces: 「S01E05 - 12 Days」 is a title
_NOT_EP = {480, 576, 720, 1080, 2160, 264, 265}


def parse_episode(filename: str, specials: bool = False) -> tuple[int | None, list[int]]:
    """Return (season or None, [episode numbers]). Empty list = not an episode.
    specials=True (inside a known show only): 「SP01」/「OVA 2」/「特別篇3」 -> season 0. Not used for deciding
    whether a folder is a show, so OVA/劇場版 files in movie folders stay movies."""
    base = os.path.splitext(os.path.basename(filename))[0]
    m = _EP_PATTERNS[0].search(base)
    if m:
        eps = [int(m.group(2))] + [int(x) for x in re.findall(r"(?i)e[p]?(\d{1,4})", m.group(3) or "")]
        r = _EP_RANGE.match(base[m.end():])  # S01E01-03 -> 1,2,3
        if len(eps) == 1 and r and eps[0] < int(r.group(1)) <= eps[0] + 20:
            eps = list(range(eps[0], int(r.group(1)) + 1))
        elif len(eps) == 2 and eps[0] < eps[1] <= eps[0] + 20 and re.search(r"(?i)e\d+\s*-\s*e", m.group(0)):
            eps = list(range(eps[0], eps[1] + 1))  # S01E01-E04 -> 1..4
        return int(m.group(1)), eps
    m = _EP_PATTERNS[1].search(base)
    if m:
        return int(m.group(1)), [int(m.group(2))]
    m = _EP_SP.search(base) if specials else None
    if m:
        return 0, [int(m.group(1) or m.group(2))]
    season = None
    ms = _SEASON_CN.search(base)
    if ms:
        season = cn2int(ms.group(1))
    m = _EP_CN.search(base)
    if m:
        n = cn2int(m.group(1))
        if n is not None:
            return season, [n]
    m = _EP_EP.search(base)
    if m:
        n = int(m.group(1))
        if n not in _NOT_EP and n < 1900:
            return season, [n]
    padded = f" {base} "
    for rx in (_EP_DASH, _EP_BRACKET):
        for m in rx.finditer(padded):
            n = int(m.group(1))
            if n in _NOT_EP or 1900 <= n <= 2099:
                continue
            # a bare number at the very start ("01 亂馬½：…", "[01] …") is a list/order prefix, never the episode;
            # only explicit markers (S01E01 / 第1集 / EP01) or a name that is just the number count there
            if not padded[:m.start(1)].strip(" [【(（_.-"):
                continue
            return season, [n]
    m = _EP_PURE.match(base.strip())
    if m:
        n = int(m.group(1))
        if not (1900 <= n <= 2099):
            return season, [n]
    return season, []


# ---------------------------------------------------------------- tv show layer (golden rules)
def looks_like_tv_show_layer(d: Path, video_ext: set[str]) -> bool:
    """1) tvshow.nfo  2) season nfo  3) Season/第X季 sub folder
    4) >=2 videos and at least half parse as episodes.  Otherwise: not a tv show (movie scanner owns it)."""
    try:
        entries = list(os.scandir(d))
    except OSError:
        return False
    video_count = ep_count = 0
    for e in entries:
        name = e.name
        if is_hidden_or_system(name):
            continue
        try:
            is_dir = e.is_dir()
        except OSError:
            continue
        if is_dir:
            if is_season_folder(name):
                return True
            continue
        low = name.lower()
        if low == "tvshow.nfo" or SEASON_NFO_RE.match(name):
            return True
        if is_video(name, video_ext):
            video_count += 1
            if parse_episode(name)[1]:
                ep_count += 1
    return ep_count > 0 and video_count > 1 and ep_count * 2 >= video_count


# ---------------------------------------------------------------- movie names
_YEAR_RE = re.compile(r"[\[(（]?(?<!\d)((?:19|20)\d{2})(?!\d)[\])）]?")
_STOP_RE = re.compile(
    r"(?i)(?<![a-z])(2160p|1080[pi]|720p|576p|480p|4k|uhd|blu-?ray|bdrip|brrip|bdremux|remux|web-?dl|webrip|"
    r"hdtv|hdrip|dvdrip|dvdscr|x26[45]|h\.?26[45]|hevc|avc|xvid|divx|10bit|hdr10?|dolby|atmos|dts(-?hd)?|"
    r"truehd|aac|ac3|e-?ac3|flac|ddp?5\.1|5\.1|7\.1|imax|proper|repack|multi|dual|subbed|chs|cht)(?![a-z])")
_EDITIONS = [
    (re.compile(r"(?i)director'?s[ ._\-]?cut|導演剪輯版|导演剪辑版"), "Director's Cut"),
    (re.compile(r"(?i)extended([ ._\-]?(cut|edition))?|加長版|加长版"), "Extended Edition"),
    (re.compile(r"(?i)unrated|未分級版"), "Unrated"),
    (re.compile(r"(?i)theatrical([ ._\-]?(cut|edition))?"),"Theatrical Edition"),
    (re.compile(r"(?i)remastered|修復版|修复版"), "Remastered"),
    (re.compile(r"(?i)ultimate[ ._\-]?(cut|edition)"), "Ultimate Edition"),
    (re.compile(r"(?i)special[ ._\-]?edition"), "Special Edition"),
]


def apply_bad_words(name: str, bad_words: list[str]) -> str:
    for bw in bad_words:
        try:
            name = re.sub(bw, "", name, flags=re.IGNORECASE)
        except re.error:
            name = name.replace(bw, "")
    return name


def detect_edition(name: str) -> str:
    for rx, label in _EDITIONS:
        if rx.search(name):
            return label
    return ""


def parse_movie_name(name: str, bad_words: list[str], is_file: bool = True,
                     steps: list[str] | None = None) -> tuple[str, int | None]:
    """'(中)戲台2025' -> ('戲台', 2025); 'Blade.Runner.2049.2017.1080p.BluRay' -> ('Blade Runner 2049', 2017).
    If `steps` is given, a plain-language line is appended for every rule that changed the text."""
    note = steps.append if steps is not None else (lambda _: None)
    raw = os.path.splitext(name)[0] if is_file else name
    if is_file and raw != name:
        note(f"去掉副檔名 → 「{raw}」")
    s0 = raw
    raw = STACK_RE.sub("", raw)
    if raw != s0:
        note(f"去掉分段標記 (CD1/part1…) → 「{raw}」")
    s = apply_bad_words(raw, bad_words).strip()
    if s != raw.strip():
        note(f"套用 badWord 規則（設定頁）→ 「{s}」")
    t = re.sub(r"^\[[^\]]*\]\s*", "", s)  # leading [group]
    if t != s:
        note(f"去掉開頭的 [字幕組] → 「{t}」")
    s = re.sub(r"[._]", " ", t)
    if s != t:
        note(f"把 . 和 _ 換成空白 → 「{s}」")
    stop = _STOP_RE.search(s)
    if stop:
        note(f"從畫質/編碼字樣「{stop.group(0)}」開始全部切掉 → 「{s[:stop.start()].strip()}」")
        s = s[:stop.start()]
    year = None
    years = [m for m in _YEAR_RE.finditer(s) if m.start() > 0]
    if years:
        m = years[-1]
        year = int(m.group(1))
        s = s[:m.start()]
        note(f"找到年份 {year}：放進年份欄，片名只留它前面的部分 → 「{s.strip()}」")
    t = s
    for rx, _ in _EDITIONS:
        s = rx.sub("", s)
    if s != t:
        note(f"去掉版本字樣（導演版、加長版…）→ 「{s.strip()}」")
    s = re.sub(r"[\[\](){}（）【】]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -_.,")
    if not s:
        s = re.sub(r"\s+", " ", re.sub(r"[._]", " ", raw)).strip()
        note("規則把名稱全刪光了，改用原始名稱")
    return s, year


def show_name_from_files(filenames: list[str], bad_words: list[str]) -> tuple[str | None, int | None, str | None]:
    """TV show title/year from the episode FILE names (the part before S01E02 / 第3集 / - 07):
    the most common parsed title wins. Returns (title, year, a sample file) or (None, None, None)."""
    from collections import Counter
    seen: dict[str, tuple[str, int | None, str]] = {}
    votes: Counter = Counter()
    for fn in filenames:
        pre = episode_prefix(fn)
        if not pre:
            continue
        t, y = parse_movie_name(pre, bad_words, is_file=False)
        if not t:
            continue
        votes[t] += 1
        if t not in seen or (y and not seen[t][1]):
            seen[t] = (t, y, fn)
    if not votes:
        return None, None, None
    return seen[votes.most_common(1)[0][0]]


def stack_base(filename: str) -> str:
    """'Movie CD1.avi' -> 'Movie' (for grouping multi-part movies)."""
    base = os.path.splitext(filename)[0]
    return STACK_RE.sub("", base).lower()
