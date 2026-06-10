"""季度拆分（season_split）与相关路由/检测逻辑的单元测试。

场景原型：《金牌得主》S1 共 13 集，字幕组连续编号发到第 14、15 集
（实为 S2E1、E2）。条目内既有 S1 旧集又有溢出集时应建议拆分而非偏移。
"""

import pytest
from sqlmodel import Session, SQLModel, create_engine

from module.database.bangumi import BangumiDatabase
from module.manager.season_split import (
    build_split_entry,
    fetch_split_poster,
    partition_torrents,
    resolve_split_from_suggestion,
)
from module.models import Bangumi, Torrent
from module.parser.analyser.offset_detector import detect_offset_mismatch
from module.parser.analyser.tmdb_parser import TMDBInfo

engine = create_engine("sqlite://", echo=False)


@pytest.fixture
def db_session():
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    SQLModel.metadata.drop_all(engine)


def make_tmdb(counts: dict[int, int], status: str = "Returning Series") -> TMDBInfo:
    return TMDBInfo(
        id=1,
        title="金牌得主",
        original_title="メダリスト",
        season=[],
        last_season=max(counts) if counts else 0,
        year="2025",
        season_episode_counts=counts,
        series_status=status,
    )


def make_bangumi(**kwargs) -> Bangumi:
    defaults = dict(
        official_title="金牌得主",
        year="2025",
        title_raw="Medalist",
        season=1,
        season_raw="",
        group_name="ANi",
        dpi="1080p",
        source="Baha",
        subtitle="CHT",
        eps_collect=False,
        episode_offset=0,
        season_offset=0,
        filter="",
        rss_link="https://mikanani.me/RSS/test",
        poster_link=None,
        added=True,
        rule_name="Medalist",
        save_path="/downloads/金牌得主 (2025)/Season 1",
    )
    defaults.update(kwargs)
    return Bangumi(**defaults)


class TestDetectorSplitDecision:
    def test_mixed_entry_suggests_split(self):
        # 条目内已有 S1 范围内集数（最早第 1 集）→ 建议拆分
        tmdb = make_tmdb({1: 13, 2: 12})
        suggestion = detect_offset_mismatch(
            parsed_season=1,
            parsed_episode=15,
            tmdb_info=tmdb,
            min_seen_episode=1,
        )
        assert suggestion is not None
        assert suggestion.action == "split"
        assert suggestion.season_offset == 1
        assert suggestion.episode_offset == -13
        assert "拆分" in suggestion.reason

    def test_pure_overflow_entry_suggests_offset(self):
        # 条目内全部是溢出集（从第 14 集开始追）→ 整体偏移即可
        tmdb = make_tmdb({1: 13, 2: 12})
        suggestion = detect_offset_mismatch(
            parsed_season=1,
            parsed_episode=15,
            tmdb_info=tmdb,
            min_seen_episode=14,
        )
        assert suggestion is not None
        assert suggestion.action == "offset"
        assert suggestion.season_offset == 1
        assert suggestion.episode_offset == -13

    def test_no_min_episode_keeps_offset_behavior(self):
        # 不传 min_seen_episode（如 API 的 detect-offset 入口）→ 维持原行为
        tmdb = make_tmdb({1: 13, 2: 12})
        suggestion = detect_offset_mismatch(
            parsed_season=1,
            parsed_episode=15,
            tmdb_info=tmdb,
        )
        assert suggestion is not None
        assert suggestion.action == "offset"

    def test_within_range_no_suggestion(self):
        tmdb = make_tmdb({1: 13, 2: 12})
        suggestion = detect_offset_mismatch(
            parsed_season=1,
            parsed_episode=13,
            tmdb_info=tmdb,
            min_seen_episode=1,
        )
        assert suggestion is None


class TestPartitionTorrents:
    def test_partition_by_boundary(self):
        rows = [
            Torrent(id=i, name=f"[ANi] Medalist - {i:02d} [1080P].mkv")
            for i in range(1, 16)
        ]
        keep, move = partition_torrents(rows, 13)
        assert len(keep) == 13
        assert len(move) == 2
        assert {t.id for t in move} == {14, 15}

    def test_unparsable_rows_stay(self):
        rows = [Torrent(id=1, name="some-random-name.mkv")]
        keep, move = partition_torrents(rows, 13)
        assert len(keep) == 1
        assert not move


class TestResolveSplitFromSuggestion:
    def test_valid_suggestion(self):
        entry = make_bangumi(
            suggested_action="split",
            suggested_season_offset=1,
            suggested_episode_offset=-13,
        )
        assert resolve_split_from_suggestion(entry) == (2, 13)

    def test_non_split_action_rejected(self):
        entry = make_bangumi(
            suggested_action="offset",
            suggested_season_offset=1,
            suggested_episode_offset=-13,
        )
        assert resolve_split_from_suggestion(entry) is None

    def test_missing_offsets_rejected(self):
        entry = make_bangumi(suggested_action="split")
        assert resolve_split_from_suggestion(entry) is None


