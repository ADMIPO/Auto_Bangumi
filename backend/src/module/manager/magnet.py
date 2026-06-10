"""磁链解析任务流（个人定制功能）。

流程：提交磁链 → 以暂停状态加入 qB 临时分类 → 轮询等待元数据（超时则删除
qB 种子并标记失败）→ 解析种子名 + 文件列表得到番剧信息与覆盖集数（应用
TMDB 季度翻转）→ 与现有条目做冲突检测 → 用户确认动作后执行：

- new      新建条目，整个种子开始下载
- complete 补全：已有集数对应的文件设为不下载（filePrio=0），其余下载
- replace  替换：删除旧条目规则 + 被覆盖集数的旧种子（含文件），新建条目全量下载

任务保存在进程内存中（重启即失效，符合"临时解析任务"的语义）。
整季 RSS 收集的冲突检测与替换/补全也复用本模块逻辑。
"""

import asyncio
import base64
import logging
import re
import time
import uuid
from dataclasses import dataclass, field

from module.conf import settings
from module.database import Database
from module.downloader import DownloadClient
from module.models import Bangumi, Torrent
from module.parser import TitleParser
from module.parser.analyser.raw_parser import raw_parser
from module.parser.analyser.season_rollover import compute_rollover
from module.parser.analyser.tmdb_parser import tmdb_parser

logger = logging.getLogger(__name__)

TEMP_CATEGORY = "BangumiMagnet"
BANGUMI_CATEGORY = "Bangumi"
METADATA_TIMEOUT_SECONDS = 120  # 等待磁链元数据的超时时间
POLL_INTERVAL_SECONDS = 3
MEDIA_SUFFIX = re.compile(r"\.(mkv|mp4)$", re.IGNORECASE)


@dataclass
class MagnetJob:
    id: str
    magnet: str
    hash: str | None = None
    status: str = "parsing"  # parsing | ready | failed
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    torrent_name: str | None = None
    bangumi: Bangumi | None = None
    # [{"index": int, "name": str, "episode": int | None}]，episode 为翻转后的真实集数
    files: list[dict] = field(default_factory=list)
    episodes: list[int] = field(default_factory=list)  # 覆盖的真实集数（去重排序）
    spans_seasons: bool = False  # 合集跨季提示（按最小集数所在季处理）
    conflict: dict | None = None

    def to_dict(self) -> dict:
        data = {
            "id": self.id,
            "status": self.status,
            "error": self.error,
            "torrent_name": self.torrent_name,
            "episodes": self.episodes,
            "spans_seasons": self.spans_seasons,
            "conflict": self.conflict,
            "bangumi": None,
        }
        if self.bangumi is not None:
            data["bangumi"] = {
                "official_title": self.bangumi.official_title,
                "title_raw": self.bangumi.title_raw,
                "season": self.bangumi.season,
                "group_name": self.bangumi.group_name,
                "dpi": self.bangumi.dpi,
                "poster_link": self.bangumi.poster_link,
            }
        return data


_jobs: dict[str, MagnetJob] = {}
_tasks: dict[str, asyncio.Task] = {}


def magnet_hash(magnet: str) -> str | None:
    """从磁链中提取 v1 info hash（hex，小写）。"""
    m = re.search(r"xt=urn:btih:([0-9a-fA-F]{40}|[a-zA-Z2-7]{32})", magnet)
    if not m:
        return None
    h = m.group(1)
    if len(h) == 32:
        try:
            h = base64.b32decode(h.upper()).hex()
        except Exception:
            return None
    return h.lower()


def list_jobs() -> list[dict]:
    return [job.to_dict() for job in _jobs.values()]


def get_job(job_id: str) -> MagnetJob | None:
    return _jobs.get(job_id)


