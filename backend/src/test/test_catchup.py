"""catchup 模块（向后补全 + 弃坑检测）的单元测试。"""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

from module.manager.catchup import (
    ACTIVE_WINDOW_DAYS,
    CATCH_UP_INTERVAL_HOURS,
    STALL_DAYS,
    STALL_RENOTIFY_DAYS,
    _catch_up,
    catch_up_targets,
    check_stalled,
)
from module.models import Bangumi, Torrent

DAY = 86400


def make_engine(bangumis, torrents):
    return SimpleNamespace(
        bangumi=SimpleNamespace(search_all=lambda: bangumis),
        torrent=SimpleNamespace(search_all=lambda: torrents),
    )


def make_bangumi(_id, **kwargs):
    defaults = dict(
        id=_id,
        official_title=f"番剧{_id}",
        title_raw=f"raw{_id}",
        added=True,
        deleted=False,
        archived=False,
    )
    defaults.update(kwargs)
    return Bangumi(**defaults)


class TestCheckStalled:
    def test_first_run_initializes_without_alert(self):
        engine = make_engine([make_bangumi(1)], [Torrent(bangumi_id=1, url="u1")])
        state = {}
        alerts = check_stalled(engine, state, now=1000.0)
        assert alerts == []
        entry = state["bangumi"]["1"]
        assert entry["torrent_count"] == 1
        assert entry["last_change"] == 1000.0

    def test_new_torrent_resets_clock(self):
        engine = make_engine(
            [make_bangumi(1)],
            [Torrent(bangumi_id=1, url="u1"), Torrent(bangumi_id=1, url="u2")],
        )
        state = {
            "bangumi": {"1": {"torrent_count": 1, "last_change": 0.0, "last_notify": 0}}
        }
        now = (STALL_DAYS + 5) * DAY
        alerts = check_stalled(engine, state, now=now)
        assert alerts == []
        assert state["bangumi"]["1"]["last_change"] == now

    def test_stalled_bangumi_triggers_alert_once(self):
        engine = make_engine([make_bangumi(1)], [Torrent(bangumi_id=1, url="u1")])
        state = {
            "bangumi": {"1": {"torrent_count": 1, "last_change": 0.0, "last_notify": 0}}
        }
        now = (STALL_DAYS + 1) * DAY
        alerts = check_stalled(engine, state, now=now)
        assert len(alerts) == 1
        assert alerts[0][0].id == 1
        assert alerts[0][1] == STALL_DAYS + 1
        # 间隔内不重复提醒
        alerts = check_stalled(engine, state, now=now + DAY)
        assert alerts == []
        # 超过重复提醒间隔后再次提醒
        alerts = check_stalled(engine, state, now=now + (STALL_RENOTIFY_DAYS + 1) * DAY)
        assert len(alerts) == 1

    def test_archived_and_deleted_skipped(self):
        engine = make_engine(
            [make_bangumi(1, archived=True), make_bangumi(2, deleted=True)], []
        )
        state = {
            "bangumi": {
                "1": {"torrent_count": 0, "last_change": 0.0, "last_notify": 0},
                "2": {"torrent_count": 0, "last_change": 0.0, "last_notify": 0},
            }
        }
        alerts = check_stalled(engine, state, now=(STALL_DAYS + 1) * DAY)
        assert alerts == []


class TestCatchUpTargets:
    def test_recently_active_bangumi_selected(self):
        engine = make_engine([make_bangumi(1)], [])
        now = 100.0 * DAY
        state = {"bangumi": {"1": {"torrent_count": 5, "last_change": now - DAY}}}
        targets = catch_up_targets(engine, state, now)
        assert [b.id for b in targets] == [1]

    def test_long_inactive_bangumi_excluded(self):
        engine = make_engine([make_bangumi(1)], [])
        now = 1000.0 * DAY
        state = {
            "bangumi": {
                "1": {
                    "torrent_count": 5,
                    "last_change": now - (ACTIVE_WINDOW_DAYS + 1) * DAY,
                }
            }
        }
        assert catch_up_targets(engine, state, now) == []

    def test_unknown_bangumi_treated_as_active(self):
        # 没有历史记录（如首次运行）的番剧应参与补全
        engine = make_engine([make_bangumi(1)], [])
        targets = catch_up_targets(engine, {}, now=1000.0)
        assert [b.id for b in targets] == [1]

    def test_not_added_excluded(self):
        engine = make_engine([make_bangumi(1, added=False)], [])
        assert catch_up_targets(engine, {}, now=1000.0) == []


class FakeClient:
    """记录 add_torrent 调用，并按构造参数返回 qB 接收结果。"""

    def __init__(self, add_result):
        self._add_result = add_result
        self.add_calls = []

    async def add_torrent(self, torrents, bangumi):
        self.add_calls.append((torrents, bangumi))
        return self._add_result


class FakeSearch:
    def __init__(self, torrents):
        self._torrents = torrents

    async def search_season(self, bangumi):
        return list(self._torrents)


def _cm(obj):
    @asynccontextmanager
    async def _factory(*args, **kwargs):
        yield obj

    return _factory


def make_catch_up_engine(bangumis, found_torrents, recorded):
    return SimpleNamespace(
        bangumi=SimpleNamespace(search_all=lambda: bangumis),
        torrent=SimpleNamespace(
            # 模拟全部为新 URL（未记录过）
            check_new=lambda torrents: list(torrents),
            add_all=lambda torrents: recorded.extend(torrents),
        ),
    )


class TestCatchUpRecording:
    async def _run(self, add_result):
        bangumi = make_bangumi(1, filter="")
        found = [Torrent(name="raw1 [01]", url="u1"), Torrent(name="raw1 [02]", url="u2")]
        recorded: list[Torrent] = []
        engine = make_catch_up_engine([bangumi], found, recorded)
        client = FakeClient(add_result)
        state: dict = {}
        with patch("module.manager.catchup.DownloadClient", _cm(client)), patch(
            "module.manager.catchup.SearchTorrent", _cm(FakeSearch(found))
        ):
            await _catch_up(engine, state, now=1000.0 * DAY)
        return recorded, client

    async def test_records_even_when_qb_rejects_as_duplicate(self):
        # qB 按 hash 判定重复 → add_torrent 返回 False，仍应入库
        recorded, client = await self._run(add_result=False)
        assert len(client.add_calls) == 1
        assert {t.url for t in recorded} == {"u1", "u2"}
        assert all(t.downloaded and t.bangumi_id == 1 for t in recorded)

    async def test_records_when_qb_accepts(self):
        recorded, _ = await self._run(add_result=True)
        assert {t.url for t in recorded} == {"u1", "u2"}

    async def test_throttled_within_interval(self):
        # 距上次补全不足间隔时直接返回，不触碰下载器
        bangumi = make_bangumi(1, filter="")
        recorded: list[Torrent] = []
        engine = make_catch_up_engine([bangumi], [], recorded)
        now = 1000.0 * DAY
        state = {"last_catch_up": now - (CATCH_UP_INTERVAL_HOURS - 1) * 3600}
        with patch("module.manager.catchup.DownloadClient", _cm(FakeClient(True))), patch(
            "module.manager.catchup.SearchTorrent", _cm(FakeSearch([]))
        ):
            await _catch_up(engine, state, now=now)
        assert recorded == []
