"""页面生命周期：关闭最后一个页面后按设置停止本地服务。

页面通过 `/api/v1/lifecycle/stream` 保持一条 SSE 连接，连接断开即视为页面离开；
关闭页面前另用 sendBeacon 打一次 leave，缩短检测延迟。开启“关页停服”时，
无任何页面连接持续超过宽限期后请求 uvicorn 优雅退出。

刷新页面会短暂断开再连接，宽限期避免误退出；浏览器崩溃则由连接超时兜底。
设置保存在 `%LOCALAPPDATA%\\HVACThermoQuery\\settings.json`，与随机端口无关。
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Callable

GRACE_S = 3.0
TICK_S = 0.5
STREAM_PING_S = 2.5


def default_settings_path() -> Path:
    override = os.environ.get("HVAC_SETTINGS_PATH")
    if override:
        return Path(override)
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "HVACThermoQuery"
    return base / "settings.json"


class Lifecycle:
    def __init__(
        self,
        settings_path: Path,
        grace_s: float = GRACE_S,
        tick_s: float = TICK_S,
    ) -> None:
        self._settings_path = Path(settings_path)
        self._grace_s = grace_s
        self._tick_s = tick_s
        self._lock = threading.Lock()
        self._connections: dict[str, int] = {}
        self._close_on_leave = True
        self._seen_page = False
        self._empty_since: float | None = None
        self._stopping = False
        self._stop_cb: Callable[[], None] | None = None
        self._thread: threading.Thread | None = None
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self._settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict) and isinstance(data.get("close_on_leave"), bool):
            self._close_on_leave = data["close_on_leave"]

    def _save(self) -> None:
        try:
            self._settings_path.parent.mkdir(parents=True, exist_ok=True)
            self._settings_path.write_text(
                json.dumps({"close_on_leave": self._close_on_leave}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    @property
    def close_on_leave(self) -> bool:
        with self._lock:
            return self._close_on_leave

    @property
    def stopping(self) -> bool:
        with self._lock:
            return self._stopping

    def status(self) -> dict:
        with self._lock:
            return {"close_on_leave": self._close_on_leave, "pages": len(self._connections)}

    def set_close_on_leave(self, enabled: bool) -> dict:
        with self._lock:
            self._close_on_leave = enabled
            if enabled:
                self._empty_since = None
        self._save()
        return self.status()

    def connect(self, conn: str) -> None:
        with self._lock:
            self._seen_page = True
            self._connections[conn] = self._connections.get(conn, 0) + 1
            self._empty_since = None

    def disconnect(self, conn: str) -> None:
        with self._lock:
            count = self._connections.get(conn, 0)
            if count > 1:
                self._connections[conn] = count - 1
            else:
                self._connections.pop(conn, None)
            if not self._connections and self._empty_since is None:
                self._empty_since = time.monotonic()

    def leave(self, conn: str) -> None:
        """页面关闭通知：直接移除该页面，不等 SSE 连接断开。"""
        with self._lock:
            self._connections.pop(conn, None)
            if not self._connections and self._empty_since is None:
                self._empty_since = time.monotonic()

    def start_watchdog(self, stop: Callable[[], None]) -> None:
        if self._thread is not None:
            return
        self._stop_cb = stop
        self._thread = threading.Thread(target=self._watch, name="lifecycle", daemon=True)
        self._thread.start()

    def _watch(self) -> None:
        while True:
            time.sleep(self._tick_s)
            stop = None
            with self._lock:
                if self._stopping:
                    return
                if self._connections:
                    self._empty_since = None
                    continue
                if not (self._seen_page and self._close_on_leave):
                    self._empty_since = None
                    continue
                now = time.monotonic()
                if self._empty_since is None:
                    self._empty_since = now
                    continue
                if now - self._empty_since < self._grace_s:
                    continue
                self._stopping = True
                stop = self._stop_cb
            if stop is not None:
                try:
                    stop()
                except Exception:
                    pass
            return


_instance: Lifecycle | None = None
_instance_lock = threading.Lock()


def get_lifecycle() -> Lifecycle:
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = Lifecycle(default_settings_path())
        return _instance