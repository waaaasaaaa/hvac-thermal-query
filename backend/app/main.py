"""应用装配：挂载 /api/v1、错误映射、托管前端静态文件（BE-05、BE-09）。"""

from __future__ import annotations

import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .api.v1.routes import router as v1_router
from .core import coolprop_rt, dataset, metadata
from .core.errors import DomainError

log = logging.getLogger("hvac")


def _setup_logging() -> None:
    """本地滚动日志，只记错误与版本信息，不记工况数值（PRD 12.7）。"""
    if getattr(_setup_logging, "_done", False):
        return
    _setup_logging._done = True
    try:
        from logging.handlers import RotatingFileHandler

        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "HVACThermoQuery"
        base.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(base / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        handler.setLevel(logging.ERROR)
        log.addHandler(handler)
        log.setLevel(logging.ERROR)
        log.propagate = False
    except Exception:
        pass


def frontend_dir() -> Path:
    """开发态取仓库 frontend/；打包后取 exe 同级的 frontend/ 或 _MEIPASS。"""
    if getattr(sys, "frozen", False):
        candidates = [
            Path(getattr(sys, "_MEIPASS", "")) / "frontend",
            Path(sys.executable).resolve().parent / "frontend",
        ]
        for c in candidates:
            if c.exists():
                return c
        return candidates[-1]
    return Path(__file__).resolve().parents[2] / "frontend"


def create_app() -> FastAPI:
    _setup_logging()
    try:
        dataset.validate()
    except DomainError as exc:
        raise RuntimeError(f"工程数据校验失败：{exc.message}") from exc
    app = FastAPI(
        title="暖通热力参数查询 API",
        version=metadata.APP_VERSION,
        description=(
            "本地离线暖通热力参数查询工具。入参出参一律 SI 基本单位；"
            "失败统一返回 HTTP 422 与 {code, message, detail}。"
        ),
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.include_router(v1_router, prefix="/api/v1")

    @app.exception_handler(DomainError)
    async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=422, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "code": "VALIDATION_ERROR",
                "message": "请求参数不合法，请检查字段类型与必填项",
                "detail": exc.errors(),
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        # NFR-07：非法输入不崩溃；未预期异常也要给出可读信息
        log.exception("未处理异常：%s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"code": "INTERNAL_ERROR", "message": f"程序内部错误：{exc}", "detail": None},
        )

    fe = frontend_dir()
    if fe.exists():
        app.mount("/", StaticFiles(directory=str(fe), html=True), name="frontend")
    else:
        @app.get("/")
        def root_without_frontend() -> dict:
            return {"message": "前端目录不存在，API 与 /api/docs 仍可用", "docs": "/api/docs"}

    return app


app = create_app()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_listening(port: int, cancel: threading.Event | None = None, timeout_s: float = 30.0) -> bool:
    """等到 127.0.0.1:port 可连接；cancel 置位或超时返回 False。"""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if cancel is not None and cancel.is_set():
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.02)
    log.error("端口 %s 在 %.0f s 内未就绪", port, timeout_s)
    return False


def serve(port: int = 0, open_browser: bool = True) -> None:
    import uvicorn

    from .lifecycle import get_lifecycle

    if port <= 0:
        port = _free_port()
    url = f"http://127.0.0.1:{port}/"
    stopped = threading.Event()

    def announce_and_open() -> None:
        # 就绪即开，取代原先固定等待 1.2 s：浏览器打开时服务必定可访问
        _wait_listening(port, stopped)
        if stopped.is_set():
            return  # 服务没能起来或已退出，不再打扰浏览器
        if not open_browser:
            coolprop_rt.start()  # 无页面可让行，立即预热；有页面时交给 /lifecycle/stream 心跳
        print(f"暖通热力参数查询已启动：{url}  （接口文档 {url}api/docs）")
        if open_browser:
            webbrowser.open(url)

    threading.Thread(target=announce_and_open, name="startup", daemon=True).start()

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=3)
    server = uvicorn.Server(config)
    get_lifecycle().start_watchdog(lambda: setattr(server, "should_exit", True))
    try:
        server.run()
    finally:
        stopped.set()
    print("页面已关闭，本地服务已停止")


if __name__ == "__main__":
    serve(port=8765, open_browser=False)