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


# ---- 排气罩（08K106，fitting="exhaust_hood"） ----

def test_hood_anchor_steel():
    """钢制条缝罩（slot_seam_hood_steel）：ζ=2.34、v=8 m/s、ρ=1.2 → Z = 89.856 Pa。"""
    res = local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", rho_kgm3=RHO, v_mps=8.0)
    assert res["zeta"] == pytest.approx(2.34)
    assert res["loss_pa"] == pytest.approx(89.856, rel=1e-12)
    assert res["dynamic_pressure_pa"] == pytest.approx(RHO * 64.0 / 2.0)
    assert res["category"] == "槽边"
    assert res["name"] == "条缝式槽边排气罩"
    assert res["spec"] == "钢制"
    assert res["basis"] == "条缝口风速"
    assert res["page"] == "110"
    assert res["v_basis_min_mps"] == pytest.approx(7.0)
    assert res["v_basis_max_mps"] == pytest.approx(10.0)
    assert res["source"] == "08K106《工业通风排气罩》第 110 页"
    assert "Z = ζ·ρ·v²/2" in res["formula"]
    # ρ 用户指定 → 标注未使用物性模型；其余无警告
    assert any("未使用介质物性模型" in w for w in res["warnings"])
    assert not any("推荐" in w for w in res["warnings"])


def test_hood_anchor_plastic():
    """塑料条缝罩（slot_seam_hood_plastic）：ζ=3.0、v=8 m/s、ρ=1.2 → Z = 115.2 Pa。"""
    res = local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_plastic", rho_kgm3=RHO, v_mps=8.0)
    assert res["zeta"] == pytest.approx(3.0)
    assert res["loss_pa"] == pytest.approx(115.2, rel=1e-12)
    assert res["spec"] == "塑料"
    assert res["source"] == "08K106《工业通风排气罩》第 110 页"


def test_hood_rho_follows_air_properties():
    """medium 固定 air：ρ 缺省走 air_properties(t_c, p_pa)，warnings 为空（推荐风速内）。"""
    res = local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", v_mps=8.0, t_c=30.0)
    air = air_properties(30.0, 101325.0)
    assert res["medium"] == "air"
    assert res["fluid"]["rho_kgm3"] == pytest.approx(air["rho_kgm3"], rel=1e-12)
    assert res["loss_pa"] == pytest.approx(2.34 * air["rho_kgm3"] * 64.0 / 2.0)
    assert res["warnings"] == []


def test_hood_q_section_matches_v_input():
    """Q+断面输入 与 v 直接输入 一致（圆断面与矩形断面）。"""
    d = 0.5
    q = 8.0 * math.pi * d * d / 4.0
    via_q = local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", rho_kgm3=RHO, q_m3s=q, d_m=d)
    via_v = local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", rho_kgm3=RHO, v_mps=8.0)
    assert via_q["v_mps"] == pytest.approx(8.0, rel=1e-12)
    assert via_q["loss_pa"] == pytest.approx(via_v["loss_pa"], rel=1e-12)
    assert via_q["q_m3s"] == pytest.approx(q)
    assert via_q["section"]["shape"] == "round"
    assert via_q["section"]["label"] == "Φ500"
    assert via_q["section"]["v_mps"] == pytest.approx(8.0)
    # 矩形：0.4×0.5 = 0.2 m²，Q = 1.6 → v = 8
    via_rect = local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", rho_kgm3=RHO,
                                q_m3s=1.6, shape="rect", a_m=0.4, b_m=0.5)
    assert via_rect["v_mps"] == pytest.approx(8.0, rel=1e-12)
    assert via_rect["loss_pa"] == pytest.approx(89.856, rel=1e-12)
    assert via_rect["section"]["label"] == "400×500"


def test_hood_v_out_of_range_warns_but_computes():
    """v 超推荐范围 → warnings 提示（不报错），Z 正常。"""
    over = local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", v_mps=11.0)
    assert any("超出 08K106 推荐上限 10" in w for w in over["warnings"])
    assert over["loss_pa"] == pytest.approx(2.34 * over["fluid"]["rho_kgm3"] * 121.0 / 2.0)
    under = local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", v_mps=5.0)
    assert any("低于 08K106 推荐下限 7" in w for w in under["warnings"])
    # 边界值（7 与 10）不提示
    for v in (7.0, 10.0):
        ok = local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", v_mps=v)
        assert not any("推荐" in w for w in ok["warnings"])


