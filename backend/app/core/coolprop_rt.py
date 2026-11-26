"""CoolProp 延迟加载（启动提速 S2）。

`import CoolProp` 约 0.8 s，且导入期间长时间持有 GIL，而首屏用的湿空气、风管、
单位换算都不需要它。内核模块统一写 `from .coolprop_rt import CP`，首次真正调用
物性函数时才导入；页面加载完成后由 `/lifecycle/stream` 的首次心跳调 `start()` 预热，
既不与首屏抢 GIL，又赶在用户点开制冷剂之前完成。无浏览器运行（调试、脚本）时立即预热。

前置约束：任何启动路径（`app.main` 导入、`/meta`、`/health`、湿空气与风管接口）
都不得触发本模块的加载，否则这里省下的时间会原样回到首屏。回归见 `tests/test_warmup.py`。
"""

from __future__ import annotations

import importlib
import logging
import threading

log = logging.getLogger("hvac")

MODULE_NAME = "CoolProp.CoolProp"
DISTRIBUTION = "CoolProp"

_start_lock = threading.Lock()
_warmup_started = False
_module = None
_error: BaseException | None = None


def _load() -> None:
    global _module, _error
    try:
        _module = importlib.import_module(MODULE_NAME)
    except BaseException as exc:  # 原始异常交给使用处重抛，保持既有报错语义
        _error = exc
        log.exception("CoolProp 加载失败")


def start() -> None:
    """起后台预热线程，重复调用只生效一次。"""
    global _warmup_started
    with _start_lock:
        if _warmup_started or _module is not None:
            return
        _warmup_started = True
    threading.Thread(target=_load, name="coolprop-warmup", daemon=True).start()


def ready() -> bool:
    """物性库是否已可用。"""
    return _module is not None


def ensure():
    """返回 CoolProp.CoolProp 模块；未预热时在此同步导入。

    与预热线程并发安全：Python 的模块导入锁保证第二次调用只等待、不重复初始化。
    """
    global _module, _error
    if _module is not None:
        return _module
    if _error is not None:
        raise _error
    _load()
    if _module is None:
        raise _error if _error is not None else ImportError(f"{MODULE_NAME} 加载失败")
    return _module


def version() -> str:
    """物性库版本号，优先读包元数据，不触发导入。"""
    try:
        from importlib.metadata import version as dist_version

        return dist_version(DISTRIBUTION)
    except Exception:
        return str(importlib.import_module("CoolProp").__version__)


class _LazyModule:
    def __getattr__(self, name):
        return getattr(ensure(), name)


CP = _LazyModule()
