"""湿空气内核测试：Hyland-Wexler 饱和压力、ASHRAE 状态点、湿球迭代、反查。"""

import pytest

from app.core import moist_air as ma
from app.core.errors import DomainError


def test_saturation_pressure_reference_values():
    assert ma.saturation_pressure_pa(0.0) == pytest.approx(611.2, abs=0.5)
    assert ma.saturation_pressure_pa(20.0) == pytest.approx(2338.8, abs=1.0)
    assert ma.saturation_pressure_pa(100.0) == pytest.approx(101418.0, rel=2e-3)
    assert ma.saturation_pressure_pa(-20.0) == pytest.approx(103.24, abs=0.5)


def test_state_20c_50rh():
    s = ma.state_point(("t", "rh"), 20.0, 50.0)
    assert s["w_kgkg"] == pytest.approx(0.0072617, abs=5e-5)
    assert s["h_jkg"] == pytest.approx(38552, abs=60)
    assert s["tw_k"] - 273.15 == pytest.approx(13.8, abs=0.1)
    assert s["tdp_k"] - 273.15 == pytest.approx(9.27, abs=0.1)
    assert s["v_m3kg"] == pytest.approx(0.8402, abs=0.002)
    assert s["rho_kgm3"] == pytest.approx(1.1989, abs=0.003)
    assert s["phase"] == "未饱和湿空气"


def test_ashrae_example_40c_20wb():
    s = ma.state_point(("t", "tw"), 40.0, 20.0)
    assert s["w_kgkg"] == pytest.approx(0.006401, abs=5e-5)
    assert s["h_jkg"] == pytest.approx(56725, abs=150)
    assert s["v_m3kg"] == pytest.approx(0.8962, abs=0.002)


def test_pair_consistency():
    base = ma.state_point(("t", "rh"), 26.0, 60.0)
    pairs = [
        (("t", "tw"), (26.0, base["tw_k"] - 273.15)),
        (("t", "tdp"), (26.0, base["tdp_k"] - 273.15)),
        (("t", "w"), (26.0, base["w_kgkg"])),
        (("t", "h"), (26.0, base["h_jkg"])),
        (("t", "pv"), (26.0, base["pv_pa"])),
        (("tw", "rh"), (base["tw_k"] - 273.15, 60.0)),
        (("tdp", "rh"), (base["tdp_k"] - 273.15, 60.0)),
        (("h", "w"), (base["h_jkg"], base["w_kgkg"])),
        (("h", "rh"), (base["h_jkg"], 60.0)),
    ]
    for pair, (a, b) in pairs:
        s = ma.state_point(pair, a, b)
        assert s["t_k"] == pytest.approx(base["t_k"], abs=0.02), pair
        assert s["w_kgkg"] == pytest.approx(base["w_kgkg"], abs=2e-6), pair


def test_supersaturated_warning():
    s = ma.state_point(("t", "rh"), 20.0, 120.0)
    assert s["rh_pct"] == pytest.approx(120.0, rel=1e-6)
    assert any("过饱和" in w for w in s["warnings"])


def test_redundant_pair_rejected():
    with pytest.raises(DomainError) as exc:
        ma.state_point(("tdp", "w"), 10.0, 0.0076)
    assert exc.value.code == "PARAM_REDUNDANT"


def test_reverse_lookup():
    base = ma.state_point(("t", "rh"), 20.0, 50.0)
    sols = ma.reverse_temperature(base["h_jkg"], "rh", 50.0)
    assert len(sols) == 1
    assert sols[0]["t_k"] == pytest.approx(base["t_k"], abs=0.05)


def test_low_pressure_allowed():
    s = ma.state_point(("t", "rh"), 20.0, 50.0, p_pa=80000)
    assert s["p_pa"] == 80000
    assert s["w_kgkg"] > 0.009


def test_invalid_temperature():
    with pytest.raises(DomainError):
        ma.state_point(("t", "rh"), 200.0, 50.0)