def test_hood_unknown_id_domain_error():
    with pytest.raises(DomainError) as exc:
        local_loss.solve("exhaust_hood", hood_id="nope", v_mps=8.0)
    assert exc.value.code == "HOOD_UNKNOWN"
    assert "slot_seam_hood_steel" in exc.value.detail["allowed"]
    assert "slot_seam_hood_plastic" in exc.value.detail["allowed"]


def test_hood_medium_must_be_air():
    with pytest.raises(DomainError) as exc:
        local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", medium="water", v_mps=8.0)
    assert exc.value.code == "MEDIUM_INVALID"


def test_hood_id_required():
    with pytest.raises(DomainError) as exc:
        local_loss.solve("exhaust_hood", v_mps=8.0)
    assert exc.value.code == "HOOD_ID_REQUIRED"


def test_hood_row_without_zeta_rejected():
    """原文只给绝对压损/限值、未给 ζ 的行（如钢制通风柜）无法按 ζ 公式计算。"""
    with pytest.raises(DomainError) as exc:
        local_loss.solve("exhaust_hood", hood_id="steel_fume_cupboard", v_mps=0.5)
    assert exc.value.code == "HOOD_ZETA_MISSING"


def test_hood_input_pair_and_section_errors():
    with pytest.raises(DomainError) as exc:  # Q 与 v 都未给
        local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel")
    assert exc.value.code == "INPUT_PAIR_REQUIRED"
    with pytest.raises(DomainError) as exc:  # Q 与 v 同时给
        local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", q_m3s=1.0, v_mps=8.0)
    assert exc.value.code == "INPUT_PAIR_REQUIRED"
    with pytest.raises(DomainError) as exc:  # Q 输入但断面缺尺寸
        local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", q_m3s=1.0)
    assert exc.value.code == "SECTION_DIMENSIONS_REQUIRED"
    with pytest.raises(DomainError) as exc:
        local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", v_mps=0.0)
    assert exc.value.code == "VELOCITY_NONPOSITIVE"
    with pytest.raises(DomainError) as exc:
        local_loss.solve("exhaust_hood", hood_id="slot_seam_hood_steel", q_m3s=-1.0, d_m=0.5)
    assert exc.value.code == "FLOW_NONPOSITIVE"


def test_api_meta_contains_exhaust_hoods(client):
    r = client.get("/api/v1/meta")
    assert r.status_code == 200
    hoods = r.json()["exhaust_hoods"]
    assert len(hoods) >= 80
    ids = {h["hood_id"] for h in hoods}
    assert {"slot_seam_hood_steel", "slot_seam_hood_plastic", "steel_fume_cupboard"} <= ids
    steel = next(h for h in hoods if h["hood_id"] == "slot_seam_hood_steel")
    assert steel["category"] == "槽边"
    assert steel["name"] == "条缝式槽边排气罩"
    assert steel["spec"] == "钢制"
    assert steel["basis"] == "条缝口风速"
    assert steel["v_basis_min_mps"] == pytest.approx(7.0)
    assert steel["v_basis_max_mps"] == pytest.approx(10.0)
    assert steel["page"] == "110"
    assert steel["note"]


