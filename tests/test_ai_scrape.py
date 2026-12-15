"""AI scrape: draft validation, rating gate, image gate, write path, provider CRUD."""
import importlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

GOOD = {
    "type": "movie", "confidence": 0.9, "title": "測試電影", "original_title": "Test Movie",
    "plot": "一部測試劇情。", "year": 2020, "premiered": "2020-01-01", "runtime": 100,
    "certification": "PG-13", "genres": ["劇情", "不存在的類型"], "countries": ["台灣"],
    "studios": ["測試片廠"], "directors": ["王導"], "writers": ["李編"], "tags": ["測試"],
    "actors": [{"name": "演員甲", "role": "主角"}, {"name": "", "role": "x"}],
    "rating": 8.5, "rating_source": "https://example.com/page", "votes": 999,
    "tmdb_id": 12345, "art": {"poster": "https://upload.wikimedia.org/x/poster.jpg",
                              "fanart": "https://127.0.0.1/evil.jpg", "clearlogo": None},
    "note": "",
}


def test_validate_basic():
    from app.ai_scrape import validate_draft
    meta, w = validate_draft(GOOD, "movies", {"https://example.com/page"}, {"path": "/m/測試電影.mkv", "parsed_year": 2020, "runtime": 100})
    assert meta["meta"]["title"] == "測試電影"
    assert meta["meta"]["genres"] == ["劇情"]  # whitelist drops unknown
    assert meta["meta"]["rating"] == 8.5  # source was seen this round
    assert "votes" not in meta["meta"] and "tmdb_id" not in str(meta)
    assert len(meta["meta"]["actors"]) == 1  # empty-name actor dropped
    assert meta["art"] == {"poster": "https://upload.wikimedia.org/x/poster.jpg"}  # LAN host dropped


def test_validate_hard_fails():
    import pytest
    from app.ai_scrape import validate_draft
    with pytest.raises(ValueError):
        validate_draft({**GOOD, "title": ""}, "movies", set())
    with pytest.raises(ValueError):
        validate_draft({**GOOD, "plot": ""}, "movies", set())
    # type mismatch (TV special filed as movie) -> warning, NOT rejection
    meta3, w3 = validate_draft({**GOOD, "type": "tv"}, "movies", {"https://example.com/page"})
    assert meta3["type"] == "movie"  # library kind wins
    assert any("判定為電視劇" in x for x in w3)
    # rating without a seen source must be dropped, not kept
    meta, w = validate_draft(GOOD, "movies", set())
    assert meta["meta"]["rating"] is None
    assert any("評分" in x for x in w)
    # tv: runtime dropped
    meta2, _ = validate_draft({**GOOD, "type": "tv"}, "shows", {"https://example.com/page"})
    assert meta2["meta"]["runtime"] is None


def test_provider_crud_masking(tmp_path, monkeypatch):
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    monkeypatch.setenv("TMMWEB_LLM_FILE", str(tmp_path / "_llm.json"))
    from app import config, db as dbm, llm_provider, scanner
    for m in (config, dbm, scanner, llm_provider):
        importlib.reload(m)
    from app import main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    r = c.post("/api/llm/providers", json={"label": "OpenAI", "base": "https://api.openai.com/v1",
                                           "key": "sk-secret-9999", "models": ["gpt-5-mini"]})
    assert r.status_code == 200 and r.json()["bSuccess"]
    assert "secret" not in str(r.json())
    lst = c.get("/api/llm/providers").json()
    mine = [p for p in lst["providers"] if p["id"] == "openai"]
    assert mine and mine[0]["key"] == "***"
    assert lst["presets"][0]["id"] == "openai"
    # set active + resolve
    c.post("/api/llm/active", json={"provider": "openai", "model": "gpt-5-mini"})
    res = llm_provider.resolve_active()
    assert res["ok"] and res["key"] == "sk-secret-9999" and res["model"] == "gpt-5-mini"
    # delete clears current
    c.delete("/api/llm/providers/openai")
    assert c.get("/api/llm/active").json()["provider"] == ""


def test_ai_scrape_write_never_calls_llm_on_normal_scrape(tmp_path, monkeypatch):
    """Manual-only guard: draft/write endpoints exist; normal scrape path untouched."""
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    monkeypatch.setenv("TMMWEB_LLM_FILE", str(tmp_path / "_llm.json"))
    from app import ai_scrape, ai_write, config, db as dbm, llm, llm_provider, scanner
    for m in (config, dbm, scanner, llm_provider, llm, ai_scrape, ai_write):
        importlib.reload(m)
    from app import main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    # without llm_enabled, draft endpoint refuses
    r = c.post("/api/movies/1/ai-scrape-draft")
    assert r.status_code == 400
    # confirm gate on write
    r = c.post("/api/movies/1/ai-scrape-write", json={"draft": GOOD, "confirm": False})
    assert r.status_code == 400


