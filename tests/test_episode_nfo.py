from app import nfo


def test_episode_nfo_hand_edit_keeps_everything_else(tmp_path):
    p = tmp_path / "ep.nfo"
    nfo.write_episode(p, {"title": "舊標題", "showtitle": "某劇", "season": 2, "episode": 3, "plot": "舊簡介",
                          "aired": "2020-01-02", "runtime": 24, "rating": 7.5, "directors": ["甲"], "tmdb_id": 99,
                          "thumb_url": "http://x/y.jpg"})
    nfo.patch(p, {"title": "新標題", "plot": "新簡介", "aired": "2021-05-06", "runtime": 30, "rating": 8.8,
                  "director": ["乙", "丙"], "credits": ["丁"]})
    d = nfo.read(p)
    assert (d["title"], d["plot"], d["premiered"], d["runtime"], d["rating"]) == ("新標題", "新簡介", "2021-05-06", 30, 8.8)
    assert d["directors"] == ["乙", "丙"] and d["writers"] == ["丁"]
    assert (d["season"], d["episode"], d["tmdb_id"]) == (2, 3, 99)          # untouched
    assert "http://x/y.jpg" in p.read_text(encoding="utf-8")                 # untouched tag survives
    nfo.patch(p, {"rating": ""})                                               # cleared rating removes the block
    assert nfo.read(p)["rating"] is None


def test_rating_is_created_when_missing(tmp_path):
    p = tmp_path / "e.nfo"
    nfo.write_episode(p, {"title": "沒評分", "season": 1, "episode": 1})
    nfo.patch(p, {"rating": 6.5})
    assert nfo.read(p)["rating"] == 6.5
