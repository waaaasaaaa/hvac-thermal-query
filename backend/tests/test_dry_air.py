"""干空气状态点（介质 air）：基准自检、参数对一致性、适用域与输运物性。"""

import pytest

from app.core import dry_air, fluid, state
from app.core.errors import DomainError

P_ATM = 101325.0


def _air(pair, **values):
    return state.state_point("air", pair, values)


def test_reference_state_zero_enthalpy_and_entropy():
    st = _air(("p", "t"), p=P_ATM, t=273.15)
    assert st["medium"] == "air"
    assert st["h_jkg"] == pytest.approx(0.0, abs=1e-6)
    assert st["s_jkgk"] == pytest.approx(0.0, abs=1e-9)
    assert st["reference"] == dry_air.REFERENCE
    assert st["phase"] == "气体"
    assert st["warnings"] == []


def test_standard_air_at_20c():
    """常温常压干空气：ρ≈1.204 kg/m³、cp≈1.006 kJ/(kg·K)、μ≈1.82e-5 Pa·s、λ≈0.0259 W/(m·K)。"""
    st = _air(("p", "t"), p=P_ATM, t=293.15)
    assert st["rho_kgm3"] == pytest.approx(1.204, abs=0.002)
    assert st["cp_jkgk"] == pytest.approx(1006.0, rel=1e-3)
    assert st["mu_pas"] == pytest.approx(1.82e-5, rel=0.01)
    assert st["lambda_wmk"] == pytest.approx(0.0259, rel=0.01)
    assert st["pr"] == pytest.approx(0.71, abs=0.01)
    # 派生量自洽：v = 1/ρ、ν = μ/ρ、κ = cp/cv、Pr = cp·μ/λ
    assert st["v_m3kg"] == pytest.approx(1.0 / st["rho_kgm3"], rel=1e-12)
    assert st["nu_m2s"] == pytest.approx(st["mu_pas"] / st["rho_kgm3"], rel=1e-12)
    assert st["gamma"] == pytest.approx(st["cp_jkgk"] / st["cv_jkgk"], rel=1e-12)
    assert st["pr"] == pytest.approx(st["cp_jkgk"] * st["mu_pas"] / st["lambda_wmk"], rel=1e-12)


def test_standard_density_at_0c():
    """标准状态（0 ℃、101.325 kPa）干空气密度 1.293 kg/m³（教科书通用值）。"""
    assert _air(("p", "t"), p=P_ATM, t=273.15)["rho_kgm3"] == pytest.approx(1.293, abs=0.001)


def test_enthalpy_shares_moist_air_module_reference():
    """与湿空气模块同一焓基准：干空气 h ≈ 1.006 t，−60~100 ℃ 内偏差 ≤ 0.2 kJ/kg。"""
    for t_c in (-60, -20, 0, 20, 40, 60, 80, 100):
        st = _air(("p", "t"), p=P_ATM, t=t_c + 273.15)
        assert st["h_jkg"] / 1000 == pytest.approx(1.006 * t_c, abs=0.2)


def test_agrees_with_duct_air_properties_near_ambient():
    """风管 / 局部阻力用理想气体 + Sutherland（fluid.air_properties）；常温常压下密度偏差 < 0.2%、黏度偏差 < 1%。"""
    for t_c in (-20, 0, 20, 40, 60, 80):
        st = _air(("p", "t"), p=P_ATM, t=t_c + 273.15)
        ref = fluid.air_properties(t_c, P_ATM)
        assert ref["rho_kgm3"] == pytest.approx(st["rho_kgm3"], rel=0.002)
        assert ref["mu_pas"] == pytest.approx(st["mu_pas"], rel=0.01)


@pytest.mark.parametrize("t_k, p_pa", [
    (213.15, P_ATM), (293.15, P_ATM), (473.15, P_ATM), (1273.15, P_ATM),
    (293.15, 60000.0), (293.15, 800000.0),
])
def test_same_state_different_pairs(t_k, p_pa):
    """FR-101：p+t、p+h、p+s 三种参数对求同一状态点，结果在显示精度内一致。"""
    base = _air(("p", "t"), p=p_pa, t=t_k)
    by_h = _air(("p", "h"), p=p_pa, h=base["h_jkg"])
    by_s = _air(("p", "s"), p=p_pa, s=base["s_jkgk"])
    for other in (by_h, by_s):
        assert other["t_k"] == pytest.approx(t_k, abs=1e-3)
        assert other["h_jkg"] == pytest.approx(base["h_jkg"], rel=1e-6)
        assert other["s_jkgk"] == pytest.approx(base["s_jkgk"], rel=1e-6)
        assert other["rho_kgm3"] == pytest.approx(base["rho_kgm3"], rel=1e-6)


