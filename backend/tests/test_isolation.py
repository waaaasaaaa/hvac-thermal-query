"""解耦与契约约束测试：内核不依赖 Web、前端零公式、数据校验、无前端可用。"""

import ast
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import dataset
from app.core.errors import DomainError

BACKEND = Path(__file__).resolve().parents[1]
CORE = BACKEND / "app" / "core"
FRONTEND = BACKEND.parent / "frontend"

BANNED_CORE_IMPORTS = {"fastapi", "starlette", "uvicorn", "flask", "django", "app.api"}
BANNED_FRONTEND = [
    "101325", "0.621945", "2501", "1.163", "9.80665", "4186", "3.517",
    "15.06", "287.042", "0.287042", "4.186", "2.326", "1.86",
]


def test_core_has_no_web_imports():
    offenders = []
    for path in CORE.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in BANNED_CORE_IMPORTS:
                        offenders.append((path.name, alias.name))
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                if root in BANNED_CORE_IMPORTS:
                    offenders.append((path.name, node.module))
    assert not offenders, offenders


def test_frontend_has_no_engineering_constants():
    hits = []
    for path in list(FRONTEND.rglob("*.js")) + list(FRONTEND.rglob("*.html")) + list(FRONTEND.rglob("*.css")):
        text = path.read_text(encoding="utf-8")
        for token in BANNED_FRONTEND:
            if token in text:
                hits.append((path.name, token))
    assert not hits, hits


def test_dataset_validate_ok():
    dataset.validate()


def test_missing_data_file_has_readable_error(tmp_path, monkeypatch):
    dataset.load_csv.cache_clear()
    monkeypatch.setattr(dataset, "DATA_DIR", tmp_path)
    try:
        with pytest.raises(DomainError) as exc:
            dataset.load_csv("refrigerants.csv")
        assert exc.value.code == "DATA_FILE_MISSING"
        assert "缺失" in exc.value.message
    finally:
        dataset.load_csv.cache_clear()


def test_serve_random_port_and_browser(monkeypatch):
    """服务真正可连接后才打开浏览器（BE-12 + 启动提速 S1）。"""
    import socket
    import threading

    import uvicorn

    import app.main as main

    calls = {}
    opened = threading.Event()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    port = listener.getsockname()[1]

    class FakeServer:
        def __init__(self, config):
            calls["host"] = config.host
            calls["port"] = config.port

        def run(self):
            calls["run"] = True
            opened.wait(5.0)  # 真实服务在此常驻

    def fake_open(url):
        calls["url"] = url
        opened.set()

    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    monkeypatch.setattr(main.webbrowser, "open", fake_open)
    monkeypatch.setattr(main.coolprop_rt, "start", lambda: None)
    try:
        main.serve(port=port, open_browser=True)
    finally:
        listener.close()

    assert calls["host"] == "127.0.0.1"
    assert calls["port"] == port
    assert calls.get("url") == f"http://127.0.0.1:{port}/"
    assert calls.get("run") is True


def test_browser_waits_for_listening(monkeypatch):
    """端口没人监听就不抢着打开浏览器。"""
    import socket
    import threading

    import uvicorn

    import app.main as main

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()  # 该端口此刻无人监听

    release = threading.Event()
    calls = {}

    class FakeServer:
        def __init__(self, config):
            pass

        def run(self):
            release.wait(5.0)

    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    monkeypatch.setattr(main.webbrowser, "open", lambda url: calls.update(url=url))
    monkeypatch.setattr(main.coolprop_rt, "start", lambda: None)
    runner = threading.Thread(target=lambda: main.serve(port=port, open_browser=True), daemon=True)
    runner.start()
    time.sleep(0.8)
    assert "url" not in calls
    release.set()
    runner.join(6.0)


def test_free_port_is_available():
    from app.main import _free_port

    port = _free_port()
    assert 1024 < port < 65536


def test_api_works_without_frontend(monkeypatch):
    import app.main as main

    monkeypatch.setattr(main, "frontend_dir", lambda: Path("__not_exists__"))
    app2 = main.create_app()
    with TestClient(app2, raise_server_exceptions=False) as client:
        assert client.get("/api/v1/health").status_code == 200
        assert client.get("/api/v1/meta").status_code == 200
        assert client.get("/api/docs").status_code == 200
        assert client.post("/api/v1/duct/friction", json={"q_m3s": 1.0, "d_m": 0.5}).status_code == 200