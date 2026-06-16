"""向后补全与弃坑检测（个人定制功能，独立模块以减小 rebase 冲突面）。

- 向后补全（catch-up）：程序停机期间字幕组推送的剧集会滑出 RSS 窗口，
  refresh_rss 永远看不到。这里周期性地走搜索接口（与 eps_complete 相同的
  通道，不受 RSS 窗口限制）重新收集活跃番剧，靠 torrent 表 URL 去重 +
  qB 端 hash 去重避免重复下载。随 ``bangumi_manage.eps_complete`` 开关启用。
- 弃坑检测：番剧超过 STALL_DAYS 天没有新种子入库且未归档/删除时，
  通过现有通知渠道推送提醒，便于及时换字幕组收集。始终启用。

状态保存在 data/catchup_state.json（避免引入数据库迁移）。
"""

import asyncio
import json
import logging
import time
from pathlib import Path

from module.conf import settings
from module.downloader import DownloadClient
from module.models import Bangumi, Notification
from module.notification import NotificationManager
from module.rss import RSSEngine
from module.searcher import SearchTorrent

logger = logging.getLogger(__name__)

STATE_FILE = Path("data/catchup_state.json")
CATCH_UP_INTERVAL_HOURS = 12  # 搜索补全的最小间隔
ACTIVE_WINDOW_DAYS = 90  # 超过该天数无新种子的番剧视为完结，不再参与搜索补全
STALL_DAYS = 14  # 多少天无新种子视为疑似弃坑
STALL_RENOTIFY_DAYS = 14  # 弃坑提醒的重复间隔
SEARCH_COOLDOWN_SECONDS = 2  # 相邻两次搜索请求之间的等待


def _load_state() -> dict:
    try:
        with STATE_FILE.open(encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(state: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with STATE_FILE.open("w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except OSError as e:
        logger.warning("[Catchup] Failed to save state: %s", e)


def _active_bangumi(engine: RSSEngine) -> list[Bangumi]:
    return [b for b in engine.bangumi.search_all() if not b.deleted and not b.archived]


def _torrent_counts(engine: RSSEngine) -> dict[int, int]:
    counts: dict[int, int] = {}
    for torrent in engine.torrent.search_all():
        if torrent.bangumi_id is not None:
            counts[torrent.bangumi_id] = counts.get(torrent.bangumi_id, 0) + 1
    return counts


def check_stalled(
    engine: RSSEngine, state: dict, now: float
) -> list[tuple[Bangumi, int]]:
    """更新各番剧的种子数量快照，返回新触发弃坑提醒的 (番剧, 停更天数) 列表。"""
    bangumi_state: dict = state.setdefault("bangumi", {})
    counts = _torrent_counts(engine)
    alerts: list[tuple[Bangumi, int]] = []
    for bangumi in _active_bangumi(engine):
        if bangumi.id is None:
            continue
        entry: dict = bangumi_state.setdefault(str(bangumi.id), {})
        count = counts.get(bangumi.id, 0)
        if entry.get("torrent_count") != count:
            entry["torrent_count"] = count
            entry["last_change"] = now
            entry["last_notify"] = 0
            continue
        stalled_days = (now - entry.get("last_change", now)) / 86400
        renotify_due = (now - entry.get("last_notify", 0)) >= (
            STALL_RENOTIFY_DAYS * 86400
        )
        if stalled_days >= STALL_DAYS and renotify_due:
            entry["last_notify"] = now
            alerts.append((bangumi, int(stalled_days)))
    return alerts


async def _notify_stalled(alerts: list[tuple[Bangumi, int]]) -> None:
    manager = NotificationManager()
    for bangumi, days in alerts:
        notify = Notification(
            official_title=f"[弃坑预警] {bangumi.official_title} 已 {days} 天无更新",
            season=bangumi.season,
            episode=0,
        )
        try:
            await manager.send_all(notify)
        except Exception as e:
            logger.warning(
                "[Catchup] Failed to send stall alert for %s: %s",
                bangumi.official_title,
                e,
            )
        logger.info(
            "[Catchup] Stall alert: %s (%s days without update)",
            bangumi.official_title,
            days,
        )


def catch_up_targets(engine: RSSEngine, state: dict, now: float) -> list[Bangumi]:
    """筛选参与搜索补全的番剧：活跃、已订阅、且近期仍有更新。"""
    bangumi_state: dict = state.get("bangumi", {})
    targets = []
    for bangumi in _active_bangumi(engine):
        if bangumi.id is None or not bangumi.added or not bangumi.title_raw:
            continue
        entry = bangumi_state.get(str(bangumi.id), {})
        last_change = entry.get("last_change", now)
        if (now - last_change) > ACTIVE_WINDOW_DAYS * 86400:
            continue
        targets.append(bangumi)
    return targets


async def _catch_up(engine: RSSEngine, state: dict, now: float) -> None:
    if now - state.get("last_catch_up", 0) < CATCH_UP_INTERVAL_HOURS * 3600:
        return
    state["last_catch_up"] = now
    targets = catch_up_targets(engine, state, now)
    if not targets:
        return
    logger.info(
        "[Catchup] Searching %s bangumi for episodes missed by the RSS window...",
        len(targets),
    )
    async with DownloadClient() as client, SearchTorrent() as st:
        for bangumi in targets:
            try:
                torrents = await st.search_season(bangumi)
            except Exception as e:
                logger.warning(
                    "[Catchup] Search failed for %s: %s", bangumi.official_title, e
                )
                continue
            if bangumi.filter:
                pattern = engine._get_filter_pattern(bangumi.filter)
                torrents = [t for t in torrents if not pattern.search(t.name)]
            new_torrents = engine.torrent.check_new(torrents)
            if new_torrents:
                # 登记信息（name/url/homepage）来自搜索 feed，与 .torrent 抓取无关，
                # 故无条件入库——与 refresh_rss 一致：add_torrent 的返回值只决定日志，
                # 不影响记账。qB 按 hash 判定重复时返回 False，但内容确已在下，仍应记录，
                # 否则该 URL 永远不进种子表，下轮又被 check_new 当成新种子反复空跑。
                added = await client.add_torrent(new_torrents, bangumi)
                for torrent in new_torrents:
                    torrent.downloaded = True
                    torrent.bangumi_id = bangumi.id
                engine.torrent.add_all(new_torrents)
                logger.info(
                    "[Catchup] Recorded %s missed torrent(s) for %s (qB accepted: %s)",
                    len(new_torrents),
                    bangumi.official_title,
                    added,
                )
            await asyncio.sleep(SEARCH_COOLDOWN_SECONDS)


async def catch_up_and_stall_check() -> None:
    """rss_loop 每轮调用的入口，内部自行节流。"""
    now = time.time()
    state = _load_state()
    try:
        with RSSEngine() as engine:
            alerts = check_stalled(engine, state, now)
            if alerts:
                await _notify_stalled(alerts)
            if settings.bangumi_manage.eps_complete:
                await _catch_up(engine, state, now)
    finally:
        _save_state(state)
