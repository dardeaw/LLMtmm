"""TMM behaviours added in the parity pass (no network)."""
import asyncio
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    from app import config, db as dbm, library, nfo, renamer, scanner, scrape, tmdb
    for m in (config, dbm, scanner, scrape, renamer, library):
        importlib.reload(m)
    return config, dbm, library, nfo, renamer, scanner, scrape, tmdb


def test_episode_parsing():
    from app import detect
    assert detect.parse_episode("海賊王 SP01.mkv", specials=True) == (0, [1])
    assert detect.parse_episode("海賊王 SP01.mkv")[1] == []          # not used to decide tv vs movie
    assert detect.parse_episode("Show S01E01-03.mkv") == (1, [1, 2, 3])
    assert detect.parse_episode("Show S01E01-E04.mkv") == (1, [1, 2, 3, 4])
    assert detect.parse_episode("Show S01E05 - 12 Days.mkv") == (1, [5])  # a title, not a range
    assert detect.season_from_folder("SP") == 0 and detect.season_from_folder("特典") == 0
    assert not detect.is_season_folder("SP")


def test_specials_folder_and_uncategorized(tmp_path, monkeypatch):
    config, dbm, *_ , scanner, scrape, tmdb = _env(tmp_path, monkeypatch)
    sd = tmp_path / "卡通" / "海賊王"
    (sd / "SP").mkdir(parents=True)
    for n in ("海賊王 第01集.mkv", "海賊王 第02集.mkv", "海賊王 劇場版預告.mkv"):
        (sd / n).write_bytes(b"")
    (sd / "SP" / "海賊王 SP03.mkv").write_bytes(b"")
    (sd / "SP" / "番外.mkv").write_bytes(b"")
    config.update({"tv_sources": [str(tmp_path / "卡通")], "video_ext": [".mkv"]})
    db = dbm.DB(tmp_path / "_data" / "t.db")
    scanner.scan_tv(db)
    got = {Path(r["path"]).name: (r["season"], r["episode"]) for r in db.query("SELECT * FROM episodes")}
    assert got["海賊王 SP03.mkv"] == (0, 3)
    assert got["番外.mkv"] == (0, -1) or got["番外.mkv"] == (-1, -1)
    assert got["海賊王 劇場版預告.mkv"] == (-1, -1)   # uncategorized, kept (TMM), not dropped


def test_offline_source_is_not_wiped(tmp_path, monkeypatch):
    config, dbm, *_ , scanner, scrape, tmdb = _env(tmp_path, monkeypatch)
    src = tmp_path / "電影"
    (src / "A (2001)").mkdir(parents=True)
    (src / "A (2001)" / "A (2001).mkv").write_bytes(b"")
    config.update({"movie_sources": [str(src)], "video_ext": [".mkv"]})
    db = dbm.DB(tmp_path / "_data" / "t.db")
    scanner.scan_movies(db)
    assert db.one("SELECT COUNT(*) n FROM movies")["n"] == 1
    (src / "A (2001)" / "A (2001).mkv").unlink()
    (src / "A (2001)").rmdir()        # mount point empty = unmounted share
    st = scanner.scan_movies(db)
    assert st["missing_sources"] == [str(src)] and db.one("SELECT COUNT(*) n FROM movies")["n"] == 1


def test_nfo_keeps_unmanaged_tags_and_edit_patches(tmp_path, monkeypatch):
    config, dbm, library, nfo, *_ = _env(tmp_path, monkeypatch)
    p = tmp_path / "M.nfo"
    p.write_text("""<?xml version="1.0" encoding="UTF-8"?>
<movie><title>舊</title><edition>NONE</edition><watched>true</watched><playcount>2</playcount>
<tag>收藏</tag><dateadded>2020-01-02 03:04:05</dateadded>
<actor><name>周星馳</name><role>阿星</role></actor><set><name>系列</name></set></movie>""", encoding="utf-8")
    assert nfo.read(p)["edition"] == ""             # TMM enum NONE is no edition
    nfo.write_movie(p, {"title": "新", "tmdb_id": 1})
    r = nfo.read(p)
    assert (r["title"], r["watched"], r["tags"], r["dateadded"]) == ("新", 1, ["收藏"], "2020-01-02 03:04:05")
    # manual edit: only the edited tag changes
    nfo.write_movie(p, {"title": "新", "tmdb_id": 1, "actors": [{"name": "周星馳", "role": "阿星"}], "collection": "系列"})
    nfo.patch(p, {"title": "改過", "genre": ["喜劇", "動作"]})
    r = nfo.read(p)
    assert r["title"] == "改過" and r["actors"][0]["name"] == "周星馳" and r["collection"] == "系列"
    assert r["genres"] == ["喜劇", "動作"]


