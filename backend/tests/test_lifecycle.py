"""页面生命周期：策略持久化、页面计数与最后一个页面离开后的退出。"""

import threading
import time

from app.lifecycle import Lifecycle


def test_default_close_on_leave(tmp_path):
    lc = Lifecycle(tmp_path / "settings.json")
    assert lc.status() == {"close_on_leave": True, "pages": 0}


def test_policy_persists(tmp_path):
    path = tmp_path / "settings.json"
    Lifecycle(path).set_close_on_leave(False)
    assert Lifecycle(path).status()["close_on_leave"] is False


def test_connections_tracked(tmp_path):
    lc = Lifecycle(tmp_path / "settings.json")
    lc.connect("page-a")
    lc.connect("page-b")
    assert lc.status()["pages"] == 2
    lc.disconnect("page-a")
    lc.connect("page-a")  # SSE 自动重连：同一页面重新计数
    assert lc.status()["pages"] == 2
    lc.leave("page-a")  # sendBeacon 关闭通知直接移除
    assert lc.status()["pages"] == 1
    lc.disconnect("page-a")  # 幂等
    lc.disconnect("page-b")
    assert lc.status()["pages"] == 0


def test_watchdog_stops_after_last_page(tmp_path):
    lc = Lifecycle(tmp_path / "settings.json", grace_s=0.1, tick_s=0.01)
    stopped = threading.Event()
    lc.start_watchdog(stopped.set)
    lc.connect("page")
    time.sleep(0.15)
    assert not stopped.is_set()
    lc.disconnect("page")
    assert stopped.wait(1.0)


def test_watchdog_respects_policy_off(tmp_path):
    lc = Lifecycle(tmp_path / "settings.json", grace_s=0.1, tick_s=0.01)
    lc.set_close_on_leave(False)
    stopped = threading.Event()
    lc.start_watchdog(stopped.set)
    lc.connect("page")
    lc.disconnect("page")
    time.sleep(0.3)
    assert not stopped.is_set()
    lc.set_close_on_leave(True)  # 让守护线程退出，避免残留
    assert stopped.wait(1.0)