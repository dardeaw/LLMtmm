"""Scrape pipeline against a fake TMDB (no network)."""
import asyncio
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

FAKE = {
    "/search/movie": {"results": [{"id": 11, "title": "戲臺", "original_title": "戏台", "release_date": "2025-07-25",
                                   "poster_path": "/p.jpg"}]},
    "/movie/11": {"id": 11, "title": "戲臺", "original_title": "戏台", "release_date": "2025-07-25",
                  "overview": "民國年間", "runtime": 113, "vote_average": 7.3, "vote_count": 47, "imdb_id": "tt999",
                  "genres": [{"name": "喜劇"}], "poster_path": "/p.jpg", "backdrop_path": "/f.jpg",
                  "credits": {"cast": [{"name": "黃渤", "character": "大嗓兒", "id": 1}], "crew": []},
                  "release_dates": {"results": []}},
    "/search/tv": {"results": [{"id": 22, "name": "BLEACH 死神", "original_name": "BLEACH", "first_air_date": "2004-10-05"}]},
    "/tv/22": {"id": 22, "name": "BLEACH 死神", "original_name": "BLEACH", "first_air_date": "2004-10-05",
               "overview": "x", "genres": [], "poster_path": "/tp.jpg", "backdrop_path": None,
               "seasons": [{"season_number": 1, "name": "第 1 季"}], "credits": {}, "external_ids": {}},
    "/tv/22/season/1": {"poster_path": "/s1.jpg", "episodes": [
        {"episode_number": 1, "name": "死神誕生", "id": 501, "still_path": "/e1.jpg", "air_date": "2004-10-05"},
        {"episode_number": 2, "name": "第二集", "id": 502, "still_path": None}]},
}


def test_scrape(tmp_path, monkeypatch):
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    from app import config, db as dbm, nfo, scanner, scrape, tmdb
    for m in (config, dbm, scanner, scrape):
        importlib.reload(m)

    async def fake_get(self, path, **params):
        return FAKE.get(path, {"results": []})

    async def fake_dl(self, path, size="original"):
        return b"\xff\xd8fakejpeg" + path.encode()

    monkeypatch.setattr(tmdb.Tmdb, "get", fake_get)
    monkeypatch.setattr(tmdb.Tmdb, "download", fake_dl)

    mv = tmp_path / "電影" / "(中)戲台2025"
    mv.mkdir(parents=True)
    (mv / "(中)戲台2025.mkv").write_bytes(b"")
    show = tmp_path / "卡通" / "BLEACH 死神" / "Season 1"
    show.mkdir(parents=True)
    (show / "01.mkv").write_bytes(b"")
    (show / "02.mkv").write_bytes(b"")
    config.update({"movie_sources": [str(tmp_path / "電影")], "tv_sources": [str(tmp_path / "卡通")],
                   "tmdb_key": "x" * 32, "video_ext": [".mkv"]})
    db = dbm.DB(tmp_path / "_data" / "t.db")
    scanner.scan_movies(db)
    scanner.scan_tv(db)

    async def run():
        tm = tmdb.Tmdb("x" * 32)
        try:
            mid = db.one("SELECT id FROM movies")["id"]
            sid = db.one("SELECT id FROM shows")["id"]
            return await scrape.scrape_movie(db, tm, mid), await scrape.scrape_show(db, tm, sid)
        finally:
            await tm.close()

    assert asyncio.run(run()) == ("scraped", "scraped")
    info = nfo.read(mv / "(中)戲台2025.nfo")
    assert (info["title"], info["tmdb_id"], info["imdb_id"], info["year"]) == ("戲臺", 11, "tt999", 2025)
    assert (mv / "(中)戲台2025-poster.jpg").is_file() and (mv / "(中)戲台2025-fanart.jpg").is_file()
    sd = show.parent
    assert (sd / "tvshow.nfo").is_file() and (sd / "poster.jpg").is_file() and (sd / "season01-poster.jpg").is_file()
    assert not (sd / "fanart.jpg").exists()  # backdrop_path None -> nothing written
    assert nfo.read(show / "01.nfo")["title"] == "死神誕生"
    assert (show / "01-thumb.jpg").is_file() and not (show / "02-thumb.jpg").exists()
    # re-scan keeps everything as scraped (reads the NFOs we just wrote)
    scanner.scan_movies(db)
    scanner.scan_tv(db)
    assert db.one("SELECT status FROM movies")["status"] == "scraped"
    assert {e["status"] for e in db.query("SELECT status FROM episodes")} == {"scraped"}