def test_multi_episode_nfo(tmp_path):
    from app import nfo
    p = tmp_path / "S01E01E02.nfo"
    nfo.write_episodes(p, [{"title": "一", "season": 1, "episode": 1}, {"title": "二", "season": 1, "episode": 2}])
    assert [b["episode"] for b in nfo.read_all_episodes(p)] == [1, 2]


def test_id_lookup_and_tie(tmp_path, monkeypatch):
    config, dbm, library, nfo, renamer, scanner, scrape, tmdb = _env(tmp_path, monkeypatch)
    calls = []

    async def fake_get(self, path, **params):
        calls.append(path)
        if path == "/movie/603":
            return {"id": 603, "title": "駭客任務", "release_date": "1999-03-30"}
        if path == "/find/tt0133093":
            return {"movie_results": [{"id": 603}]}
        if path == "/search/movie":
            return {"results": [{"id": 1, "title": "雙胞胎", "release_date": "2000-01-01"},
                                {"id": 2, "title": "雙胞胎", "release_date": "2000-05-01"}]}
        return {}
    monkeypatch.setattr(tmdb.Tmdb, "get", fake_get)

    async def go():
        tm = tmdb.Tmdb("x" * 32)
        try:
            a = await tm.search("movie", "tmdb:603")
            b = await tm.search("movie", "https://www.imdb.com/title/tt0133093/")
            c = await scrape._pick(tm, "movie", {"parsed_title": "雙胞胎", "parsed_year": 2000, "path": "x.mkv"})
            return a, b, c
        finally:
            await tm.close()
    a, b, (tid, msg) = asyncio.run(go())
    assert a[0]["tmdb_id"] == 603 and a[0]["score"] == 1.0 and b[0]["tmdb_id"] == 603
    assert tid is None and "分數相同" in msg   # TMM never auto-picks a tie


def test_show_rename_folders(tmp_path, monkeypatch):
    config, dbm, library, nfo, renamer, scanner, scrape, tmdb = _env(tmp_path, monkeypatch)
    src = tmp_path / "卡通"
    sd = src / "bleach亂七八糟"
    sd.mkdir(parents=True)
    for n in ("BLEACH S01E01.mkv", "BLEACH S01E01.nfo", "BLEACH S01E02E03.mkv", "BLEACH S00E01.mkv"):
        (sd / n).write_bytes(b"")
    config.update({"tv_sources": [str(src)], "video_ext": [".mkv"]})
    db = dbm.DB(tmp_path / "_data" / "t.db")
    scanner.scan_tv(db)
    sh = db.one("SELECT * FROM shows")
    db.update("shows", sh["id"], {"title": "BLEACH 死神", "year": 2004})
    sh = db.one("SELECT * FROM shows")
    eps = db.query("SELECT * FROM episodes WHERE show_id=?", (sh["id"],))
    for e in eps:
        db.update("episodes", e["id"], {"title": f"t{e['episode']}"})
    eps = db.query("SELECT * FROM episodes WHERE show_id=?", (sh["id"],))
    p = renamer.preview_show(sh, eps)
    assert not p["error"] and p["dir_op"][1] == str(src / "BLEACH 死神 (2004)")
    names = {Path(a).name: str(Path(b).relative_to(src)) for a, b in p["ops"]}
    assert names["BLEACH S01E01.mkv"] == str(Path("BLEACH 死神 (2004)/Season 1/BLEACH 死神 - S01E01 - t1.mkv"))
    assert names["BLEACH S01E01.nfo"].endswith("S01E01 - t1.nfo")
    assert names["BLEACH S01E02E03.mkv"].endswith("BLEACH 死神 - S01E02 S01E03 - t2.mkv")   # REPEAT style
    assert names["BLEACH S00E01.mkv"].startswith(str(Path("BLEACH 死神 (2004)/Specials")))
    r = renamer.apply_show(db, sh, eps, log := [])
    assert not r["error"] and (src / "BLEACH 死神 (2004)" / "Season 1" / "BLEACH 死神 - S01E01 - t1.mkv").is_file()
    renamer.save_history(log)
    u = renamer.undo(db)
    assert not u["errors"] and (sd / "BLEACH S01E01.mkv").is_file() and not (src / "BLEACH 死神 (2004)").exists()
    assert db.one("SELECT dir FROM shows")["dir"] == str(sd)


