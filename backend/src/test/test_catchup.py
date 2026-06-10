"""catchup 模块（向后补全 + 弃坑检测）的单元测试。"""

from types import SimpleNamespace

from module.manager.catchup import (
    ACTIVE_WINDOW_DAYS,
    STALL_DAYS,
    STALL_RENOTIFY_DAYS,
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