def submit(magnet: str) -> MagnetJob | None:
    """提交磁链，启动后台解析任务。磁链非法时返回 None。"""
    h = magnet_hash(magnet)
    if not h:
        return None
    # 同一磁链重复提交时返回已有任务
    for job in _jobs.values():
        if job.hash == h:
            return job
    job = MagnetJob(id=uuid.uuid4().hex[:12], magnet=magnet, hash=h)
    _jobs[job.id] = job
    _tasks[job.id] = asyncio.create_task(_parse_job(job))
    return job


async def dismiss(job_id: str) -> bool:
    """移除任务。解析中/待确认的任务同时清理 qB 侧种子。"""
    job = _jobs.pop(job_id, None)
    if job is None:
        return False
    task = _tasks.pop(job_id, None)
    if task and not task.done():
        task.cancel()
    if job.status in ("parsing", "ready") and job.hash:
        await _delete_qb_torrent(job.hash)
    return True


async def _delete_qb_torrent(torrent_hash: str):
    try:
        async with DownloadClient() as client:
            await client.client.torrents_delete(torrent_hash, delete_files=True)
    except Exception as e:
        logger.warning("[Magnet] Failed to delete qB torrent %s: %s", torrent_hash, e)


async def _parse_job(job: MagnetJob):
    try:
        async with DownloadClient() as client:
            qb = client.client
            await qb.add_category(TEMP_CATEGORY)
            if not await qb.add_magnet_paused(job.magnet, TEMP_CATEGORY):
                # 种子可能已存在于 qB（非本流程添加），视为失败避免误操作
                info = await qb.torrents_info_by_hash(job.hash)
                if info is None:
                    raise RuntimeError("qB 添加磁链失败")
            deadline = time.time() + METADATA_TIMEOUT_SECONDS
            files = None
            name = None
            while time.time() < deadline:
                try:
                    fetched = await qb.torrents_files(job.hash)
                except Exception:
                    fetched = None
                if fetched:
                    info = await qb.torrents_info_by_hash(job.hash)
                    name = info.get("name") if info else None
                    files = fetched
                    break
                await asyncio.sleep(POLL_INTERVAL_SECONDS)
            if not files:
                raise TimeoutError(f"等待元数据超时（{METADATA_TIMEOUT_SECONDS}s）")
        await _analyse(job, name or "", files)
        job.status = "ready"
        logger.info(
            "[Magnet] Parsed %s: %s S%s episodes %s",
            job.hash,
            job.bangumi.official_title if job.bangumi else "?",
            job.bangumi.season if job.bangumi else "?",
            job.episodes,
        )
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.warning("[Magnet] Parse failed for %s: %s", job.magnet[:60], e)
        job.status = "failed"
        job.error = str(e)
        if job.hash:
            await _delete_qb_torrent(job.hash)