def test_certification_large():
    from app import certs
    assert certs.format_cert("US", "PG-13") == "US:PG-13 / US:Rated PG-13"      # real TMM output in the library
    assert certs.format_cert("US", "R") == "US:R / US:Rated R"
    assert certs.format_cert("US", "TV-14") == "US:TV-14"
    assert certs.format_cert("US", "NR") == "NR" and certs.format_cert("US", "") == ""
    assert certs.format_cert("GB", "15").startswith("UK:15")
    assert certs.format_cert("US", "PG-13", "SHORT") == "PG-13" and certs.format_cert("US", "R", "MEDIUM") == "US: R"
    assert certs.format_cert("US", "Weird") == "Weird"                           # unknown -> unchanged


def test_season_edit_survives_rescan(tmp_path, monkeypatch):
    config, dbm, library, nfo, renamer, scanner, scrape, tmdb = _env(tmp_path, monkeypatch)
    sd = tmp_path / "卡通" / "Show"
    (sd / "Season 1").mkdir(parents=True)
    (sd / "Season 1" / "Show S01E01.mkv").write_bytes(b"")
    config.update({"tv_sources": [str(tmp_path / "卡通")], "video_ext": [".mkv"]})
    db = dbm.DB(tmp_path / "_data" / "t.db")
    scanner.scan_tv(db)
    sh = db.one("SELECT * FROM shows")
    p = library.nfo_path("shows", sh)
    nfo.write_tvshow(p, {"title": "Show", "season_names": {1: "原名"}, "tmdb_id": 5})
    nfo.patch(p, {"namedseason:1": "我改的名字", "seasonplot:1": "第一季簡介"})
    scanner.rescan_show(db, sh["id"])
    sm = db.one("SELECT season_meta FROM shows")["season_meta"]
    assert sm["1"] == {"name": "我改的名字", "plot": "第一季簡介"}
    # a re-scrape that does not select season names keeps the hand-edited ones
    assert nfo.read(p)["season_names"] == {1: "我改的名字"}
    nfo.patch(p, {"namedseason:1": None})
    assert nfo.read(p)["season_names"] == {}


def test_movie_set_files(tmp_path, monkeypatch):
    config, dbm, library, nfo, renamer, scanner, scrape, tmdb = _env(tmp_path, monkeypatch)
    from app import sets
    importlib.reload(sets)
    FAKE = {"/collection/2344": {"name": "駭客任務：系列", "overview": "系列簡介", "poster_path": "/p.jpg", "backdrop_path": "/b.jpg"},
            "/collection/2344/images": {"posters": [{"file_path": "/p.jpg", "iso_639_1": "en", "vote_average": 5, "width": 1}],
                                         "backdrops": [{"file_path": "/b.jpg", "iso_639_1": None, "vote_average": 5, "width": 1}],
                                         "logos": [{"file_path": "/l.png", "iso_639_1": "en", "vote_average": 5, "width": 1}]}}

    async def fake_get(self, path, **params):
        return FAKE.get(path, {})

    async def fake_dl(self, path, size="original"):
        return b"IMG" + path.encode()
    monkeypatch.setattr(tmdb.Tmdb, "get", fake_get)
    monkeypatch.setattr(tmdb.Tmdb, "download", fake_dl)
    src = tmp_path / "電影"
    for n in ("駭客任務 1999", "駭客任務2 2003"):
        (src / n).mkdir(parents=True)
        (src / n / f"{n}.mkv").write_bytes(b"")
    config.update({"movie_sources": [str(src)], "video_ext": [".mkv"], "movie_art": ["poster", "fanart", "clearlogo"]})
    db = dbm.DB(tmp_path / "_data" / "t.db")
    scanner.scan_movies(db)
    for r in db.query("SELECT id FROM movies"):
        db.update("movies", r["id"], {"collection": "駭客任務：系列", "collection_id": 2344})

    async def go():
        tm = tmdb.Tmdb("x" * 32)
        try:
            return await sets.write_set(db, tm, 2344)
        finally:
            await tm.close()
    r = asyncio.run(go())                                    # no data folder: movieset-*.jpg next to each movie
    assert (src / "駭客任務 1999" / "movieset-poster.jpg").read_bytes() == b"IMG/p.jpg"
    assert (src / "駭客任務2 2003" / "movieset-clearlogo.png").is_file() and not list(src.rglob("*.nfo"))
    folder = tmp_path / "sets"
    config.update({"movieset_data_folder": str(folder)})     # with a data folder: Kodi style + NFO
    r = asyncio.run(go())
    assert (folder / "駭客任務：系列" / "poster.jpg").is_file()
    info = (folder / "駭客任務：系列" / "駭客任務：系列.nfo").read_text(encoding="utf-8")
    assert "<collection>" in info and "<title>駭客任務：系列</title>" in info and "系列簡介" in info
