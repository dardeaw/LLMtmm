"""Run: .venv\\Scripts\\python -m pytest -q tests"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import detect  # noqa: E402

BAD = [r"^(\([一-龥a-za-z0-9]\)\s?)+"]
VEXT = {".mkv", ".mp4", ".avi"}


@pytest.mark.parametrize("name,title,year", [
    ("(中)戲台2025", "戲台", 2025),
    ("(中)劍雨 2010", "劍雨", 2010),
    ("(法)(德)Amelie (2001)", "Amelie", 2001),
    ("(法)(3D)Amelie (2001)", "3D Amelie", 2001),  # TMM's badWord matches 1 char in (), same as TMM
    ("Blade.Runner.2049.2017.1080p.BluRay.x264", "Blade Runner 2049", 2017),
    ("2001 A Space Odyssey (1968)", "2001 A Space Odyssey", 1968),
    ("[Group] Some Movie 2019 WEB-DL", "Some Movie", 2019),
    ("活著", "活著", None),
])
def test_movie_name(name, title, year):
    assert detect.parse_movie_name(name, BAD, is_file=False) == (title, year)


@pytest.mark.parametrize("fn,season,eps", [
    ("JOJO S01E01 侵略者迪奧.MKV", 1, [1]),
    ("Show.s02e05e06.mkv", 2, [5, 6]),
    ("Show 1x03.mkv", 1, [3]),
    ("火影忍者 第12集.mp4", None, [12]),
    ("海賊王 第二十三話.mp4", None, [23]),
    ("某劇 第2季 第五集.mkv", 2, [5]),
    ("[SubGroup] Anime - 07 [1080p].mkv", None, [7]),
    ("Anime EP12.mkv", None, [12]),
    ("05.mkv", None, [5]),
    ("Movie 1920x1080.mkv", None, []),
    ("Blade Runner 2049 (2017).mkv", None, []),
    ("Movie.2019.1080p.mkv", None, []),
])
def test_episode(fn, season, eps):
    assert detect.parse_episode(fn) == (season, eps)


def test_cn2int():
    assert detect.cn2int("十") == 10
    assert detect.cn2int("二十三") == 23
    assert detect.cn2int("一百零五") == 105


def _touch(p: Path):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"")


@pytest.fixture
def tree(tmp_path):
    movies = tmp_path / "電影"
    _touch(movies / "(中)戲台2025" / "(中)戲台2025.mkv")
    _touch(movies / "(中)活著 1994" / "活著.mkv")
    _touch(movies / "(中)活著 1994" / ".@__thumb" / "x.mkv")
    _touch(movies / "Two Movies" / "Alien (1979).mkv")
    _touch(movies / "Two Movies" / "Aliens (1986).mkv")
    _touch(movies / "Stacked (2000)" / "Stacked cd1.avi")
    _touch(movies / "Stacked (2000)" / "Stacked cd2.avi")
    _touch(movies / "MAKEMKV" / "raw.mkv")
    cartoon = tmp_path / "卡通"
    for i in (1, 2, 3):
        _touch(cartoon / "JOJO的奇妙冒險" / "JOJO的奇妙冒險TV" / f"JOJO S01E0{i} 標題.MKV")
    _touch(cartoon / "BLEACH 死神" / "Season 1" / "01.mkv")
    _touch(cartoon / "BLEACH 死神" / "第2季" / "BLEACH 第1集.mkv")
    _touch(cartoon / "名偵探柯南 劇場版 (1997)" / "柯南.mkv")   # movie inside the cartoon source
    return tmp_path


def test_scan(tree, monkeypatch):
    monkeypatch.setenv("TMMWEB_DATA", str(tree / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tree / "_none"))
    import importlib
    from app import config, db as dbm, scanner
    importlib.reload(config)
    importlib.reload(dbm)
    importlib.reload(scanner)
    config.update({"movie_sources": [str(tree / "電影"), str(tree / "卡通")], "tv_sources": [str(tree / "卡通")],
                   "video_ext": sorted(VEXT), "bad_words": BAD})
    db = dbm.DB(tree / "_data" / "t.db")
    scanner.scan_movies(db)
    scanner.scan_tv(db)
    movies = {(m["parsed_title"], m["parsed_year"]) for m in db.query("SELECT * FROM movies")}
    # always parsed from the FILE name, never the folder (so 活著.mkv in 「(中)活著 1994」 has no year)
    assert movies == {("戲台", 2025), ("活著", None), ("Alien", 1979), ("Aliens", 1986), ("Stacked", None),
                      ("柯南", None)}
    m = db.one("SELECT * FROM movies WHERE parsed_title='活著'")
    assert m["title"] == "活著"
    from app import scrape
    assert scrape.default_search_title({**m, "title": "舊的刮削片名"}, "movie") == "活著"  # re-scrape: same rule
    stacked = db.one("SELECT * FROM movies WHERE parsed_title='Stacked'")
    assert len(stacked["parts"]) == 2
    shows = {Path(s["dir"]).name: s["id"] for s in db.query("SELECT * FROM shows")}
    assert set(shows) == {"JOJO的奇妙冒險TV", "BLEACH 死神"}
    eps = db.query("SELECT season, episode FROM episodes WHERE show_id=? ORDER BY season, episode",
                   (shows["BLEACH 死神"],))
    assert [(e["season"], e["episode"]) for e in eps] == [(1, 1), (2, 1)]


def test_tv_season_folders_group_and_name_from_files(tmp_path, monkeypatch):
    """東京喰種/東京食種Season 1..3 (each with its own tvshow.nfo) is ONE show; name comes from episode files."""
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    import importlib
    from app import config, db as dbm, detect, scanner
    for m in (config, dbm, scanner):
        importlib.reload(m)
    root = tmp_path / "卡通"
    for s in (1, 2, 3):
        sd = root / "東京喰種" / f"東京食種Season {s}"
        for e in (1, 2):
            _touch(sd / f"東京喰種S0{s}E0{e}.mkv")
        (sd / "tvshow.nfo").write_text("<tvshow><title>東京喰種</title><uniqueid type='tmdb'>61374</uniqueid></tvshow>",
                                       encoding="utf-8")
    for e in (37, 38):
        _touch(root / "全職獵人" / "獵人TV 1-148" / f"全職獵人(2011) S02E{e}.mp4")
    config.update({"tv_sources": [str(root)], "movie_sources": [], "video_ext": [".mkv", ".mp4"]})
    db = dbm.DB(tmp_path / "_data" / "t.db")
    scanner.scan_tv(db)
    shows = {Path(s["dir"]).name: s for s in db.query("SELECT * FROM shows")}
    assert set(shows) == {"東京喰種", "獵人TV 1-148"}
    tg = shows["東京喰種"]
    assert tg["status"] == "scraped" and tg["tmdb_id"] == 61374  # borrowed from a season folder's tvshow.nfo
    eps = db.query("SELECT season, episode FROM episodes WHERE show_id=? ORDER BY season, episode", (tg["id"],))
    assert [(e["season"], e["episode"]) for e in eps] == [(1, 1), (1, 2), (2, 1), (2, 2), (3, 1), (3, 2)]
    hh = shows["獵人TV 1-148"]
    assert (hh["parsed_title"], hh["parsed_year"]) == ("全職獵人", 2011)
    assert detect.episode_prefix("01.mkv") is None and detect.season_from_folder("BLEACH 第2季") == 2


def test_render_and_sidecars(tmp_path):
    from app import renamer
    t = "${title}${ - ,edition,} (${year}) ${videoFormat} ${audioCodec}"
    assert renamer.render(t, {"title": "戲臺", "year": 2025}) == "戲臺 (2025)"
    assert renamer.render(t, {"title": "A: B", "year": 1, "edition": "Extended Edition", "videoFormat": "1080p"}) \
        == "A - B - Extended Edition (1) 1080p"  # TMM renamerColonReplacement "-"
    assert renamer.render("${title;first}/${title}", {"title": "2012"}) == "#2012"  # first-char renderer, / dropped
    for n in ("M.mkv", "M.nfo", "M-poster.jpg", "M.zh.srt", "M-320-10.bif", "M 2.mkv", "M 2.nfo"):
        (tmp_path / n).write_bytes(b"")
    assert sorted(renamer._sidecars(tmp_path, "M", "M.mkv")) == ["M-320-10.bif", "M-poster.jpg", "M.nfo", "M.zh.srt"]


def test_nfo_roundtrip(tmp_path):
    from app import nfo
    p = tmp_path / "x.nfo"
    nfo.write_movie(p, {"title": "戲臺", "original_title": "戏台", "year": 2025, "tmdb_id": 123, "imdb_id": "tt1",
                        "genres": ["劇情"], "rating": 7.3, "plot": "a<b&c"})
    d = nfo.read(p)
    assert (d["title"], d["year"], d["tmdb_id"], d["imdb_id"], d["genres"], d["plot"]) == \
        ("戲臺", 2025, 123, "tt1", ["劇情"], "a<b&c")


def test_score():
    from app.tmdb import score
    assert score("戲台", 2025, "戲臺", "戏台", 2025) >= 0.75
    assert score("Alien", 1979, "Aliens", "Aliens", 1986) < 0.75
