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
    import uvicorn

    import app.main as main

    calls = {}

    class FakeServer:
        def __init__(self, config):
            calls["host"] = config.host
            calls["port"] = config.port

        def run(self):
            calls["run"] = True

    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    monkeypatch.setattr(main.webbrowser, "open", lambda url: calls.update(url=url))
    main.serve(port=8123, open_browser=True)
    time.sleep(1.4)
    assert calls["host"] == "127.0.0.1"
    assert calls["port"] == 8123
    assert calls["url"] == "http://127.0.0.1:8123/"
    assert calls["run"] is True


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