"""季度翻转检测（个人定制功能）。

字幕组对续作常用连续编号且不带季度标记（如「金牌得主 - 14」），raw_parser
只能解析出 S1E14。本模块用 TMDB 的每季集数表把越界集数翻转到正确季度：
S1E14 且 S1 只有 13 集、存在 S2 时 → season=2, episode_offset=-13，
重命名时 E14 即落为 Season 2 的第 1 集。

仅在解析建档入口调用（新番剧首次入库），TMDB 查询有内存缓存。
查不到 TMDB 或集数未越界时保持原样，不做任何猜测。
"""

import logging

from module.conf import settings
from module.models import Bangumi
from module.parser.analyser.raw_parser import raw_parser
from module.parser.analyser.tmdb_parser import TMDBInfo, tmdb_parser

logger = logging.getLogger(__name__)


def compute_rollover(
    parsed_season: int, parsed_episode: int, tmdb_info: TMDBInfo | None
) -> tuple[int, int] | None:
    """计算季度翻转。

    返回 (真实季度, episode_offset)；无需调整时返回 None。
    只有当前季集数确定（>0）、被解析集数超出、且 TMDB 存在下一季时才翻转，
    支持跨多季（如 S1E40 翻到 S3）。
    """
    counts = tmdb_info.season_episode_counts if tmdb_info else None
    if not counts or parsed_episode <= 0:
        return None
    season = parsed_season
    cumulative = 0
    while True:
        count = counts.get(season, 0)
        if count <= 0 or parsed_episode - cumulative <= count:
            break
        if (season + 1) not in counts:
            break
        cumulative += count
        season += 1
    if season == parsed_season:
        return None
    return season, -cumulative


async def apply_season_rollover(bangumi: Bangumi, torrent_name: str) -> bool:
    """建档时校正连续编号导致的季度误判，原地修改 bangumi。

    返回是否做了调整。任何一步拿不到可靠信息都保持原样。
    """
    if bangumi.episode_offset:
        return False
    try:
        episode = raw_parser(torrent_name)
    except Exception:
        return False
    if episode is None or not episode.episode:
        return False
    parsed_episode = int(episode.episode)
    if parsed_episode <= 1:
        return False
    try:
        tmdb_info = await tmdb_parser(
            bangumi.official_title, settings.rss_parser.language
        )
    except Exception as e:
        logger.debug(
            "[SeasonRollover] TMDB lookup failed for %s: %s",
            bangumi.official_title,
            e,
        )
        return False
    rollover = compute_rollover(bangumi.season, parsed_episode, tmdb_info)
    if rollover is None:
        return False
    true_season, episode_offset = rollover
    logger.info(
        "[SeasonRollover] %s: parsed S%sE%s exceeds TMDB season length, "
        "mapped to S%s with episode offset %s",
        bangumi.official_title,
        bangumi.season,
        parsed_episode,
        true_season,
        episode_offset,
    )
    bangumi.season = true_season
    bangumi.episode_offset = episode_offset
    return True
