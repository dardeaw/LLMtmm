"""API-level checks: ignore flag survives rescans and is excluded from bulk batches; folder picker stays in bounds."""
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_leading_number_is_not_an_episode(tmp_path):
    """「亂馬½ 劇場 3集」: 01/02/03-prefixed movies (no NFO) must not be taken as a 3-episode show."""
    from app import detect
    d = tmp_path / "亂馬½ 劇場 3集"
    d.mkdir()
    for n in ("01  亂馬½：中國寢崑崙大決戰！", "02 亂馬½：決戰桃幻鄉！", "[03] 亂馬½：超無差別決戰"):
        (d / f"{n}.mp4").write_bytes(b"")
        assert detect.parse_episode(f"{n}.mp4")[1] == []
    assert not detect.looks_like_tv_show_layer(d, {".mp4"})
    # still episodes: bare number name, explicit markers, numbers after the title
    assert detect.parse_episode("01.mkv")[1] == [1]
    assert detect.parse_episode("S01E05 標題.mkv")[1] == [5]
    assert detect.parse_episode("第12集 標題.mkv")[1] == [12]
    assert detect.parse_episode("[Group] 鬼滅之刃 - 07 [1080p].mkv")[1] == [7]
    assert detect.parse_episode("灌籃高手 [12].mkv")[1] == [12]


def test_ignore_and_fs(tmp_path, monkeypatch):
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    monkeypatch.setenv("TMMWEB_BROWSE_ROOTS", str(tmp_path / "media"))
    from app import config, db as dbm, scanner
    for m in (config, dbm, scanner):
        importlib.reload(m)
    from app import main
    importlib.reload(main)
    from fastapi.testclient import TestClient

    src = tmp_path / "media" / "電影"
    for n in ("甲片 (2001)", "乙片 (2002)"):
        (src / n).mkdir(parents=True)
        (src / n / f"{n}.mkv").write_bytes(b"")
    config.update({"movie_sources": [str(src)], "video_ext": [".mkv"], "tmdb_key": "x" * 32})
    c = TestClient(main.app)
    scanner.scan_movies(dbm.get())

    items = c.get("/api/movies").json()["items"]
    assert len(items) == 2
    first = items[0]["id"]
    assert c.post("/api/movies/ignore", json={"ids": [first], "ignored": True}).json()["count"] == 1
    r = c.get("/api/movies").json()
    assert [i["id"] for i in r["items"]] != [first] and len(r["items"]) == 1
    assert r["counts"]["ignored"] == 1 and r["counts"]["new"] == 1
    assert c.get("/api/movies?status=ignored").json()["items"][0]["id"] == first
    scanner.scan_movies(dbm.get())  # rescan must not clear the flag
    assert c.get("/api/movies?status=ignored").json()["items"][0]["id"] == first
    c.post("/api/movies/ignore", json={"ids": [first], "ignored": False})
    assert len(c.get("/api/movies").json()["items"]) == 2

    roots = c.get("/api/fs/dirs").json()
    assert roots["parent"] is None and roots["dirs"][0]["path"] == str(tmp_path / "media")
    sub = c.get("/api/fs/dirs", params={"path": str(tmp_path / "media")}).json()
    assert [d["name"] for d in sub["dirs"]] == ["電影"] and sub["parent"] == ""
    assert c.get("/api/fs/dirs", params={"path": str(tmp_path)}).status_code == 400  # outside the roots

    # a scraped show with a new, unscraped episode counts as 未刮削 (list, chips, detail)
    db = dbm.get()
    sid = db.execute("INSERT INTO shows (dir, datasource, status, title) VALUES ('/x/show', '/x', 'scraped', 'S')")
    db.execute("INSERT INTO episodes (show_id, path, season, episode, status) VALUES (?, '/x/show/a S01E01.mkv', 1, 1, 'scraped')", (sid,))
    assert c.get("/api/shows").json()["items"][0]["status"] == "scraped"
    db.execute("INSERT INTO episodes (show_id, path, season, episode, status) VALUES (?, '/x/show/a S01E02.mkv', 1, 2, 'new')", (sid,))
    r = c.get("/api/shows").json()
    assert r["items"][0]["status"] == "new" and r["counts"].get("new") == 1 and not r["counts"].get("scraped")
    assert c.get("/api/shows/%d" % sid).json()["status"] == "new"
    assert main.show_ids_by_status("new") == [sid]
    assert r["items"][0]["seasons"] == [[1, 2, 1]]  # season 1: 2 episodes, 1 scraped

    pv = c.post("/api/settings/rename-sample", json={"template": "${title} (${year})", "kind": "movie"}).json()
    assert pv["result"] == "全面啟動 (2010)"
