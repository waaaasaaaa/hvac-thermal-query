"""启动提速护栏：CoolProp 不在启动路径与首屏链路上（方案 S2）。

同进程的其它测试已经导入过 CoolProp，因此“未加载”的断言必须放到子进程里跑。
"""

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from app.core import coolprop_rt

BACKEND = Path(__file__).resolve().parents[1]


def _run(body: str, fail_if_loaded: bool = True) -> subprocess.CompletedProcess:
    tail = (
        "sys.exit(1 if 'CoolProp' in sys.modules else 0)"
        if fail_if_loaded
        else "sys.exit(0)"
    )
    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(BACKEND)!r})\n"
        f"{textwrap.dedent(body).strip()}\n{tail}\n"
    )
    return subprocess.run([sys.executable, "-c", script], capture_output=True, cwd=BACKEND)


def test_importing_app_does_not_load_coolprop():
    result = _run("import app.main")
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def test_first_screen_requests_do_not_load_coolprop():
    """首屏链路（健康检查、能力目录、湿空气状态点）不得等物性库。"""
    result = _run("""
        from fastapi.testclient import TestClient
        from app.main import app
        with TestClient(app, raise_server_exceptions=False) as c:
            assert c.get('/api/v1/health').status_code == 200
            meta = c.get('/api/v1/meta')
            assert meta.status_code == 200 and len(meta.json()['fluids']) == 10
            r = c.post('/api/v1/state/point', json={
                'medium': 'moist_air', 'pair': ['t', 'rh'],
                'values': {'t': 293.15, 'rh': 50}})
            assert r.status_code == 200, r.text
        """)
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def test_meta_fluids_appear_only_after_warmup():
    """预热完成前 /meta 不给临界参数，预热后补上（前端不使用这些字段）。"""
    result = _run("""
        from fastapi.testclient import TestClient
        from app.main import app
        from app.core import coolprop_rt
        with TestClient(app, raise_server_exceptions=False) as c:
            first = c.get('/api/v1/meta').json()['fluids'][0]
            assert 't_critical_k' not in first, first
            coolprop_rt.ensure()
            second = c.get('/api/v1/meta').json()['fluids'][0]
            assert second.get('t_critical_k'), second
        """, fail_if_loaded=False)
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def test_lazy_proxy_resolves_and_computes():
    module = coolprop_rt.ensure()
    assert coolprop_rt.ready()
    assert module.PropsSI("T", "P", 101325.0, "Q", 0, "Water") == pytest.approx(373.124, abs=0.05)


def test_version_reads_metadata():
    assert coolprop_rt.version()


def test_core_modules_share_the_proxy():
    from app.core import dry_air, refrigerant, state, steam, water_pipe

    for module in (state, dry_air, refrigerant, steam, water_pipe):
        assert module.CP is coolprop_rt.CP
