"""局部阻力计算器测试：公式锚点、K=1 恒等、介质物性、错误分支、接口契约。

口径：只做公式层，不录表；数值只来自内置推导公式与用户手填。
"""

import math

import pytest
from fastapi.testclient import TestClient

from app.core import local_loss
from app.core.errors import DomainError
from app.core.fluid import air_properties
from app.core.water_pipe import water_properties
from app.main import app

RHO = 1.2

# A₁/A₂ = 0.5 的圆管组合（断面1 Φ400）
D1 = 0.4
D2 = 0.4 * math.sqrt(2.0)
AREA1 = math.pi * D1 * D1 / 4.0
AREA2 = math.pi * D2 * D2 / 4.0


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


# ---- 锚点 ----

def test_sudden_expansion_anchor():
    """A₁/A₂ = 0.5 → ζ = 0.25；ρ = 1.2、v₁ = 5 m/s → Z = 3.75 Pa。"""
    res = local_loss.solve("sudden_expansion", rho_kgm3=RHO, v_mps=5.0, d1_m=D1, d2_m=D2)
    assert res["zeta"] == pytest.approx(0.25)
    assert res["dynamic_pressure_pa"] == pytest.approx(RHO * 25.0 / 2.0)
    assert res["loss_pa"] == pytest.approx(3.75)
    assert res["section1"]["v_mps"] == pytest.approx(5.0)
    assert res["section2"]["v_mps"] == pytest.approx(2.5)
    assert res["section1"]["area_m2"] == pytest.approx(AREA1)
    assert res["ref_section"] == "section1"
    assert res["q_m3s"] == pytest.approx(AREA1 * 5.0)


def test_custom_anchor():
    """ζ = 1.5、ρ = 1.2、v = 5 m/s → Z = 22.5 Pa；基准断面由用户选。"""
    res = local_loss.solve("custom", rho_kgm3=RHO, v_mps=5.0, d1_m=0.5, d2_m=0.6,
                           zeta=1.5, ref_section="section1", source_note="教材表 5-3")
    assert res["zeta"] == pytest.approx(1.5)
    assert res["loss_pa"] == pytest.approx(22.5)
    assert res["zeta_source"] == "用户数据，未核对"
    assert any("未核对" in w for w in res["warnings"])
    assert res["source_note"] == "教材表 5-3"
    # 基准断面选断面2：v₂ = 5 反推 Q，A₁ = 4·A₂ → v₁ = 1.25
    res2 = local_loss.solve("custom", rho_kgm3=RHO, v_mps=5.0, d1_m=0.6, d2_m=0.3,
                            zeta=1.5, ref_section="section2", source_note="手册")
    assert res2["ref_section"] == "section2"
    assert res2["section2"]["v_mps"] == pytest.approx(5.0)
    assert res2["section1"]["v_mps"] == pytest.approx(1.25)
    assert res2["loss_pa"] == pytest.approx(22.5)


def test_sudden_contraction_sigma_anchor():
    """σ = 0.62 的精确值锚点 (1/0.62 − 1)²；动压基准 = 断面2。"""
    res = local_loss.solve("sudden_contraction", rho_kgm3=RHO, q_m3s=1.0, d1_m=D2, d2_m=D1, sigma=0.62)
    assert res["zeta"] == pytest.approx((1.0 / 0.62 - 1.0) ** 2, rel=1e-12)
    v2 = 1.0 / AREA1
    assert res["ref_section"] == "section2"
    assert res["dynamic_pressure_pa"] == pytest.approx(RHO * v2 * v2 / 2.0)
    assert res["loss_pa"] == pytest.approx(res["zeta"] * RHO * v2 * v2 / 2.0)
    # σ 缺省 0.62，标注经验常数
    default = local_loss.solve("sudden_contraction", rho_kgm3=RHO, q_m3s=1.0, d1_m=D2, d2_m=D1)
    assert default["sigma"] == pytest.approx(0.62)
    assert default["zeta"] == pytest.approx((1.0 / 0.62 - 1.0) ** 2, rel=1e-12)
    assert "经验常数" in default["sigma_note"]
    assert "经验常数" in default["zeta_source"]


def test_sudden_contraction_sigma_one_gives_zero_loss():
    res = local_loss.solve("sudden_contraction", rho_kgm3=RHO, q_m3s=1.0, d1_m=0.6, d2_m=0.4, sigma=1.0)
    assert res["zeta"] == pytest.approx(0.0, abs=1e-15)
    assert res["loss_pa"] == pytest.approx(0.0, abs=1e-15)


# ---- K = 1 恒等 ----