class TestBuildSplitEntry:
    def test_inherits_identity_and_sets_offset(self):
        entry = make_bangumi()
        new_entry = build_split_entry(entry, 2, 13)
        assert new_entry.title_raw == entry.title_raw
        assert new_entry.group_name == entry.group_name
        assert new_entry.rss_link == entry.rss_link
        assert new_entry.season == 2
        assert new_entry.episode_offset == -13
        assert new_entry.season_offset == 0
        assert new_entry.added is True
        assert new_entry.needs_review is False


class TestFetchSplitPoster:
    """续季条目海报：从溢出集的 Mikan homepage 解析新季海报，失败回落旧海报。"""

    def make_rows(
        self, episodes: list[int], homepage_fmt="https://mikanani.me/Home/Episode/ep{}"
    ):
        return [
            Torrent(
                id=ep,
                name=f"[ANi] Medalist - {ep:02d} [1080P].mkv",
                homepage=homepage_fmt.format(ep),
            )
            for ep in episodes
        ]

    async def test_uses_newest_overflow_homepage(self, monkeypatch):
        seen = []

        async def fake_mikan(homepage):
            seen.append(homepage)
            return "posters/s2.jpg", "金牌得主 第二季"

        monkeypatch.setattr("module.manager.season_split.mikan_parser", fake_mikan)
        entry = make_bangumi(poster_link="posters/s1.jpg")
        rows = self.make_rows([14, 15])
        assert await fetch_split_poster(entry, rows) == "posters/s2.jpg"
        # 优先尝试集数最大的溢出种子
        assert seen[0] == "https://mikanani.me/Home/Episode/ep15"

    async def test_non_mikan_homepage_falls_back(self, monkeypatch):
        async def fake_mikan(homepage):
            raise AssertionError("should not be called")

        monkeypatch.setattr("module.manager.season_split.mikan_parser", fake_mikan)
        entry = make_bangumi(poster_link="posters/s1.jpg")
        rows = self.make_rows([14], homepage_fmt="https://nyaa.si/view/{}")
        rows.append(Torrent(id=15, name="[ANi] Medalist - 15.mkv", homepage=None))
        assert await fetch_split_poster(entry, rows) == "posters/s1.jpg"

    async def test_parser_failure_falls_back(self, monkeypatch):
        async def fake_mikan(homepage):
            raise RuntimeError("network down")

        monkeypatch.setattr("module.manager.season_split.mikan_parser", fake_mikan)
        entry = make_bangumi(poster_link="posters/s1.jpg")
        rows = self.make_rows([14, 15])
        assert await fetch_split_poster(entry, rows) == "posters/s1.jpg"

    async def test_empty_poster_tries_next_candidate(self, monkeypatch):
        async def fake_mikan(homepage):
            if homepage.endswith("ep15"):
                return "", ""
            return "posters/s2.jpg", "金牌得主 第二季"

        monkeypatch.setattr("module.manager.season_split.mikan_parser", fake_mikan)
        entry = make_bangumi(poster_link="posters/s1.jpg")
        rows = self.make_rows([14, 15])
        assert await fetch_split_poster(entry, rows) == "posters/s2.jpg"


class TestMatchTorrentEpisodeRouting:
    """拆分后同名双条目的种子路由：旧季集回旧条目，新季集走续季条目。"""

    @pytest.fixture
    def db(self, db_session):
        import module.database.bangumi as bangumi_db_module

        bangumi_db_module._invalidate_bangumi_cache()
        db = BangumiDatabase(db_session)
        db_session.add(make_bangumi(id=1, season=1, episode_offset=0))
        db_session.add(
            make_bangumi(
                id=2,
                season=2,
                episode_offset=-13,
                save_path="/downloads/金牌得主 (2025)/Season 2",
            )
        )
        db_session.commit()
        yield db
        bangumi_db_module._invalidate_bangumi_cache()

    def test_overflow_episode_routes_to_new_season(self, db):
        matched = db.match_torrent("[ANi] Medalist - 14 [1080P][Baha].mkv")
        assert matched is not None
        assert matched.season == 2

    def test_in_range_episode_routes_to_old_season(self, db):
        # 补发的旧季集（如 v2）不应挂到带 -13 偏移的 S2 条目
        matched = db.match_torrent("[ANi] Medalist - 05v2 [1080P][Baha].mkv")
        assert matched is not None
        assert matched.season == 1

    def test_boundary_episode_routes_to_old_season(self, db):
        # 第 13 集偏移后为 0（非法）→ 归旧条目
        matched = db.match_torrent("[ANi] Medalist - 13 [1080P][Baha].mkv")
        assert matched is not None
        assert matched.season == 1

    def test_unparsable_episode_prefers_higher_season(self, db):
        # 解析不出集数时维持原有「优先更高季度」行为
        matched = db.match_torrent("[ANi] Medalist [1080P][Baha]")
        assert matched is not None
        assert matched.season == 2
