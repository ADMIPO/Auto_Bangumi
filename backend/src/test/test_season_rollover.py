"""季度翻转检测（season_rollover）与磁链工具函数的单元测试。"""

from module.manager.magnet import magnet_hash
from module.parser.analyser.season_rollover import compute_rollover
from module.parser.analyser.tmdb_parser import TMDBInfo


def make_tmdb(counts: dict[int, int]) -> TMDBInfo:
    return TMDBInfo(
        id=1,
        title="金牌得主",
        original_title="メダリスト",
        season=[],
        last_season=max(counts) if counts else 0,
        year="2025",
        season_episode_counts=counts,
    )


class TestComputeRollover:
    def test_episode_within_season_no_change(self):
        tmdb = make_tmdb({1: 13, 2: 13})
        assert compute_rollover(1, 13, tmdb) is None

    def test_continuous_numbering_rolls_to_next_season(self):
        # 金牌得主案例：S1 共 13 集，第 14 集应为 S2E1
        tmdb = make_tmdb({1: 13, 2: 13})
        assert compute_rollover(1, 14, tmdb) == (2, -13)

    def test_rolls_across_multiple_seasons(self):
        tmdb = make_tmdb({1: 12, 2: 12, 3: 12})
        # 第 30 集 = S3E6（偏移 -24）
        assert compute_rollover(1, 30, tmdb) == (3, -24)

    def test_no_next_season_stays_put(self):
        # 集数越界但 TMDB 没有下一季：保持原样（交给 needs_review）
        tmdb = make_tmdb({1: 13})
        assert compute_rollover(1, 14, tmdb) is None

    def test_unknown_season_count_stays_put(self):
        tmdb = make_tmdb({1: 0, 2: 13})
        assert compute_rollover(1, 14, tmdb) is None

    def test_no_tmdb_info(self):
        assert compute_rollover(1, 14, None) is None

    def test_parsed_second_season_within_range(self):
        tmdb = make_tmdb({1: 13, 2: 13})
        assert compute_rollover(2, 5, tmdb) is None


class TestMagnetHash:
    def test_hex_hash(self):
        h = "0123456789abcdef0123456789abcdef01234567"
        assert magnet_hash(f"magnet:?xt=urn:btih:{h}&dn=test") == h

    def test_uppercase_hex_normalized(self):
        h = "0123456789ABCDEF0123456789ABCDEF01234567"
        assert magnet_hash(f"magnet:?xt=urn:btih:{h}") == h.lower()

    def test_base32_hash_converted(self):
        # base32("\x00" * 20) = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
        magnet = "magnet:?xt=urn:btih:" + "A" * 32
        assert magnet_hash(magnet) == "00" * 20

    def test_invalid_link(self):
        assert magnet_hash("https://example.com/not-a-magnet") is None
        assert magnet_hash("magnet:?xt=urn:btih:zzz") is None