def test_gradual_expansion_k1_equals_sudden_expansion():
    common = {"rho_kgm3": RHO, "q_m3s": 1.0, "d1_m": D1, "d2_m": D2}
    se = local_loss.solve("sudden_expansion", **common)
    ge = local_loss.solve("gradual_expansion", k=1.0, **common)
    assert ge["zeta"] == pytest.approx(se["zeta"], rel=1e-12)
    assert ge["loss_pa"] == pytest.approx(se["loss_pa"], rel=1e-12)
    assert ge["ref_section"] == se["ref_section"]
    assert "突扩式" in ge["k_note"]


def test_gradual_contraction_k1_formula_identity():
    """K=1 时 ζ = (1 − A₂/A₁)²，动压基准 = 断面2。"""
    res = local_loss.solve("gradual_contraction", rho_kgm3=RHO, q_m3s=1.0, d1_m=D2, d2_m=D1, k=1.0)
    assert res["zeta"] == pytest.approx((1.0 - AREA1 / AREA2) ** 2, rel=1e-12)
    v2 = 1.0 / AREA1
    assert res["ref_section"] == "section2"
    assert res["loss_pa"] == pytest.approx(res["zeta"] * RHO * v2 * v2 / 2.0)
    assert res["k"] == pytest.approx(1.0)


# ---- 输入模式一致性 ----

def test_flow_and_velocity_inputs_consistent():
    """Q+断面输入 与 直接给基准断面风速 反推 Q，结果一致。"""
    via_q = local_loss.solve("sudden_expansion", rho_kgm3=RHO, q_m3s=1.0, d1_m=D1, d2_m=D2)
    v1 = 1.0 / AREA1
    via_v = local_loss.solve("sudden_expansion", rho_kgm3=RHO, v_mps=v1, d1_m=D1, d2_m=D2)
    assert via_v["q_m3s"] == pytest.approx(1.0, rel=1e-12)
    assert via_v["v_ref_mps"] == pytest.approx(via_q["v_ref_mps"], rel=1e-12)
    assert via_v["zeta"] == pytest.approx(via_q["zeta"], rel=1e-12)
    assert via_v["loss_pa"] == pytest.approx(via_q["loss_pa"], rel=1e-12)
    assert via_v["section2"]["v_mps"] == pytest.approx(via_q["section2"]["v_mps"], rel=1e-12)


# ---- 介质 ----

def test_air_medium_rho_from_air_properties():
    res = local_loss.solve("sudden_expansion", q_m3s=1.0, d1_m=D1, d2_m=D2, t_c=30.0)
    air = air_properties(30.0, 101325.0)
    assert res["fluid"]["rho_kgm3"] == pytest.approx(air["rho_kgm3"], rel=1e-12)
    v1 = 1.0 / AREA1
    assert res["loss_pa"] == pytest.approx(res["zeta"] * air["rho_kgm3"] * v1 * v1 / 2.0)


def test_water_medium_rho_from_water_pipe():
    res = local_loss.solve("sudden_contraction", medium="water", q_m3s=0.01, d1_m=0.1, d2_m=0.05, sigma=0.62)
    wp = water_properties(20.0, 101325.0)
    assert res["fluid"]["rho_kgm3"] == pytest.approx(wp["rho_kgm3"], rel=1e-12)
    assert "IF97" in res["fluid"]["rho_source"]
    v2 = 0.01 / (math.pi * 0.05 * 0.05 / 4.0)
    assert res["loss_pa"] == pytest.approx(res["zeta"] * wp["rho_kgm3"] * v2 * v2 / 2.0)


# ---- 错误分支 ----

def test_k_required_for_gradual():
    with pytest.raises(DomainError) as exc:
        local_loss.solve("gradual_expansion", rho_kgm3=RHO, q_m3s=1.0, d1_m=D1, d2_m=D2)
    assert exc.value.code == "K_REQUIRED"
    with pytest.raises(DomainError) as exc:
        local_loss.solve("gradual_contraction", rho_kgm3=RHO, q_m3s=1.0, d1_m=D2, d2_m=D1)
    assert exc.value.code == "K_REQUIRED"


def test_k_nonpositive_invalid():
    with pytest.raises(DomainError) as exc:
        local_loss.solve("gradual_expansion", rho_kgm3=RHO, q_m3s=1.0, d1_m=D1, d2_m=D2, k=0.0)
    assert exc.value.code == "K_INVALID"


def test_sigma_out_of_range():
    for bad in (0.0, -0.1, 1.0001, 1.5):
        with pytest.raises(DomainError) as exc:
            local_loss.solve("sudden_contraction", rho_kgm3=RHO, q_m3s=1.0, d1_m=D2, d2_m=D1, sigma=bad)
        assert exc.value.code == "SIGMA_OUT_OF_RANGE"