async def _analyse(job: MagnetJob, torrent_name: str, qb_files: list[dict]):
    """解析种子名与文件列表，填充 job 的番剧信息、覆盖集数与冲突信息。"""
    job.torrent_name = torrent_name
    media_files = [
        (i, f["name"]) for i, f in enumerate(qb_files) if MEDIA_SUFFIX.search(f["name"])
    ]
    if not media_files:
        raise ValueError("种子中没有视频文件")

    # 1. 解析番剧信息：优先种子名，失败则用第一个媒体文件名
    bangumi = TitleParser.raw_parser(torrent_name) if torrent_name else None
    if bangumi is None:
        bangumi = TitleParser.raw_parser(media_files[0][1].split("/")[-1])
    if bangumi is None:
        raise ValueError("无法从种子名或文件名解析出番剧信息")

    # 2. TMDB 信息：海报、官方标题、季度集数表
    tmdb_info = None
    try:
        tmdb_info = await tmdb_parser(
            bangumi.official_title, settings.rss_parser.language
        )
    except Exception as e:
        logger.debug("[Magnet] TMDB lookup failed: %s", e)
    if tmdb_info:
        if tmdb_info.title:
            bangumi.official_title = tmdb_info.title
        bangumi.year = tmdb_info.year
        bangumi.poster_link = tmdb_info.poster_link

    # 3. 逐文件解析集数
    parsed_season = bangumi.season
    raw_episodes: list[tuple[int, int]] = []  # (file_index, raw_episode)
    for index, path in media_files:
        filename = path.split("/")[-1]
        episode_file = TitleParser.torrent_parser(
            filename, torrent_name=torrent_name, season=parsed_season
        )
        ep = None
        if episode_file is not None and episode_file.episode:
            ep = int(episode_file.episode)
        else:
            parsed = None
            try:
                parsed = raw_parser(filename)
            except Exception:
                parsed = None
            if parsed and parsed.episode:
                ep = int(parsed.episode)
        job.files.append({"index": index, "name": filename, "episode": ep})
        if ep and ep > 0:
            raw_episodes.append((index, ep))
    if not raw_episodes:
        raise ValueError("无法从文件名解析出任何集数")

    # 4. 季度翻转：按最小集数判断合集归属的季度（跨季合集仅提示）
    min_ep = min(ep for _, ep in raw_episodes)
    max_ep = max(ep for _, ep in raw_episodes)
    episode_offset = 0
    rollover = compute_rollover(parsed_season, min_ep, tmdb_info)
    if rollover is not None:
        bangumi.season, episode_offset = rollover
        bangumi.episode_offset = episode_offset
    if tmdb_info and tmdb_info.season_episode_counts:
        season_count = tmdb_info.season_episode_counts.get(bangumi.season, 0)
        if season_count and (max_ep + episode_offset) > season_count:
            job.spans_seasons = True

    # 5. 真实集数 = 原始集数 + 偏移
    for f in job.files:
        if f["episode"]:
            real = f["episode"] + episode_offset
            f["episode"] = real if real > 0 else f["episode"]
    job.episodes = sorted({f["episode"] for f in job.files if f["episode"]})
    job.bangumi = bangumi

    # 6. 冲突检测
    job.conflict = find_conflict(bangumi, torrent_name, job.episodes)


def _real_existing_episodes(db: Database, entry: Bangumi) -> list[int]:
    """从 torrent 表解析某条目已有的真实集数（原始集数 + 条目偏移）。"""
    episodes = set()
    for torrent in db.torrent.search_all():
        if torrent.bangumi_id != entry.id:
            continue
        try:
            parsed = raw_parser(torrent.name)
        except Exception:
            continue
        if parsed and parsed.episode:
            real = int(parsed.episode) + (entry.episode_offset or 0)
            if real > 0:
                episodes.add(real)
    return sorted(episodes)


def find_conflict(
    bangumi: Bangumi, torrent_name: str, covered_episodes: list[int]
) -> dict | None:
    """查找同番同季的现有条目，返回冲突信息；没有则返回 None（走新建）。"""
    with Database() as db:
        for entry in db.bangumi.search_all():
            if entry.deleted:
                continue
            title_match = (
                entry.official_title == bangumi.official_title
                or (entry.title_raw and entry.title_raw in (torrent_name or ""))
                or (bangumi.title_raw and entry.title_raw == bangumi.title_raw)
            )
            if not title_match or entry.season != bangumi.season:
                continue
            existing = _real_existing_episodes(db, entry)
            missing = [e for e in covered_episodes if e not in existing]
            return {
                "bangumi_id": entry.id,
                "official_title": entry.official_title,
                "season": entry.season,
                "group_name": entry.group_name,
                "existing_episodes": existing,
                "missing_episodes": missing,
                "overlap_episodes": [e for e in covered_episodes if e in existing],
            }
    return None


