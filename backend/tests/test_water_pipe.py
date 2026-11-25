"""水系统内核测试：IF97 水物性、热量—流量换算、管径选型。"""

import pytest

from app.core import water_pipe as wp
from app.core.errors import DomainError


def test_water_properties_20c():
    p = wp.water_properties(20.0)
    assert p["rho_kgm3"] == pytest.approx(998.2, abs=0.5)
    assert p["cp_jkgk"] == pytest.approx(4184.8, abs=10)
    assert p["nu_m2s"] == pytest.approx(1.003e-6, rel=0.02)


def test_heat_flow_100kw_5k():
    r = wp.heat_flow_conversion(q_kw=100.0, dt_k=5.0, usage="chilled")
    assert r["g_m3h"] == pytest.approx(17.16, rel=0.01)
    assert r["q_approx_kw"] == pytest.approx(1.163 * r["g_m3h"] * 5.0, rel=1e-9)
    assert abs(r["approx_error_pct"]) < 1.0


def test_heat_flow_roundtrip():
    r1 = wp.heat_flow_conversion(q_kw=250.0, dt_k=10.0)
    r2 = wp.heat_flow_conversion(g_m3h=r1["g_m3h"], dt_k=10.0)
    assert r2["q_kw"] == pytest.approx(250.0, rel=1e-6)


def test_missing_pair():
    with pytest.raises(DomainError) as exc:
        wp.heat_flow_conversion(q_kw=100.0)
    assert exc.value.code == "INPUT_PAIR_REQUIRED"


def test_pipe_size_velocity():
    q = 17.16 / 3600
    r = wp.size_pipe(q, "焊接钢管", v_mps=2.0, usage="chilled")
    assert r["selected"]["label"] == "DN65"
    assert r["selected"]["v_mps"] == pytest.approx(1.31, abs=0.05)
    assert r["selected"]["rm_pam"] > 0


def test_pipe_size_rm_target():
    q = 17.16 / 3600
    r = wp.size_pipe(q, "焊接钢管", rm_pam=200.0, usage="chilled")
    assert 100 < r["selected"]["rm_pam"] < 400


def test_pipe_warning_velocity_high():
    q = 30 / 3600
    r = wp.size_pipe(q, "焊接钢管", v_mps=3.0, usage="chilled", snap="nearest")
    assert r["warnings"]


def test_unknown_material():
    with pytest.raises(DomainError) as exc:
        wp.size_pipe(0.001, "不存在", v_mps=2)
    assert exc.value.code == "PIPE_MATERIAL_UNKNOWN"


def test_water_temperature_range():
    with pytest.raises(DomainError):
        wp.water_properties(200.0)