def test_api_local_resistance_hood_ok(client):
    r = client.post("/api/v1/localresistance/solve", json={
        "fitting": "exhaust_hood", "hood_id": "slot_seam_hood_steel", "v_mps": 8.0, "rho_kgm3": 1.2,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["zeta"] == pytest.approx(2.34)
    assert body["loss_pa"] == pytest.approx(89.856, rel=1e-9)
    assert body["hood_id"] == "slot_seam_hood_steel"
    assert body["source"].startswith("08K106")
    assert body["versions"]["app"]


def test_api_local_resistance_hood_unknown_422(client):
    r = client.post("/api/v1/localresistance/solve", json={
        "fitting": "exhaust_hood", "hood_id": "nope", "v_mps": 8.0,
    })
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "HOOD_UNKNOWN"
    assert body["detail"]["allowed"]


# ---- 风道管件（《通风工程》附录5，fitting="duct_fitting"） ----

def test_duct_fitting_single_param_anchor():
    """伞形风帽（管边尖锐）进风 h_d0=0.5 → ζ=1.31；ρ=1.2、v=8 m/s → Z = 1.31·1.2·64/2 = 50.304 Pa。"""
    res = local_loss.solve("duct_fitting", fitting_id="cap_umbrella_plain", fitting_spec="进风",
                           fitting_params={"h_d0": 0.5}, rho_kgm3=RHO, v_mps=8.0)
    assert res["zeta"] == pytest.approx(1.31)
    assert res["loss_pa"] == pytest.approx(1.31 * RHO * 64.0 / 2.0, rel=1e-12)
    assert res["dynamic_pressure_pa"] == pytest.approx(RHO * 64.0 / 2.0)
    assert res["params"]["h_d0"] == {"user": 0.5, "table": 0.5}
    assert res["spec"] == "进风"
    assert res["page"] == "363"
    assert res["zeta_source"] == "《通风工程》附录5 表列值"
    assert res["source"] == "《通风工程》（王汉青）附录5 第 363 页"
    assert "basis" in res["formula"]  # formula 注明 v 为 basis 所指断面的基准速度
    assert res["medium"] == "air"
    # ρ 用户指定 → 标注未使用物性模型（同 exhaust_hood 惯例），其余无警告
    assert any("未使用介质物性模型" in w for w in res["warnings"])
    assert len(res["warnings"]) == 1


def test_duct_fitting_no_param_rho_default_air():
    """减缩管（条目10）单行 ζ=0.10、无参数轴、无规格；ρ 缺省走 air_properties(t_c, p_pa)。"""
    res = local_loss.solve("duct_fitting", fitting_id="gradual_contraction_le45deg", v_mps=6.0, t_c=30.0)
    air = air_properties(30.0, 101325.0)
    assert res["zeta"] == pytest.approx(0.10)
    assert res["fluid"]["rho_kgm3"] == pytest.approx(air["rho_kgm3"], rel=1e-12)
    assert res["loss_pa"] == pytest.approx(0.10 * air["rho_kgm3"] * 36.0 / 2.0, rel=1e-12)
    assert res["params"] == {}
    assert res["spec"] is None
    assert res["warnings"] == []


def test_duct_fitting_multi_param_negative_zeta():
    """合流三通 30°（ζ₂ 块）：l2_l3=0.1、f2_f3=0.2 → ζ=−0.46（负 ζ 表列值照录）。"""
    res = local_loss.solve("duct_fitting", fitting_id="converging_tee_30deg_gt_z2",
                           fitting_params={"l2_l3": 0.1, "f2_f3": 0.2}, rho_kgm3=RHO, v_mps=5.0)
    assert res["zeta"] == pytest.approx(-0.46)
    assert res["loss_pa"] == pytest.approx(-0.46 * RHO * 25.0 / 2.0, rel=1e-12)
    assert res["params"]["l2_l3"] == {"user": 0.1, "table": 0.1}
    assert res["params"]["f2_f3"] == {"user": 0.2, "table": 0.2}


def test_duct_fitting_q_input_matches_v_input():
    """Q+基准断面输入 与 v 直接输入一致（round 与 rect 断面，同 exhaust_hood 口径）。"""
    d = 0.5
    q = 8.0 * math.pi * d * d / 4.0
    common = {"fitting_id": "cap_umbrella_plain", "fitting_spec": "进风",
              "fitting_params": {"h_d0": 0.5}, "rho_kgm3": RHO}
    via_q = local_loss.solve("duct_fitting", q_m3s=q, d_m=d, **common)
    via_v = local_loss.solve("duct_fitting", v_mps=8.0, **common)
    assert via_q["v_mps"] == pytest.approx(8.0, rel=1e-12)
    assert via_q["loss_pa"] == pytest.approx(via_v["loss_pa"], rel=1e-12)
    assert via_q["q_m3s"] == pytest.approx(q)
    assert via_q["section"]["label"] == "Φ500"
    assert via_v["section"] is None
    # 矩形：0.4×0.5 = 0.2 m²，Q = 1.6 → v = 8
    via_rect = local_loss.solve("duct_fitting", q_m3s=1.6, shape="rect", a_m=0.4, b_m=0.5, **common)
    assert via_rect["v_mps"] == pytest.approx(8.0, rel=1e-12)
    assert via_rect["section"]["label"] == "400×500"


def test_duct_fitting_cross_anchor_expansion_matches_formula():
    """条目8 查表 ζ₁(f1_f2=0.5)=0.25 与公式构件 ζ=(1−A₁/A₂)² 恒等（交叉锚点）。"""
    table = local_loss.solve("duct_fitting", fitting_id="sudden_expansion_area_ratio",
                             fitting_params={"f1_f2": 0.5}, rho_kgm3=RHO, v_mps=5.0)
    formula = local_loss.solve("sudden_expansion", rho_kgm3=RHO, v_mps=5.0, d1_m=D1, d2_m=D2)
    assert table["zeta"] == pytest.approx(0.25)
    assert table["zeta"] == pytest.approx(formula["zeta"], rel=1e-12)


def test_duct_fitting_contraction_anchor_differs_from_sigma_formula():
    """条目9 查表 ζ₂(f1_f2=0.5)=0.30 与公式构件 (1/σ−1)²（σ=0.62）≈0.377 不同源，各自锚定。"""
    table = local_loss.solve("duct_fitting", fitting_id="sudden_contraction_area_ratio",
                             fitting_params={"f1_f2": 0.5}, rho_kgm3=RHO, v_mps=5.0)
    formula = local_loss.solve("sudden_contraction", rho_kgm3=RHO, v_mps=5.0, d1_m=D2, d2_m=D1)
    assert table["zeta"] == pytest.approx(0.30)
    assert formula["zeta"] == pytest.approx((1.0 / 0.62 - 1.0) ** 2, rel=1e-12)
    assert table["zeta"] != pytest.approx(formula["zeta"])  # 查表值与 σ 经验公式不同源


def test_duct_fitting_unknown_id_lists_allowed():
    with pytest.raises(DomainError) as exc:
        local_loss.solve("duct_fitting", fitting_id="nope", v_mps=8.0)
    assert exc.value.code == "DUCT_FITTING_UNKNOWN"
    assert "cap_umbrella_plain" in exc.value.detail["allowed"]
    assert len(set(exc.value.detail["allowed"])) == 67  # detail.allowed 全量 67 个 id


def test_duct_fitting_id_required():
    with pytest.raises(DomainError) as exc:
        local_loss.solve("duct_fitting", v_mps=8.0)
    assert exc.value.code == "DUCT_FITTING_ID_REQUIRED"


def test_duct_fitting_medium_must_be_air():
    with pytest.raises(DomainError) as exc:
        local_loss.solve("duct_fitting", fitting_id="gradual_contraction_le45deg",
                         medium="water", v_mps=8.0)
    assert exc.value.code == "MEDIUM_INVALID"


def test_duct_fitting_spec_required_and_unknown():
    with pytest.raises(DomainError) as exc:  # 多规格条目缺 fitting_spec
        local_loss.solve("duct_fitting", fitting_id="cap_umbrella_plain",
                         fitting_params={"h_d0": 0.5}, v_mps=8.0)
    assert exc.value.code == "DUCT_FITTING_PARAM_MISSING"
    assert "进风" in exc.value.detail["spec_allowed"]
    assert "排风" in exc.value.detail["spec_allowed"]
    with pytest.raises(DomainError) as exc:  # 目录外 spec
        local_loss.solve("duct_fitting", fitting_id="cap_umbrella_plain", fitting_spec="侧送",
                         fitting_params={"h_d0": 0.5}, v_mps=8.0)
    assert exc.value.code == "DUCT_FITTING_PARAM_UNKNOWN"
    assert "进风" in exc.value.detail["spec_allowed"]


def test_duct_fitting_param_missing_and_unknown():
    with pytest.raises(DomainError) as exc:  # 缺参数轴：detail 列出需要的参数名与允许值
        local_loss.solve("duct_fitting", fitting_id="cap_umbrella_plain", fitting_spec="进风", v_mps=8.0)
    assert exc.value.code == "DUCT_FITTING_PARAM_MISSING"
    assert "h_d0" in exc.value.detail["required"]
    assert 0.5 in exc.value.detail["required"]["h_d0"]
    with pytest.raises(DomainError) as exc:  # 轴外值：detail 给出该轴允许值
        local_loss.solve("duct_fitting", fitting_id="cap_umbrella_plain", fitting_spec="进风",
                         fitting_params={"h_d0": 0.55}, v_mps=8.0)
    assert exc.value.code == "DUCT_FITTING_PARAM_UNKNOWN"
    assert exc.value.detail["param"] == "h_d0"
    assert 0.5 in exc.value.detail["allowed"] and 0.6 in exc.value.detail["allowed"]


def test_duct_fitting_label_axis_not_queryable():
    """范围标签列仅入目录：No1 变体 f3_f1 轴只有 0~1.0 标签，任何数值都不可查询。"""
    with pytest.raises(DomainError) as exc:
        local_loss.solve("duct_fitting", fitting_id="diverging_tee_straight",
                         fitting_spec="No1（α=15°~90°）",
                         fitting_params={"v3_v1": 0.5, "f3_f1": 1.0}, v_mps=5.0)
    assert exc.value.code == "DUCT_FITTING_PARAM_UNKNOWN"
    assert exc.value.detail["param"] == "f3_f1"
    assert exc.value.detail["allowed"] == []
    assert "0~1.0" in exc.value.detail["labels"]


def test_duct_fitting_sparse_combo_rejected():
    """原文“—”格不落行：L2/L1=0.7 行的 F2/F1=0.25 格为“—”，两轴各自合法但组合不存在。"""
    with pytest.raises(DomainError) as exc:
        local_loss.solve("duct_fitting", fitting_id="rect_tee_90_supply_z2",
                         fitting_params={"l2_l1": 0.7, "f2_f1": 0.25}, v_mps=5.0)
    assert exc.value.code == "DUCT_FITTING_PARAM_UNKNOWN"
    assert exc.value.detail["params"] == {"l2_l1": 0.7, "f2_f1": 0.25}


def test_duct_fitting_zeta_missing_points_to_custom():
    """条目11 圆形和方形弯头为曲线图：ζ 未给 → DUCT_FITTING_ZETA_MISSING，指引改用 custom。"""
    with pytest.raises(DomainError) as exc:
        local_loss.solve("duct_fitting", fitting_id="elbow_round_square_curve", v_mps=5.0)
    assert exc.value.code == "DUCT_FITTING_ZETA_MISSING"
    assert "custom" in exc.value.message
    assert exc.value.detail["page"] == "364"


def test_duct_fitting_extra_param_warns_but_ignores():
    res = local_loss.solve("duct_fitting", fitting_id="cap_umbrella_plain", fitting_spec="进风",
                           fitting_params={"h_d0": 0.5, "v2_v1": 1.0}, rho_kgm3=RHO, v_mps=8.0)
    assert any("不属于该管件参数轴" in w for w in res["warnings"])
    assert res["zeta"] == pytest.approx(1.31)  # 多余参数不影响查表结果


def test_duct_fitting_input_pair_and_section_errors():
    with pytest.raises(DomainError) as exc:  # Q 与 v 都未给
        local_loss.solve("duct_fitting", fitting_id="gradual_contraction_le45deg")
    assert exc.value.code == "INPUT_PAIR_REQUIRED"
    with pytest.raises(DomainError) as exc:  # Q 与 v 同时给
        local_loss.solve("duct_fitting", fitting_id="gradual_contraction_le45deg",
                         q_m3s=1.0, v_mps=6.0)
    assert exc.value.code == "INPUT_PAIR_REQUIRED"
    with pytest.raises(DomainError) as exc:  # Q 输入但断面缺尺寸
        local_loss.solve("duct_fitting", fitting_id="gradual_contraction_le45deg", q_m3s=1.0)
    assert exc.value.code == "SECTION_DIMENSIONS_REQUIRED"
    with pytest.raises(DomainError) as exc:
        local_loss.solve("duct_fitting", fitting_id="gradual_contraction_le45deg", v_mps=0.0)
    assert exc.value.code == "VELOCITY_NONPOSITIVE"
    with pytest.raises(DomainError) as exc:
        local_loss.solve("duct_fitting", fitting_id="gradual_contraction_le45deg",
                         q_m3s=-1.0, d_m=0.5)
    assert exc.value.code == "FLOW_NONPOSITIVE"
    with pytest.raises(DomainError) as exc:
        local_loss.solve("duct_fitting", fitting_id="gradual_contraction_le45deg",
                         v_mps=6.0, rho_kgm3=0.0)
    assert exc.value.code == "RHO_NONPOSITIVE"


def test_api_meta_contains_duct_fittings(client):
    r = client.get("/api/v1/meta")
    assert r.status_code == 200
    catalog = r.json()["duct_fittings"]
    assert len({e["fitting_id"] for e in catalog}) == 67  # 67 个 fitting_id 全量下发
    plain = next(e for e in catalog if e["fitting_id"] == "cap_umbrella_plain" and e["spec"] == "进风")
    assert plain["params"][0]["name"] == "h_d0"
    assert 0.5 in plain["params"][0]["values"]
    assert "inf" in plain["params"][0]["values"]  # ∞ 标签仅入目录
    hit = next(x for x in plain["entries"] if x["params"]["h_d0"] == 0.5)
    assert hit["zeta"] == pytest.approx(1.31)
    curve = next(e for e in catalog if e["fitting_id"] == "elbow_round_square_curve")
    assert curve["zeta"] is None  # 曲线图仅可人工查图，DUCT_FITTING_ZETA_MISSING 从界面可达
    nospec = next(e for e in catalog if e["fitting_id"] == "gradual_contraction_le45deg")
    assert nospec["spec"] is None  # 单（无）规格条目 spec=null
    assert nospec["zeta"] == pytest.approx(0.10)


def test_api_local_resistance_duct_fitting_ok(client):
    r = client.post("/api/v1/localresistance/solve", json={
        "fitting": "duct_fitting", "fitting_id": "converging_tee_30deg_gt_z2",
        "fitting_params": {"l2_l3": 0.1, "f2_f3": 0.2}, "v_mps": 5.0, "rho_kgm3": 1.2,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["zeta"] == pytest.approx(-0.46, rel=1e-9)
    assert body["source"].startswith("《通风工程》")
    assert body["versions"]["app"]


def test_api_local_resistance_duct_fitting_unknown_422(client):
    r = client.post("/api/v1/localresistance/solve", json={
        "fitting": "duct_fitting", "fitting_id": "nope", "v_mps": 8.0,
    })
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "DUCT_FITTING_UNKNOWN"
    assert "cap_umbrella_plain" in body["detail"]["allowed"]


# ---- 风道管件补充锚点（阀门/弯头/风口类，与前文风帽/三通锚点不同类别；ζ 已对照附录5 原书页核实） ----

def test_duct_fitting_valve_anchor_butterfly_damper():
    """圆形风道内蝶阀 α=30° → ζ=3.80（附录5 第 377 页 序号49，原书页已核对）；ρ=1.2、v=6 m/s → Z = 3.80·1.2·36/2 = 82.08 Pa。"""
    res = local_loss.solve("duct_fitting", fitting_id="round_butterfly_damper",
                           fitting_params={"alpha_deg": 30}, rho_kgm3=RHO, v_mps=6.0)
    assert res["zeta"] == pytest.approx(3.80)
    assert res["dynamic_pressure_pa"] == pytest.approx(RHO * 36.0 / 2.0)
    assert res["loss_pa"] == pytest.approx(3.80 * RHO * 36.0 / 2.0, rel=1e-12)
    assert res["params"]["alpha_deg"] == {"user": 30, "table": 30.0}
    assert res["category"] == "阀门"
    assert res["name"] == "圆形风道内蝶阀"
    assert res["page"] == "377"
    assert res["zeta_source"] == "《通风工程》附录5 表列值"
    assert res["source"] == "《通风工程》（王汉青）附录5 第 377 页"
    # ρ 用户指定 → 标注未使用物性模型
    assert any("未使用介质物性模型" in w for w in res["warnings"])


def test_duct_fitting_bend_and_grille_anchors():
    """矩形弯管 r/b=1.0、a/b=1.0（双参数轴）→ ζ=0.21、Z = 0.21·1.2·16/2 = 2.016 Pa（第 365 页）；侧面送风口（无参数）→ ζ=2.04、Z = 2.04·1.2·25/2 = 30.6 Pa（第 375 页）。"""
    bend = local_loss.solve("duct_fitting", fitting_id="elbow_rect_bend",
                            fitting_params={"r_b": 1.0, "a_b": 1.0}, rho_kgm3=RHO, v_mps=4.0)
    assert bend["zeta"] == pytest.approx(0.21)
    assert bend["dynamic_pressure_pa"] == pytest.approx(RHO * 16.0 / 2.0)
    assert bend["loss_pa"] == pytest.approx(2.016, rel=1e-12)
    assert bend["params"]["r_b"] == {"user": 1.0, "table": 1.0}
    assert bend["params"]["a_b"] == {"user": 1.0, "table": 1.0}
    assert bend["page"] == "365"
    grille = local_loss.solve("duct_fitting", fitting_id="side_grille_supply", rho_kgm3=RHO, v_mps=5.0)
    assert grille["zeta"] == pytest.approx(2.04)
    assert grille["dynamic_pressure_pa"] == pytest.approx(RHO * 25.0 / 2.0)
    assert grille["loss_pa"] == pytest.approx(30.6, rel=1e-12)
    assert grille["params"] == {}  # 无参数轴条目
    assert grille["name"] == "侧面送风口"
    assert grille["page"] == "375"


def test_duct_fitting_valve_q_vs_v_round_and_rect():
    """蝶阀 Q+断面输入 与 v 直接输入一致（圆断面与矩形断面各一，同 exhaust_hood 口径）。"""
    common = {"fitting_id": "round_butterfly_damper", "fitting_params": {"alpha_deg": 30}, "rho_kgm3": RHO}
    d = 0.4
    q = 6.0 * math.pi * d * d / 4.0  # 圆断面 Φ400：Q = v·A → v = 6 m/s
    via_q = local_loss.solve("duct_fitting", q_m3s=q, d_m=d, **common)
    via_v = local_loss.solve("duct_fitting", v_mps=6.0, **common)
    assert via_q["v_mps"] == pytest.approx(6.0, rel=1e-12)
    assert via_q["loss_pa"] == pytest.approx(via_v["loss_pa"], rel=1e-12)
    assert via_q["dynamic_pressure_pa"] == pytest.approx(via_v["dynamic_pressure_pa"], rel=1e-12)
    assert via_q["zeta"] == pytest.approx(via_v["zeta"], rel=1e-12)
    assert via_q["q_m3s"] == pytest.approx(q)
    assert via_q["section"]["shape"] == "round"
    assert via_q["section"]["label"] == "Φ400"
    assert via_v["section"] is None
    # 矩形：0.5×0.4 = 0.2 m²，Q = 1.2 → v = 6
    via_rect = local_loss.solve("duct_fitting", q_m3s=1.2, shape="rect", a_m=0.5, b_m=0.4, **common)
    assert via_rect["v_mps"] == pytest.approx(6.0, rel=1e-12)
    assert via_rect["loss_pa"] == pytest.approx(82.08, rel=1e-12)
    assert via_rect["section"]["label"] == "500×400"


def test_duct_fitting_rho_default_air_and_user_override():
    """ρ 缺省走 air_properties(t_c, p_pa) 且 warnings 为空；用户指定 ρ → rho_source=用户指定 + 未使用物性模型警告。"""
    default = local_loss.solve("duct_fitting", fitting_id="side_grille_supply", v_mps=5.0, t_c=35.0)
    air = air_properties(35.0, 101325.0)
    assert default["medium"] == "air"
    assert default["fluid"]["rho_kgm3"] == pytest.approx(air["rho_kgm3"], rel=1e-12)
    assert default["fluid"]["rho_source"].startswith("core.fluid.air_properties")
    assert default["loss_pa"] == pytest.approx(2.04 * air["rho_kgm3"] * 25.0 / 2.0, rel=1e-12)
    assert default["warnings"] == []
    user = local_loss.solve("duct_fitting", fitting_id="side_grille_supply", rho_kgm3=1.2, v_mps=5.0)
    assert user["fluid"]["rho_kgm3"] == pytest.approx(1.2)
    assert user["fluid"]["rho_source"] == "用户指定"
    assert any("未使用介质物性模型" in w for w in user["warnings"])


def test_duct_fitting_error_branches_valve_and_catalog():
    """UNKNOWN/PARAM_MISSING/PARAM_UNKNOWN/ZETA_MISSING/MEDIUM_INVALID：detail 分别给 allowed / required / 该轴允许值。"""
    with pytest.raises(DomainError) as exc:  # 目录外 id → detail.allowed 全量
        local_loss.solve("duct_fitting", fitting_id="nope", v_mps=6.0)
    assert exc.value.code == "DUCT_FITTING_UNKNOWN"
    assert "round_butterfly_damper" in exc.value.detail["allowed"]
    assert "elbow_rect_bend" in exc.value.detail["allowed"]
    assert "side_grille_supply" in exc.value.detail["allowed"]
    with pytest.raises(DomainError) as exc:  # 缺参数轴 → detail.required 列轴名与允许值
        local_loss.solve("duct_fitting", fitting_id="round_butterfly_damper", v_mps=6.0)
    assert exc.value.code == "DUCT_FITTING_PARAM_MISSING"
    assert "alpha_deg" in exc.value.detail["required"]
    assert 30 in exc.value.detail["required"]["alpha_deg"]
    with pytest.raises(DomainError) as exc:  # 轴外值 → detail 给出该轴允许值
        local_loss.solve("duct_fitting", fitting_id="round_butterfly_damper",
                         fitting_params={"alpha_deg": 25}, v_mps=6.0)
    assert exc.value.code == "DUCT_FITTING_PARAM_UNKNOWN"
    assert exc.value.detail["param"] == "alpha_deg"
    assert 30 in exc.value.detail["allowed"] and 45 in exc.value.detail["allowed"]
    with pytest.raises(DomainError) as exc:  # 曲线图条目未给 ζ → 指引改用 custom
        local_loss.solve("duct_fitting", fitting_id="elbow_round_square_curve", v_mps=6.0)
    assert exc.value.code == "DUCT_FITTING_ZETA_MISSING"
    assert "custom" in exc.value.message
    with pytest.raises(DomainError) as exc:  # medium=water 拒绝
        local_loss.solve("duct_fitting", fitting_id="side_grille_supply", medium="water", v_mps=5.0)
    assert exc.value.code == "MEDIUM_INVALID"


def test_api_local_resistance_duct_fitting_valve_ok(client):
    r = client.post("/api/v1/localresistance/solve", json={
        "fitting": "duct_fitting", "fitting_id": "round_butterfly_damper",
        "fitting_params": {"alpha_deg": 30}, "v_mps": 6.0, "rho_kgm3": 1.2,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["zeta"] == pytest.approx(3.80, rel=1e-9)
    assert body["loss_pa"] == pytest.approx(82.08, rel=1e-9)
    assert body["dynamic_pressure_pa"] == pytest.approx(21.6, rel=1e-9)
    assert body["page"] == "377"
    assert body["zeta_source"] == "《通风工程》附录5 表列值"
    assert body["source"].startswith("《通风工程》")
    assert body["versions"]["app"]


def test_api_local_resistance_duct_fitting_param_unknown_422(client):
    r = client.post("/api/v1/localresistance/solve", json={
        "fitting": "duct_fitting", "fitting_id": "round_butterfly_damper",
        "fitting_params": {"alpha_deg": 25}, "v_mps": 6.0,
    })
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "DUCT_FITTING_PARAM_UNKNOWN"
    assert body["message"]
    assert 30 in body["detail"]["allowed"]  # detail 含该轴允许值


def test_api_meta_duct_fittings_valve_bend_grille(client):
    """/meta duct_fittings 目录：参数件下发 params[].values 与 entries；无参数件直接下发 zeta。"""
    r = client.get("/api/v1/meta")
    assert r.status_code == 200
    catalog = r.json()["duct_fittings"]
    # 参数件：蝶阀（单参数轴）
    damper = next(e for e in catalog if e["fitting_id"] == "round_butterfly_damper")
    assert damper["category"] == "阀门"
    assert damper["spec"] is None
    axis = damper["params"][0]
    assert axis["name"] == "alpha_deg"
    assert 30 in axis["values"]
    hit = next(x for x in damper["entries"] if x["params"]["alpha_deg"] == 30)
    assert hit["zeta"] == pytest.approx(3.80)
    # 参数件：矩形弯管（双参数轴，轴序与 CSV 一致）
    bend = next(e for e in catalog if e["fitting_id"] == "elbow_rect_bend")
    assert [a["name"] for a in bend["params"]] == ["r_b", "a_b"]
    assert 1.0 in bend["params"][0]["values"] and 1.0 in bend["params"][1]["values"]
    hit_bend = next(x for x in bend["entries"] if x["params"]["r_b"] == 1.0 and x["params"]["a_b"] == 1.0)
    assert hit_bend["zeta"] == pytest.approx(0.21)
    # 无参数件：侧面送风口 ζ 直接下发
    grille = next(e for e in catalog if e["fitting_id"] == "side_grille_supply")
    assert grille["params"] == []
    assert grille["spec"] is None
    assert grille["zeta"] == pytest.approx(2.04)
    assert grille["page"] == "375"