async def confirm(job_id: str, action: str) -> tuple[bool, str]:
    """执行用户选择的动作。返回 (成功, 消息)。"""
    job = _jobs.get(job_id)
    if job is None or job.status != "ready" or job.bangumi is None:
        return False, "任务不存在或尚未就绪"
    if action not in ("new", "complete", "replace"):
        return False, f"未知动作: {action}"
    if action in ("complete", "replace") and not job.conflict:
        return False, "没有可替换/补全的现有条目"
    try:
        if action == "new":
            await _execute_new(job)
        elif action == "complete":
            await _execute_complete(job)
        else:
            await _execute_replace(job)
    except Exception as e:
        logger.error("[Magnet] Confirm %s failed: %s", action, e)
        return False, str(e)
    _jobs.pop(job_id, None)
    _tasks.pop(job_id, None)
    return True, "已开始下载"


def _create_entry(bangumi: Bangumi, save_path: str) -> Bangumi:
    bangumi.added = True
    bangumi.eps_collect = True
    bangumi.save_path = save_path
    bangumi.rss_link = ""
    with Database() as db:
        db.bangumi.add(bangumi)
    return bangumi


async def _start_torrent(job: MagnetJob, entry: Bangumi):
    """把临时分类中的种子移交正式分类、保存路径与 ab 标签后开始下载。"""
    async with DownloadClient() as client:
        qb = client.client
        if not entry.save_path:
            entry.save_path = client._gen_save_path(entry)
        await qb.torrents_set_category(job.hash, BANGUMI_CATEGORY)
        await qb.torrents_set_location(job.hash, entry.save_path)
        if entry.id:
            await qb.torrents_add_tags(job.hash, f"ab:{entry.id}")
        await qb.torrents_start(job.hash)
    with Database() as db:
        db.torrent.add(
            Torrent(
                name=job.torrent_name or job.magnet,
                url=job.magnet,
                downloaded=True,
                bangumi_id=entry.id,
                qb_hash=job.hash,
            )
        )


async def _execute_new(job: MagnetJob):
    entry = job.bangumi
    async with DownloadClient() as client:
        save_path = client._gen_save_path(entry)
    _create_entry(entry, save_path)
    await _start_torrent(job, entry)


async def _execute_complete(job: MagnetJob):
    with Database() as db:
        entry = db.bangumi.search_id(job.conflict["bangumi_id"])
    if entry is None:
        raise ValueError("现有条目不存在")
    existing = set(job.conflict["existing_episodes"])
    skip_ids = [
        f["index"] for f in job.files if f["episode"] and f["episode"] in existing
    ]
    if skip_ids:
        async with DownloadClient() as client:
            await client.client.torrents_file_prio(job.hash, skip_ids, 0)
    await _start_torrent(job, entry)


async def _execute_replace(job: MagnetJob):
    await _replace_cleanup(job)
    # 新建条目并全量下载
    new_entry = job.bangumi
    async with DownloadClient() as client:
        save_path = client._gen_save_path(new_entry)
    _create_entry(new_entry, save_path)
    await _start_torrent(job, new_entry)


# ---- 整季 RSS 收集的冲突检测与动作执行（复用上面的逻辑） ----


