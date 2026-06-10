"""季度拆分（个人定制功能）。

场景：字幕组连续编号的条目在存续期间跨入新季（如《金牌得主》S1 共 13 集，
第 14 集起实为 S2）。此时条目内既有 S1 范围内的旧集又有新季溢出集，条目级
偏移会把旧集也搬进新季（详见 offset_detector 的 split 判定），正确做法是
把溢出集拆分到新的续季条目：

1. 确定拆分边界与目标季度（优先用扫描器存下的建议，否则重查 TMDB）
2. 新建续季条目（season=目标季，episode_offset=-边界），与旧条目共享
   title_raw / RSS，后续种子靠 match_torrent 的集数范围路由自动分流
3. 迁移溢出集种子：DB 行改挂 bangumi_id；qB 侧换 ab:{id} 标签并移动到
   新保存路径（Season X 文件夹），下一轮重命名自动落为新季命名
4. 清除旧条目的 needs_review 标记

旧条目保持原样（S1 已完整），不强制归档。
"""

import logging

from module.conf import settings
from module.database import Database
from module.downloader import DownloadClient
from module.models import Bangumi, Torrent
from module.parser.analyser.mikan_parser import mikan_parser
from module.parser.analyser.raw_parser import raw_parser
from module.parser.analyser.season_rollover import compute_rollover
from module.parser.analyser.tmdb_parser import tmdb_parser

logger = logging.getLogger(__name__)


def parse_raw_episode(torrent_name: str) -> int | None:
    """从种子名解析原始（连续编号）集数，失败返回 None。

    raw_parser 优先；不识别 v2 等变体时回退 torrent_parser 的规则。
    """
    try:
        parsed = raw_parser(torrent_name)
    except Exception:
        parsed = None
    if parsed and parsed.episode:
        return int(parsed.episode)
    try:
        from module.parser.analyser.torrent_parser import torrent_parser

        parsed_file = torrent_parser(torrent_name)
    except Exception:
        return None
    if parsed_file is not None and parsed_file.episode:
        return int(parsed_file.episode)
    return None


def partition_torrents(
    rows: list[Torrent], boundary: int
) -> tuple[list[Torrent], list[Torrent]]:
    """按拆分边界把种子行分为 (保留旧条目, 迁移新条目)。

    集数 > boundary 的迁移；解析不出集数的保守地留在旧条目。
    """
    keep: list[Torrent] = []
    move: list[Torrent] = []
    for row in rows:
        episode = parse_raw_episode(row.name)
        if episode is not None and episode > boundary:
            move.append(row)
        else:
            keep.append(row)
    return keep, move


def build_split_entry(entry: Bangumi, target_season: int, boundary: int) -> Bangumi:
    """构造拆分出的续季条目（不含 save_path，由调用方生成）。"""
    return Bangumi(
        official_title=entry.official_title,
        year=entry.year,
        title_raw=entry.title_raw,
        season=target_season,
        season_raw=entry.season_raw,
        group_name=entry.group_name,
        dpi=entry.dpi,
        source=entry.source,
        subtitle=entry.subtitle,
        eps_collect=entry.eps_collect,
        episode_offset=-boundary,
        season_offset=0,
        filter=entry.filter,
        rss_link=entry.rss_link,
        poster_link=entry.poster_link,
        added=True,
        rule_name=entry.rule_name,
        title_aliases=entry.title_aliases,
    )


async def fetch_split_poster(entry: Bangumi, move_rows: list[Torrent]) -> str:
    """为续季条目获取海报：解析溢出集种子的 Mikan homepage。

    新季在 Mikan 上通常是独立番剧页（带自己的海报），溢出集的 homepage
    正指向该页面。按集数从大到小尝试（越新越可能挂在新季页面下），
    全部失败时回落旧条目海报。
    """
    candidates = sorted(
        (r for r in move_rows if r.homepage and "mikan" in r.homepage),
        key=lambda r: parse_raw_episode(r.name) or 0,
        reverse=True,
    )
    for row in candidates[:3]:
        try:
            poster_link, _ = await mikan_parser(row.homepage)
        except Exception as e:
            logger.debug(
                "[SeasonSplit] Mikan poster lookup failed for %s: %s",
                row.homepage,
                e,
            )
            continue
        if poster_link:
            return poster_link
    return entry.poster_link


def resolve_split_from_suggestion(entry: Bangumi) -> tuple[int, int] | None:
    """从扫描器存下的建议得到 (目标季度, 拆分边界)，无效返回 None。"""
    if (
        entry.suggested_action == "split"
        and entry.suggested_season_offset
        and entry.suggested_episode_offset
    ):
        target_season = entry.season + entry.suggested_season_offset
        boundary = -entry.suggested_episode_offset
        if target_season > entry.season and boundary > 0:
            return target_season, boundary
    return None


