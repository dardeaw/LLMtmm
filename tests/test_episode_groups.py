import asyncio

from app import scrape


class FakeTmdb:
    async def get(self, path, **params):
        assert path.startswith("/tv/episode_group/")
        ep = lambda o, n: {"order": o, "season_number": 1, "episode_number": n, "name": f"ep{n}", "overview": "x"}
        return {"groups": [
            {"order": 0, "name": "Specials", "episodes": [ep(0, 9001)]},
            {"order": 1, "name": "Season 01", "episodes": [ep(0, 1), ep(1, 2)]},
            {"order": 2, "name": "Season 02", "episodes": [ep(0, 3), ep(1, 4)]},
        ]}


def test_group_season_number_ignores_leading_specials_group():
    """S01 must be the first NON-special group even when a Specials group sorts first (it used to become S02)."""
    m = scrape.EpisodeMatcher(FakeTmdb(), {"id": 1, "seasons": []}, "group:abc")
    asyncio.run(m.prepare({1, 2}))
    assert m.group[(1, 1)]["name"] == "ep1"
    assert m.group[(2, 2)]["name"] == "ep4"
    assert m.group[(0, 1)]["name"] == "ep9001"