async def rss_collect_with_action(data: Bangumi, action: str) -> tuple[bool, str]:
    """带替换/补全语义的整季 RSS 收集。

    new: 行为同原 collect；complete: 只下载缺失集；replace: 删除旧规则与
    被覆盖集数的旧种子后全量收集。
    """
    from module.manager.collector import SeasonCollector
    from module.network import RequestContent

    async with RequestContent() as req:
        torrents = await req.get_torrents(data.rss_link, data.filter.replace(",", "|"))
    if not torrents:
        return False, "RSS 中没有找到种子"

    # 解析每个种子的集数（应用与磁链一致的季度翻转语义）
    tmdb_info = None
    try:
        tmdb_info = await tmdb_parser(data.official_title, settings.rss_parser.language)
    except Exception:
        pass
    episode_map: dict[int, list] = {}
    min_ep = None
    for torrent in torrents:
        try:
            parsed = raw_parser(torrent.name)
        except Exception:
            continue
        if parsed and parsed.episode:
            ep = int(parsed.episode)
            episode_map.setdefault(ep, []).append(torrent)
            min_ep = ep if min_ep is None else min(min_ep, ep)
    episode_offset = 0
    if min_ep is not None:
        rollover = compute_rollover(data.season, min_ep, tmdb_info)
        if rollover is not None:
            data.season, episode_offset = rollover
            data.episode_offset = episode_offset
    covered = sorted({ep + episode_offset for ep in episode_map})

    conflict = find_conflict(data, "", covered)
    if action == "new" or conflict is None:
        async with SeasonCollector() as collector:
            resp = await collector.collect_season(data, data.rss_link)
        return resp.status, resp.msg_zh

    if action == "complete":
        existing = set(conflict["existing_episodes"])
        wanted = [
            t
            for ep, ts in episode_map.items()
            for t in ts
            if (ep + episode_offset) not in existing
        ]
        if not wanted:
            return False, "没有缺失的集数需要补全"
        with Database() as db:
            entry = db.bangumi.search_id(conflict["bangumi_id"])
        async with DownloadClient() as client:
            if await client.add_torrent(wanted, entry):
                with Database() as db:
                    for t in wanted:
                        t.downloaded = True
                        t.bangumi_id = entry.id
                    db.torrent.add_all(wanted)
                return True, f"已补全 {len(wanted)} 个缺失集数的种子"
        return False, "添加种子失败（可能已存在）"

    if action == "replace":
        fake_job = MagnetJob(id="rss", magnet=data.rss_link)
        fake_job.bangumi = data
        fake_job.episodes = covered
        fake_job.conflict = conflict
        # 删除旧规则与被覆盖的旧种子（复用 magnet 的删除逻辑，但不经 _start_torrent）
        await _replace_cleanup(fake_job)
        async with SeasonCollector() as collector:
            resp = await collector.collect_season(data, data.rss_link)
        return resp.status, resp.msg_zh

    return False, f"未知动作: {action}"


async def _replace_cleanup(job: MagnetJob):
    """替换动作的清理部分：删旧种子（含文件）+ 标记旧条目删除。"""
    covered = set(job.episodes)
    with Database() as db:
        entry = db.bangumi.search_id(job.conflict["bangumi_id"])
        if entry is None:
            raise ValueError("现有条目不存在")
        old_rows = [t for t in db.torrent.search_all() if t.bangumi_id == entry.id]
    delete_hashes = []
    delete_rows = []
    for row in old_rows:
        try:
            parsed = raw_parser(row.name)
        except Exception:
            continue
        if parsed and parsed.episode:
            real = int(parsed.episode) + (entry.episode_offset or 0)
            if real in covered:
                delete_rows.append(row)
                if row.qb_hash:
                    delete_hashes.append(row.qb_hash)
    async with DownloadClient() as client:
        qb = client.client
        if entry.id:
            try:
                tagged = await qb.get_torrents_by_tag(f"ab:{entry.id}")
            except Exception:
                tagged = []
            for info in tagged:
                try:
                    parsed = raw_parser(info.get("name", ""))
                except Exception:
                    continue
                if parsed and parsed.episode:
                    real = int(parsed.episode) + (entry.episode_offset or 0)
                    if real in covered and info["hash"] not in delete_hashes:
                        delete_hashes.append(info["hash"])
        if delete_hashes:
            await qb.torrents_delete("|".join(delete_hashes), delete_files=True)
    with Database() as db:
        for row in delete_rows:
            db_row = db.torrent.search(row.id)
            if db_row:
                db.torrent.session.delete(db_row)
        db.torrent.session.commit()
        db_entry = db.bangumi.search_id(entry.id)
        if db_entry:
            db_entry.deleted = True
            db.bangumi.session.add(db_entry)
            db.bangumi.session.commit()