def test_pair_order_is_ignored():
    base = _air(("p", "h"), p=P_ATM, h=50_000.0)
    assert _air(("h", "p"), p=P_ATM, h=50_000.0)["t_k"] == pytest.approx(base["t_k"], abs=1e-9)


def test_domain_boundaries_accept_edges():
    t_min, t_max, _, _ = dry_air._domain()
    assert _air(("p", "t"), p=P_ATM, t=t_min)["t_k"] == t_min
    assert _air(("p", "t"), p=P_ATM, t=t_max)["t_k"] == t_max
    assert _air(("p", "t"), p=dry_air.P_MIN_PA, t=293.15)["p_pa"] == dry_air.P_MIN_PA
    # 反解落在边界上时不因浮点舍入被误拦
    edge = _air(("p", "t"), p=P_ATM, t=t_max)
    assert _air(("p", "h"), p=P_ATM, h=edge["h_jkg"])["t_k"] == pytest.approx(t_max, abs=1e-3)


@pytest.mark.parametrize("values, code", [
    ({"p": P_ATM, "t": 120.0}, "AIR_T_BELOW_CRITICAL"),
    ({"p": P_ATM, "t": 2100.0}, "AIR_T_OUT_OF_RANGE"),
    ({"p": 100.0, "t": 293.15}, "AIR_P_OUT_OF_RANGE"),
    ({"p": 3.0e9, "t": 293.15}, "AIR_P_OUT_OF_RANGE"),
])
def test_inputs_outside_domain_are_rejected(values, code):
    with pytest.raises(DomainError) as exc:
        _air(("p", "t"), **values)
    assert exc.value.code == code


@pytest.mark.parametrize("key, value", [("h", -142_000.0), ("h", 3.0e6), ("s", -2000.0)])
def test_solved_state_outside_domain_is_rejected(key, value):
    """比焓 / 比熵反解出液空或超出方程上限的温度时不静默出数。"""
    with pytest.raises(DomainError) as exc:
        _air(("p", key), p=P_ATM, **{key: value})
    assert exc.value.code == "STATE_OUT_OF_RANGE"


@pytest.mark.parametrize("pair, values", [
    (("t", "h"), {"t": 293.15, "h": 20_117.76}),
    (("s", "t"), {"t": 293.15, "s": 71.08}),
])
def test_t_plus_h_or_s_is_redundant(pair, values):
    """干空气近理想气体，t+h / t+s 反解压力病态，不作为参数对提供。"""
    with pytest.raises(DomainError) as exc:
        _air(pair, **values)
    assert exc.value.code == "PARAM_REDUNDANT"


def test_unsupported_and_duplicate_pairs():
    with pytest.raises(DomainError) as exc:
        _air(("p", "x"), p=P_ATM, x=1.0)
    assert exc.value.code == "PARAM_COMBINATION_UNSUPPORTED"
    with pytest.raises(DomainError) as exc:
        _air(("p", "p"), p=P_ATM)
    assert exc.value.code == "PARAM_DUPLICATE"


def test_supercritical_pressure_warns():
    st = _air(("p", "t"), p=5.0e6, t=293.15)
    assert st["phase"] == "超临界流体"
    assert any("临界压力" in w for w in st["warnings"])


def test_high_temperature_warns_but_is_not_rejected():
    """高于 1300 K 仅提示定组分模型偏差增大，不拦截（硬上限是状态方程的 2000 K）。"""
    assert _air(("p", "t"), p=P_ATM, t=1300.0)["warnings"] == []
    warned = _air(("p", "t"), p=P_ATM, t=1300.1)
    assert warned["t_k"] == pytest.approx(1300.1)
    assert any("仅供参考" in w for w in warned["warnings"])


def test_media_catalog_lists_air():
    media = {m["medium"]: m for m in state.media_catalog()}
    assert media["air"]["label"] == "干空气"
    assert media["air"]["pairs"] == [["p", "t"], ["p", "h"], ["p", "s"]]