async def _resolve_split(entry: Bangumi) -> tuple[int, int] | None:
    """得到 (目标季度, 拆分边界)。建议缺失/无效时重查 TMDB 计算。"""
    resolved = resolve_split_from_suggestion(entry)
    if resolved is not None:
        return resolved
    try:
        tmdb_info = await tmdb_parser(
            entry.official_title, settings.rss_parser.language
        )
    except Exception as e:
        logger.warning("[SeasonSplit] TMDB lookup failed: %s", e)
        return None
    with Database() as db:
        rows = [t for t in db.torrent.search_all() if t.bangumi_id == entry.id]
    episodes = [e for e in (parse_raw_episode(r.name) for r in rows) if e]
    if not episodes:
        return None
    rollover = compute_rollover(entry.season, max(episodes), tmdb_info)
    if rollover is None:
        return None
    target_season, episode_offset = rollover
    return target_season, -episode_offset


async def split_bangumi(bangumi_id: int) -> tuple[bool, str, str]:
    """执行季度拆分。返回 (成功, 中文消息, 英文消息)。"""
    with Database() as db:
        entry = db.bangumi.search_id(bangumi_id)
        if entry is None:
            return (
                False,
                f"未找到番剧 {bangumi_id}",
                f"Bangumi {bangumi_id} not found.",
            )
        db.expunge(entry)
    if (entry.episode_offset or 0) != 0 or (entry.season_offset or 0) != 0:
        return (
            False,
            "条目已配置偏移，不支持自动拆分",
            "Bangumi already has offsets configured, split not supported.",
        )

    split = await _resolve_split(entry)
    if split is None:
        return (
            False,
            "无法确定拆分边界（TMDB 信息不足或无溢出集数）",
            "Cannot determine split boundary (insufficient TMDB info).",
        )
    target_season, boundary = split

    with Database() as db:
        rows = [t for t in db.torrent.search_all() if t.bangumi_id == entry.id]
    _, move_rows = partition_torrents(rows, boundary)

    new_entry = build_split_entry(entry, target_season, boundary)
    new_entry.poster_link = await fetch_split_poster(entry, move_rows)
    async with DownloadClient() as client:
        # 用局部变量保存，避免 commit 后实例过期导致属性不可访问
        save_path = client._gen_save_path(new_entry)
        new_entry.save_path = save_path

        with Database() as db:
            if not db.bangumi.add(new_entry):
                return (
                    False,
                    f"S{target_season} 条目已存在，未执行拆分",
                    f"S{target_season} entry already exists, split aborted.",
                )
            new_id = new_entry.id
            # 溢出集的种子行改挂新条目
            for row in move_rows:
                db_row = db.torrent.search(row.id)
                if db_row:
                    db_row.bangumi_id = new_id
                    db.torrent.session.add(db_row)
            db.torrent.session.commit()

        # qB 侧迁移：换标签 + 移动到新保存路径（文件落位后由重命名周期改名）
        moved_hashes = [r.qb_hash for r in move_rows if r.qb_hash]
        qb = client.client
        try:
            tagged = await qb.get_torrents_by_tag(f"ab:{entry.id}")
        except Exception:
            tagged = []
        for info in tagged:
            episode = parse_raw_episode(info.get("name", ""))
            if (
                episode is not None
                and episode > boundary
                and info["hash"] not in moved_hashes
            ):
                moved_hashes.append(info["hash"])
        if moved_hashes:
            hashes = "|".join(moved_hashes)
            try:
                await qb.torrents_add_tags(hashes, f"ab:{new_id}")
                await qb.torrents_remove_tags(hashes, f"ab:{entry.id}")
                await qb.torrents_set_location(hashes, save_path)
            except Exception as e:
                logger.warning(
                    "[SeasonSplit] qB migration partially failed for %s: %s",
                    entry.official_title,
                    e,
                )

    with Database() as db:
        db.bangumi.clear_needs_review(entry.id)

    logger.info(
        "[SeasonSplit] %s: split S%s entry at episode %s, "
        "created S%s entry (id=%s, offset=%s), moved %s torrents",
        entry.official_title,
        entry.season,
        boundary,
        target_season,
        new_id,
        -boundary,
        len(move_rows),
    )
    return (
        True,
        f"已拆分出 S{target_season} 条目（第 {boundary + 1} 集起，"
        f"迁移 {len(move_rows)} 个种子），文件将在下一轮重命名中归位",
        f"Split S{target_season} entry created "
        f"(from episode {boundary + 1}, {len(move_rows)} torrents moved).",
    )
