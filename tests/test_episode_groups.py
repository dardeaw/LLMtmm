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


def test_files_after_the_groups_last_episode_continue_in_tmdb_numbering():
    """A community group that lags behind (ends at S34E33) must not leave S34E34/35 unmatched."""
    class Tm:
        async def get(self, path, **params):
            ep = lambda o, n: {"order": o, "season_number": 1, "episode_number": n, "name": f"ep{n}", "overview": "x"}
            return {"groups": [{"order": 1, "name": "Season 01", "episodes": [ep(0, 1), ep(1, 2)]}]}

        async def season(self, tv_id, sn, language=None):
            return {"episodes": [{"season_number": 1, "episode_number": n, "name": f"ep{n}", "air_date": "2020-01-0%d" % n} for n in (1, 2, 3, 4)] +
                    [{"season_number": 1, "episode_number": 5, "name": "future", "air_date": "2999-01-01"}]}

    m = scrape.EpisodeMatcher(Tm(), {"id": 1, "seasons": [{"season_number": 1}]}, "group:abc")
    asyncio.run(m.prepare({1}))
    te, how = asyncio.run(m.match(1, 3, "x.mkv"))
    assert (te["name"], how) == ("ep3", "接續")
    te, how = asyncio.run(m.match(1, 4, "x.mkv"))
    assert te["name"] == "ep4"
    te, how = asyncio.run(m.match(1, 5, "x.mkv"))          # TMDB only has a far-future placeholder there
    assert te is None
    te, how = asyncio.run(m.match(2, 3, "x.mkv", title_fallback=False))   # other seasons are not continued
    assert te is None
