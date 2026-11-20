import asyncio

import pytest

from app import agent, llm


def test_fetch_page_refuses_intranet_and_non_http():
    for url in ("http://127.0.0.1:4100/api/settings", "http://192.0.2.10:4100/", "http://localhost/", "file:///etc/passwd", "ftp://x/y"):
        with pytest.raises(PermissionError):
            asyncio.run(agent.fetch_page(url))
    assert not agent._public_host("192.0.2.5") and not agent._public_host("169.254.169.254")


class FakeTm:
    async def search(self, kind, query, year=None, language=None):
        return [{"tmdb_id": 1128973, "title": "スラムダンク 決意の湘北バスケ部", "original_title": "スラムダンク 決意の湘北バスケ部",
                 "year": 1994, "overview": "x" * 300, "score": 0.9}]

    async def get(self, path, **params):
        if path.endswith("/999"):
            from app.tmdb import TmdbError
            raise TmdbError("not found")
        return {"id": int(path.rsplit("/", 1)[1]), "title": "T", "original_title": "T", "release_date": "1994-01-01", "overview": "o"}

    @staticmethod
    def _cand(r, q, y):
        return {"tmdb_id": r["id"], "title": r["title"], "original_title": r["original_title"], "year": 1994, "overview": "", "score": 1.0}


def test_agent_loop_uses_tools_and_drops_invented_ids(monkeypatch):
    replies = iter([
        {"content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "tmdb_search",
                                                                                      "arguments": '{"query":"決意の湘北バスケ部","kind":"movie"}'}}]},
        {"content": '{"candidates":[{"kind":"movie","tmdb_id":1128973,"reason":"片名吻合"},{"kind":"movie","tmdb_id":999,"reason":"瞎掰"},'
                    '{"kind":"tv","tmdb_id":5,"reason":"也許是劇"}],"note":""}'},
    ])
    seen_msgs = []

    async def fake_chat(messages, max_tokens=2000, cfg=None, tools=None):
        seen_msgs.append([m["role"] for m in messages])
        return next(replies)

    monkeypatch.setattr(llm, "chat_message", fake_chat)
    row = {"path": "/m/灌籃高手特別篇/アニメ・スペシャル 決意の湘北バスケ部.mkv", "runtime": 48}
    out = asyncio.run(agent.investigate(row, "movies", "x", FakeTm()))
    assert [c["tmdb_id"] for c in out["results"]] == [1128973]          # the unknown id 999 is dropped
    assert out["results"][0]["verified_seen"] and out["results"][0]["reason"] == "片名吻合"
    assert "tool" in seen_msgs[1]                                       # the tool result went back to the model
    assert any("TMDB 搜尋" in t for t in out["trace"])
    assert "電視劇" in out["note"]                                        # a TV candidate for a movie file is only mentioned