def test_nonpositive_dimensions():
    with pytest.raises(DomainError) as exc:
        local_loss.solve("sudden_expansion", rho_kgm3=RHO, v_mps=5.0, d1_m=-0.4, d2_m=0.6)
    assert exc.value.code == "DIMENSION_NONPOSITIVE"
    with pytest.raises(DomainError) as exc:
        local_loss.solve("sudden_expansion", rho_kgm3=RHO, v_mps=5.0,
                         shape1="rect", a1_m=0.5, b1_m=0.0, d2_m=0.6)
    assert exc.value.code == "DIMENSION_NONPOSITIVE"


def test_area_order_invalid():
    # A₁ > A₂
    with pytest.raises(DomainError) as exc:
        local_loss.solve("sudden_expansion", rho_kgm3=RHO, q_m3s=1.0, d1_m=0.6, d2_m=0.4)
    assert exc.value.code == "AREA_ORDER_INVALID"
    # A₁ = A₂ 也不允许
    with pytest.raises(DomainError) as exc:
        local_loss.solve("sudden_expansion", rho_kgm3=RHO, q_m3s=1.0, d1_m=0.5, d2_m=0.5)
    assert exc.value.code == "AREA_ORDER_INVALID"
    # 突缩方向相反
    with pytest.raises(DomainError) as exc:
        local_loss.solve("sudden_contraction", rho_kgm3=RHO, q_m3s=1.0, d1_m=D1, d2_m=D2)
    assert exc.value.code == "AREA_ORDER_INVALID"


def test_custom_requires_zeta_and_source():
    with pytest.raises(DomainError) as exc:
        local_loss.solve("custom", rho_kgm3=RHO, v_mps=5.0, d1_m=0.5, d2_m=0.6, source_note="x")
    assert exc.value.code == "CUSTOM_ZETA_REQUIRED"
    with pytest.raises(DomainError) as exc:
        local_loss.solve("custom", rho_kgm3=RHO, v_mps=5.0, d1_m=0.5, d2_m=0.6, zeta=1.5)
    assert exc.value.code == "CUSTOM_SOURCE_REQUIRED"
    with pytest.raises(DomainError) as exc:  # 空白出处同样拒绝
        local_loss.solve("custom", rho_kgm3=RHO, v_mps=5.0, d1_m=0.5, d2_m=0.6, zeta=1.5, source_note="   ")
    assert exc.value.code == "CUSTOM_SOURCE_REQUIRED"


def test_input_pair_and_nonpositive_inputs():
    with pytest.raises(DomainError) as exc:  # Q 与 v 都未给
        local_loss.solve("sudden_expansion", rho_kgm3=RHO, d1_m=D1, d2_m=D2)
    assert exc.value.code == "INPUT_PAIR_REQUIRED"
    with pytest.raises(DomainError) as exc:  # Q 与 v 同时给
        local_loss.solve("sudden_expansion", rho_kgm3=RHO, q_m3s=1.0, v_mps=5.0, d1_m=D1, d2_m=D2)
    assert exc.value.code == "INPUT_PAIR_REQUIRED"
    with pytest.raises(DomainError) as exc:
        local_loss.solve("sudden_expansion", rho_kgm3=RHO, q_m3s=0.0, d1_m=D1, d2_m=D2)
    assert exc.value.code == "FLOW_NONPOSITIVE"
    with pytest.raises(DomainError) as exc:
        local_loss.solve("sudden_expansion", rho_kgm3=RHO, v_mps=-1.0, d1_m=D1, d2_m=D2)
    assert exc.value.code == "VELOCITY_NONPOSITIVE"


def test_invalid_fitting_and_medium():
    with pytest.raises(DomainError) as exc:
        local_loss.solve("elbow", rho_kgm3=RHO, v_mps=5.0, d1_m=D1, d2_m=D2)
    assert exc.value.code == "FITTING_INVALID"
    with pytest.raises(DomainError) as exc:
        local_loss.solve("custom", medium="oil", rho_kgm3=RHO, v_mps=5.0, d1_m=D1, d2_m=D2,
                         zeta=1.0, source_note="x")
    assert exc.value.code == "MEDIUM_INVALID"


# ---- 接口契约 ----

def test_api_local_resistance_ok(client):
    r = client.post("/api/v1/localresistance/solve", json={
        "fitting": "sudden_expansion", "q_m3s": 1.0, "d1_m": D1, "d2_m": D2,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["zeta"] == pytest.approx(0.25, rel=1e-9)
    assert body["loss_pa"] > 0
    assert body["ref_section"] == "section1"
    assert "公式推导" in body["source"]
    assert body["versions"]["app"]


def test_api_local_resistance_domain_error(client):
    r = client.post("/api/v1/localresistance/solve", json={
        "fitting": "sudden_expansion", "q_m3s": 1.0, "d1_m": 0.6, "d2_m": 0.4,
    })
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "AREA_ORDER_INVALID"
    assert body["message"]
    assert "detail" in body