GT = {
    "/tv/44": {"id": 44, "name": "七龍珠GT", "original_name": "ドラゴンボールGT", "first_air_date": "1996-02-07",
               "overview": "x", "genres": [], "poster_path": "/p.jpg", "backdrop_path": None, "credits": {}, "external_ids": {},
               "seasons": [{"season_number": 0}, {"season_number": 1}, {"season_number": 2}]},
    "/tv/44/season/0": {"episodes": [{"episode_number": 1, "name": "悟空外傳！勇氣的證明四星球", "id": 900}]},
    "/tv/44/season/1": {"episodes": [{"episode_number": n, "name": f"第一季第{n}話", "id": 100 + n} for n in (1, 2)]},
    "/tv/44/season/2": {"episodes": [{"episode_number": n, "name": f"第二季第{n}話", "id": 200 + n} for n in (1, 2)]},
}


def _setup(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    from app import config, db as dbm, nfo, scanner, scrape, tmdb
    for m in (config, dbm, scanner, scrape):
        importlib.reload(m)

    async def fake_get(self, path, **params):
        return fake.get(path, {"results": []})

    async def fake_dl(self, path, size="original"):
        return b"\xff\xd8" + path.encode()

    monkeypatch.setattr(tmdb.Tmdb, "get", fake_get)
    monkeypatch.setattr(tmdb.Tmdb, "download", fake_dl)
    return config, dbm, nfo, scanner, scrape, tmdb


def test_episode_orders_and_partial(tmp_path, monkeypatch):
    config, dbm, nfo, scanner, scrape, tmdb = _setup(tmp_path, monkeypatch, GT)
    sd = tmp_path / "卡通" / "龍珠GT"
    sd.mkdir(parents=True)
    for n in ("龍珠gt S01e01 a.mkv", "龍珠gt S01e02 b.mkv", "龍珠gt S01e65 (特別版)悟空外傳 勇氣的證明四星球.mkv"):
        (sd / n).write_bytes(b"")
    config.update({"tv_sources": [str(tmp_path / "卡通")], "tmdb_key": "x" * 32, "video_ext": [".mkv"]})
    db = dbm.DB(tmp_path / "_data" / "t.db")
    scanner.scan_tv(db)
    sid = db.one("SELECT id FROM shows")["id"]

    def run(coro_fn):
        async def go():
            tm = tmdb.Tmdb("x" * 32)
            try:
                return await coro_fn(tm)
            finally:
                await tm.close()
        return asyncio.run(go())

    assert run(lambda tm: scrape.scrape_show(db, tm, sid, 44)) == "scraped"
    eps = {int(Path(r["path"]).name.split("e")[1][:2]): r for r in db.query("SELECT * FROM episodes")}
    assert (eps[1]["tmdb_se"], eps[1]["match"]) == ("S01E01", "集數")
    assert (eps[65]["tmdb_se"], eps[65]["match"], eps[65]["status"]) == ("S00E01", "集名", "scraped")  # special by title
    assert (eps[65]["season"], eps[65]["episode"]) == (0, 1)  # TMM: the episode NFO's numbers win after the rescan
    sp = nfo.read(sd / "龍珠gt S01e65 (特別版)悟空外傳 勇氣的證明四星球.nfo")
    assert (sp["season"], sp["episode"]) == (0, 1)
    assert db.one("SELECT tmdb_eps FROM shows")["tmdb_eps"][:1] == [[0, 1, "悟空外傳！勇氣的證明四星球", ""]]

    # partial: only the chosen episode is written, the others keep their NFO untouched
    keep = (sd / "龍珠gt S01e01 a.nfo").stat().st_mtime_ns
    (sd / "龍珠gt S01e02 b.nfo").unlink()
    db.update("episodes", eps[2]["id"], {"status": "new"})
    run(lambda tm: scrape.scrape_show(db, tm, sid, 44, episode_ids={eps[2]["id"]}))
    assert (sd / "龍珠gt S01e02 b.nfo").is_file() and (sd / "龍珠gt S01e01 a.nfo").stat().st_mtime_ns == keep

    # absolute order: file episode 3 = 3rd regular episode overall = S02E01
    m = scrape.EpisodeMatcher(None, GT["/tv/44"], "absolute")
    async def absolute():
        tm = tmdb.Tmdb("x" * 32)
        m.tm = tm
        try:
            await m.prepare({1})
            return await m.match(1, 3, "x S01E03.mkv")
        finally:
            await tm.close()
    te, how = asyncio.run(absolute())
    assert (te["season_number"], te["episode_number"], how) == (2, 1, "集數")


SPECIAL = {
    "/tv/57775": {"id": 57775, "name": "櫻桃小丸子", "original_name": "ちびまる子ちゃん", "overview": "show",
                  "genres": [{"name": "動畫"}], "networks": [], "poster_path": "/show.jpg", "backdrop_path": "/bd.jpg",
                  "credits": {}, "external_ids": {}},
    "/tv/57775/season/0": {"poster_path": "/s0.jpg", "episodes": [
        {"episode_number": 1, "name": "小丸子無所事事的夏天", "air_date": "1991-08-01", "still_path": "/e1.jpg"},
        {"episode_number": 2, "name": "小丸子的新鮮事", "air_date": "1992-01-02", "overview": "新年", "still_path": None}]},
}


def test_scrape_special(tmp_path, monkeypatch):
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    from app import config, db as dbm, nfo, scanner, scrape, tmdb
    for m in (config, dbm, scanner, scrape):
        importlib.reload(m)

    async def fake_get(self, path, **params):
        return SPECIAL.get(path, {"results": []})

    async def fake_dl(self, path, size="original"):
        return b"\xff\xd8" + path.encode()

    monkeypatch.setattr(tmdb.Tmdb, "get", fake_get)
    monkeypatch.setattr(tmdb.Tmdb, "download", fake_dl)
    d = tmp_path / "卡通" / "小丸子特別篇"
    d.mkdir(parents=True)
    (d / "小丸子第二期特別篇2.mkv").write_bytes(b"")
    config.update({"movie_sources": [str(tmp_path / "卡通")], "tmdb_key": "x" * 32, "video_ext": [".mkv"]})
    db = dbm.DB(tmp_path / "_data" / "t.db")
    scanner.scan_movies(db)
    mid = db.one("SELECT id FROM movies")["id"]

    async def run():
        tm = tmdb.Tmdb("x" * 32)
        try:
            lst = await scrape.tv_specials(tm, 57775, "小丸子第二期特別篇2")
            return lst, await scrape.scrape_special(db, tm, mid, 57775, 2)
        finally:
            await tm.close()

    lst, r = asyncio.run(run())
    assert [e["episode"] for e in lst["episodes"]] == [1, 2] and r == "scraped"
    info = nfo.read(d / "小丸子第二期特別篇2.nfo")
    assert info["kind"] == "movie" and info["title"] == "櫻桃小丸子：小丸子的新鮮事" and info["year"] == 1992
    assert info["special"] == "57775/S00E02" and info["tmdb_id"] is None
    assert (d / "小丸子第二期特別篇2-poster.jpg").read_bytes().endswith(b"/s0.jpg")       # special-season poster
    assert (d / "小丸子第二期特別篇2-fanart.jpg").read_bytes().endswith(b"/bd.jpg")       # no still -> backdrop
    scanner.scan_movies(db)  # rescan reads the special NFO back as scraped
    row = db.one("SELECT status, special, title FROM movies")
    assert (row["status"], row["special"], row["title"]) == ("scraped", "57775/S00E02", "櫻桃小丸子：小丸子的新鮮事")
