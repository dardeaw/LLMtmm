"""TMM 「電影系列」 management: set entity, rename/merge -> member NFOs, members, create/delete (no network)."""
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _lib(tmp_path, monkeypatch, names=("A 2001", "B 2003", "C 2005")):
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    from app import config, db as dbm, library, nfo, scanner, sets
    for m in (config, dbm, scanner, library, sets):
        importlib.reload(m)
    src = tmp_path / "電影"
    for n in names:
        (src / n).mkdir(parents=True)
        (src / n / f"{n}.mkv").write_bytes(b"")
    config.update({"movie_sources": [str(src)], "video_ext": [".mkv"]})
    db = dbm.DB(tmp_path / "_data" / "t.db")
    scanner.scan_movies(db)
    return db, src, nfo, library, sets, scanner


def _nfo(src, n):
    p = src / n / f"{n}.nfo"
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def _ids(db):
    return {r["parsed_title"]: r["id"] for r in db.query("SELECT id, parsed_title FROM movies")}


def test_create_assign_rename_and_delete(tmp_path, monkeypatch):
    db, src, nfo, library, sets, scanner = _lib(tmp_path, monkeypatch)
    ids = _ids(db)
    s = sets.create_set(db, "原系列", [ids["A"], ids["B"]], tmdb_id=77, plot="簡介")
    out = sets.list_sets(db)
    assert [x["name"] for x in out] == ["原系列"] and len(out[0]["movies"]) == 2 and out[0]["tmdb_id"] == 77
    t = _nfo(src, "A 2001")
    assert "<name>原系列</name>" in t and "<overview>簡介</overview>" in t and "tmdbset" in t

    # rename: every member NFO + DB follows (this is what Emby / Kodi read)
    r = sets.update_set(db, s["id"], {"title": "新系列", "plot": "新簡介"})
    assert r["movies"] == 2 and r["name"] == "新系列"
    assert "<name>新系列</name>" in _nfo(src, "B 2003") and "原系列" not in _nfo(src, "B 2003")
    assert "<overview>新簡介</overview>" in _nfo(src, "B 2003")
    assert {m["collection"] for m in db.query("SELECT collection FROM movies WHERE collection IS NOT NULL")} == {"新系列"}
    scanner.scan_movies(db)  # NFO is the truth: a rescan must not lose the set
    assert [x["name"] for x in sets.list_sets(db)] == ["新系列"]

    # members: add C, remove A
    sets.set_members(db, s["id"], [ids["C"]], [ids["A"]])
    assert "<set>" not in _nfo(src, "A 2001") and "<name>新系列</name>" in _nfo(src, "C 2005")
    assert sorted(m["title"] or "" for m in sets.list_sets(db)[0]["movies"]) == sorted(
        r["title"] or "" for r in db.query("SELECT title FROM movies WHERE collection='新系列'"))

    # delete: members leave the set, NFO has no <set>
    sets.delete_set(db, s["id"])
    assert sets.list_sets(db) == [] and "<set>" not in _nfo(src, "C 2005")


def test_rename_onto_existing_set_merges(tmp_path, monkeypatch):
    db, src, nfo, library, sets, scanner = _lib(tmp_path, monkeypatch)
    ids = _ids(db)
    a = sets.create_set(db, "系列甲", [ids["A"]], tmdb_id=5)
    b = sets.create_set(db, "系列乙", [ids["B"], ids["C"]])
    r = sets.update_set(db, b["id"], {"title": "系列甲"})
    assert r["merged"] == "系列甲"
    out = sets.list_sets(db)
    assert len(out) == 1 and len(out[0]["movies"]) == 3 and out[0]["tmdb_id"] == 5
    assert "<name>系列甲</name>" in _nfo(src, "B 2003") and "tmdbset" in _nfo(src, "B 2003")
    assert a["id"] != b["id"]


def test_name_follows_set_by_tmdb_id(tmp_path, monkeypatch):
    """A movie whose NFO still has TMDB's name but the set's id is listed under the (renamed) set; fix_names
    rewrites it. find_set looks the id up first, then the name (MovieList.findMovieSet)."""
    db, src, nfo, library, sets, scanner = _lib(tmp_path, monkeypatch)
    ids = _ids(db)
    s = sets.create_set(db, "自訂名稱", [ids["A"]], tmdb_id=9)
    db.update("movies", ids["B"], {"collection": "TMDB Collection", "collection_id": 9})
    out = sets.list_sets(db)
    assert len(out) == 1 and len(out[0]["movies"]) == 2 and out[0]["name"] == "自訂名稱"
    assert sets.find_set(db, "TMDB Collection", 9)["id"] == s["id"]
    assert sets.fix_names(db) == 1
    assert "<name>自訂名稱</name>" in _nfo(src, "B 2003")


def test_locked_movie_keeps_its_set(tmp_path, monkeypatch):
    db, src, nfo, library, sets, scanner = _lib(tmp_path, monkeypatch)
    ids = _ids(db)
    s = sets.create_set(db, "甲", [ids["A"], ids["B"]])
    db.update("movies", ids["B"], {"locked": 1})
    r = sets.update_set(db, s["id"], {"title": "乙"})
    assert r["movies"] == 1 and r["skipped_locked"] == 1
    assert "<name>乙</name>" in _nfo(src, "A 2001") and "<name>甲</name>" in _nfo(src, "B 2003")
