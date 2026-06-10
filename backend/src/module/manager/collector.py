import logging

from module.downloader import DownloadClient
from module.models import Bangumi, ResponseModel
from module.rss import RSSEngine
from module.searcher import SearchTorrent

logger = logging.getLogger(__name__)


class SeasonCollector(DownloadClient):
    async def collect_season(self, bangumi: Bangumi, link: str = None):
        logger.info(
            f"Start collecting {bangumi.official_title} Season {bangumi.season}..."
        )
        async with SearchTorrent() as st:
            if not link:
                torrents = await st.search_season(bangumi)
            else:
                torrents = await st.get_torrents(link, bangumi.filter.replace(",", "|"))
        with RSSEngine() as engine:
            if await self.add_torrent(torrents, bangumi):
                logger.info(
                    f"Collections of {bangumi.official_title} Season {bangumi.season} completed."
                )
                bangumi.eps_collect = True
                # 新收集的番剧没有数据库 id，update 必然失败，此时插入新条目，
                # 否则合集不会写入 bangumi 表、首页无法显示
                if bangumi.id is None or not engine.bangumi.update(bangumi):
                    engine.bangumi.add(bangumi)
                for torrent in torrents:
                    torrent.downloaded = True
                    if bangumi.id:
                        torrent.bangumi_id = bangumi.id
                engine.torrent.add_all(torrents)
                return ResponseModel(
                    status=True,
                    status_code=200,
                    msg_en=f"Collections of {bangumi.official_title} Season {bangumi.season} completed.",
                    msg_zh=f"收集 {bangumi.official_title} 第 {bangumi.season} 季完成。",
                )
            else:
                logger.warning(
                    f"Already collected {bangumi.official_title} Season {bangumi.season}."
                )
                return ResponseModel(
                    status=False,
                    status_code=406,
                    msg_en=f"Collection of {bangumi.official_title} Season {bangumi.season} failed.",
                    msg_zh=f"收集 {bangumi.official_title} 第 {bangumi.season} 季失败, 种子已经添加。",
                )

    @staticmethod
    async def subscribe_season(data: Bangumi, parser: str = "mikan"):
        with RSSEngine() as engine:
            data.added = True
            data.eps_collect = True
            await engine.add_rss(
                rss_link=data.rss_link,
                name=data.official_title,
                aggregate=False,
                parser=parser,
            )
            result = await engine.download_bangumi(data)
            engine.bangumi.add(data)
            return result


async def eps_complete():
    with RSSEngine() as engine:
        datas = engine.bangumi.not_complete()
        if datas:
            logger.info("Start collecting full season...")
            async with SeasonCollector() as collector:
                for data in datas:
                    if not data.eps_collect:
                        await collector.collect_season(data)
                    data.eps_collect = True
            engine.bangumi.update_all(datas)