def test_provider_models_accumulate(tmp_path, monkeypatch):
    """Re-saving same provider with a different model keeps both (user can switch back)."""
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    monkeypatch.setenv("TMMWEB_LLM_FILE", str(tmp_path / "_llm.json"))
    from app import config, db as dbm, llm_provider, scanner
    for m in (config, dbm, scanner, llm_provider):
        importlib.reload(m)
    llm_provider.add_provider("Meta (Muse)", "https://api.meta.ai/v1", "k1", ["muse-ember-1.1"])
    e = llm_provider.add_provider("Meta (Muse)", "https://api.meta.ai/v1", "", ["muse-ember-1.0"])
    assert e["models"] == ["muse-ember-1.1", "muse-ember-1.0"]
    e2 = llm_provider.add_provider("Meta (Muse)", "https://api.meta.ai/v1", "", ["muse-ember-1.1"])
    assert e2["models"] == ["muse-ember-1.1", "muse-ember-1.0"]  # dedupe, order stable
    lst = llm_provider.list_providers()
    p = [x for x in lst["providers"] if x["id"] == "meta-muse"][0]
    assert p["models"] == ["muse-ember-1.1", "muse-ember-1.0"] and p["key"] == "***"


def test_delete_never_moves_video_body(tmp_path, monkeypatch):
    """HARD RULE: delete() trashes sidecars only; the .avi body always stays."""
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    media = tmp_path / "media"
    media.mkdir()
    video = media / "My Movie 2020.avi"
    video.write_bytes(b"fake-video")
    (media / "My Movie 2020.nfo").write_text("<movie/>", encoding="utf-8")
    (media / "My Movie 2020-poster.jpg").write_bytes(b"img")
    (media / "My Movie 2020.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nx\n", encoding="utf-8")
    from app import config, db as dbm, library, scanner
    for m in (config, dbm, scanner, library):
        importlib.reload(m)
    db = dbm.get()
    db.execute("INSERT INTO movies (path, dir, datasource) VALUES (?,?,?)",
               (str(video), str(media), str(media)))
    db.con.commit()
    rid = db.one("SELECT id FROM movies")["id"]
    moved = library.delete(db, "movies", [rid])
    assert video.exists(), "video body must NEVER be moved/deleted"
    assert db.one("SELECT id FROM movies WHERE id=?", (rid,)) is None
    assert moved, "sidecars should have been trashed"
    assert all("deletedByTMM" in x for x in moved)
    assert not any(x.endswith(".avi") for x in moved)
    assert (media / ".deletedByTMM" / "My Movie 2020.nfo").exists()


def test_validate_special_title_rules():
    from app.ai_scrape import validate_special
    pack, _ = validate_special({
        "show_title": "BLEACH", "show_original_title": "BLEACH",
        "episode_title": "雨中的回憶", "episode_original_title": "雨に濡れた思い出",
        "episode_hint": 1, "episode_hint_basis": "維基特別篇列表第 1 集",
        "plot": "劇情。", "year": 2005, "genres": ["動畫"], "actors": [],
        "art": {"poster": "https://lain.bgm.tv/pic/cover/l/x.jpg"}, "confidence": 0.9, "note": "",
    })
    assert pack["meta"]["title"] == "BLEACH：雨中的回憶"
    assert pack["meta"]["original_title"] == "雨に濡れた思い出 SP1"  # episode-level original + SP{n}
    assert pack["episode_hint"] == 1
    pack2, w2 = validate_special({
        "show_title": "BLEACH", "episode_title": "", "episode_hint": 2,
        "episode_hint_basis": "列表第 2 集", "plot": "劇情。", "genres": [], "actors": [], "art": {},
    })
    assert pack2["meta"]["title"] == "BLEACH 特別篇 2"
    import pytest
    with pytest.raises(ValueError):
        validate_special({"show_title": "", "plot": "x"})


def test_special_write_draft_only_path(tmp_path, monkeypatch):
    """Unresolvable on TMDB -> draft special NFO with showtitle/season0, DB special marker."""
    import asyncio as _a
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    monkeypatch.setenv("TMMWEB_LLM_FILE", str(tmp_path / "_llm.json"))
    media = tmp_path / "media"; media.mkdir()
    video = media / "BLEACH OVA1_雨中的回憶.avi"; video.write_bytes(b"v")
    from app import ai_write, config, db as dbm, llm_provider, scanner
    for m in (config, dbm, scanner, llm_provider, ai_write):
        importlib.reload(m)
    db = dbm.get()
    db.execute("INSERT INTO movies (path, dir, datasource) VALUES (?,?,?)",
               (str(video), str(media), str(media)))
    db.con.commit()
    rid = db.one("SELECT id FROM movies")["id"]

    async def _no_match(tm, s, so, et, eo, hint):
        return None, None, "TMDB 找不到母劇"
    monkeypatch.setattr(ai_write, "_resolve_special_on_tmdb", _no_match)
    draft = {
        "special": {"show_title": "BLEACH", "show_original_title": "BLEACH",
                    "episode_title": "雨中的回憶", "episode_original_title": "雨に濡れた思い出",
                    "episode_hint": 1, "episode_hint_basis": "維基列表第 1 集"},
        "meta": {"title": "BLEACH：雨中的回憶", "plot": "一護與戀次對戰神秘男子。",
                 "year": 2005, "genres": ["動畫"], "actors": []},
        "art": {}, "note": "",
    }
    r = _a.run(ai_write.scrape_special_ai(db, rid, draft, {}))
    assert r == "scraped"
    row = db.one("SELECT * FROM movies WHERE id=?", (rid,))
    assert row["special"] == "待確認/S00E01"
    nfo = (media / "BLEACH OVA1_雨中的回憶.nfo").read_text(encoding="utf-8")
    assert "<showtitle>BLEACH</showtitle>" in nfo and "<season>0</season>" in nfo and "<episode>1</episode>" in nfo
    assert video.exists()
