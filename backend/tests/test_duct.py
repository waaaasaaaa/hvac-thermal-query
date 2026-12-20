"""风管内核测试：Darcy-Weisbach / Colebrook-White、规格吸附、反查。"""

import math

import pytest

from app.core import duct
from app.core.errors import DomainError
from app.core.fluid import darcy_weisbach, friction_factor, solve_diameter_for_rm


def test_friction_factor_matches_blasius_region():
    # Re=1e4, 光滑管 Colebrook 解约 0.0309
    lam = friction_factor(1e4, 0.0)
    assert 0.029 < lam < 0.032


def test_laminar_friction():
    assert friction_factor(1000, 0.001) == pytest.approx(0.064)


def test_darcy_weisbach_hand_calc():
    q, d = 2.7777778, 0.63  # 10000 m3/h, Φ630
    rho, nu, rough = 1.2, 15.06e-6, 0.15e-3
    res = darcy_weisbach(q, d, rho, nu, rough)
    v = q / (math.pi * d * d / 4)
    assert res["v_mps"] == pytest.approx(v, rel=1e-9)
    assert res["re"] == pytest.approx(v * d / nu, rel=1e-9)
    assert res["rm_pam"] == pytest.approx(res["lambda"] / d * rho * v * v / 2, rel=1e-9)
    assert res["rm_pam"] == pytest.approx(1.2278, abs=0.01)


def test_size_round_up_snaps_to_series():
    res = duct.size_duct(10000 / 3600, "round", v_mps=8.0, snap="up")
    assert res["selected"]["label"] == "Φ710"
    assert res["selected"]["v_mps"] == pytest.approx(7.016, abs=0.01)
    assert len(res["candidates"]) == 3


def test_size_nearest_and_down():
    up = duct.size_duct(10000 / 3600, "round", v_mps=8.0, snap="up")["selected"]["d_m"]
    down = duct.size_duct(10000 / 3600, "round", v_mps=8.0, snap="down")["selected"]["d_m"]
    nearest = duct.size_duct(10000 / 3600, "round", v_mps=8.0, snap="nearest")["selected"]["d_m"]
    assert up >= down
    assert min(abs(up - nearest), abs(down - nearest)) < 1e-9


def test_size_by_rm_target():
    res = duct.size_duct(10000 / 3600, "round", rm_pam=1.0, snap="up")
    assert 0.6 < res["selected"]["rm_pam"] < 1.3


def test_rect_equivalent_diameters():
    res = duct.duct_friction(q_m3s=2.7777778, shape="rect", a_m=1.0, b_m=0.5)
    dv = 2 * 1.0 * 0.5 / (1.0 + 0.5)
    dl = 1.3 * (0.5) ** 0.625 / (1.5) ** 0.25
    assert res["dv_m"] == pytest.approx(dv)
    assert res["dl_m"] == pytest.approx(dl)
    assert res["v_mps"] == pytest.approx(2.7777778 / 0.5)


def test_reverse_q_rm_gives_same_rm():
    from app.core.fluid import air_properties

    q = 10000 / 3600
    air = air_properties(20.0, 101325.0)
    d = solve_diameter_for_rm(q, 1.0, air["rho_kgm3"], air["nu_m2s"], 0.15e-3)
    res = duct.duct_friction(q_m3s=q, d_m=d)
    assert res["rm_pam"] == pytest.approx(1.0, rel=1e-6)


def test_three_quantity_consistency():
    q, v = 2.0, 6.0
    r1 = duct.duct_friction(q_m3s=q, v_mps=v)
    r2 = duct.duct_friction(q_m3s=q, d_m=r1["d_m"])
    assert r2["v_mps"] == pytest.approx(v, rel=1e-9)
    assert r2["rm_pam"] == pytest.approx(r1["rm_pam"], rel=1e-9)


def test_air_condition_correction():
    cold = duct.size_duct(2.7777778, "round", v_mps=6.0, t_c=20.0)
    hot = duct.size_duct(2.7777778, "round", v_mps=6.0, t_c=40.0)
    assert cold["selected"]["rm_pam"] != pytest.approx(hot["selected"]["rm_pam"], rel=0.01)
    assert hot["settings"]["t_k"] == pytest.approx(313.15)
    low_p = duct.size_duct(2.7777778, "round", v_mps=6.0, p_pa=80000.0)
    assert low_p["selected"]["rm_pam"] < cold["selected"]["rm_pam"]


def test_invalid_flow_raises_domain_error():
    with pytest.raises(DomainError) as exc:
        duct.size_duct(-1.0, "round", v_mps=5)
    assert exc.value.code == "FLOW_NONPOSITIVE"


def test_missing_pair_raises():
    with pytest.raises(DomainError) as exc:
        duct.size_duct(1.0, "round")
    assert exc.value.code == "INPUT_PAIR_REQUIRED"


def test_unknown_material_raises():
    with pytest.raises(DomainError) as exc:
        duct.size_duct(1.0, "round", v_mps=5, material="不存在")
    assert exc.value.code == "DUCT_MATERIAL_UNKNOWN"


# ---------------- 沿程阻力（FR-406） ----------------


def test_duct_segment_round_hand_calc():
    q = 10000 / 3600
    res = duct.duct_segment(q_m3s=q, d_m=0.63, length_m=30.0)
    assert res["shape"] == "round"
    assert res["q_m3s"] == pytest.approx(q, rel=1e-12)
    assert res["d_m"] == pytest.approx(0.63)
    assert res["dv_m"] == pytest.approx(0.63)
    # 与 test_darcy_weisbach_hand_calc 同锚点：Q=10000 m3/h、Φ630、镀锌钢板 0.15 mm
    assert res["rm_pam"] == pytest.approx(1.2278, abs=0.01)
    assert res["friction_pa"] == pytest.approx(res["rm_pam"] * 30.0, rel=1e-12)
    assert res["friction_pa"] == pytest.approx(1.2278 * 30.0, abs=0.3)
    for key in ("v_mps", "area_m2", "re", "lambda", "air", "settings", "warnings", "source"):
        assert key in res
    for key in ("a_m", "b_m", "dl_m"):
        assert key not in res
    assert isinstance(res["warnings"], list)
    assert res["settings"]["material"] == "镀锌钢板"
    assert res["settings"]["roughness_mm"] == pytest.approx(0.15)
    assert res["settings"]["t_k"] == pytest.approx(293.15)
    assert res["settings"]["p_pa"] == pytest.approx(101325.0)
    assert res["air"]["rho_source"] == "core.fluid.air_properties（理想气体）"


def test_duct_segment_friction_identity():
    res = duct.duct_segment(q_m3s=2.7777778, d_m=0.63, length_m=27.5)
    assert res["friction_pa"] == pytest.approx(res["rm_pam"] * res["length_m"], rel=1e-12)
    rect = duct.duct_segment(q_m3s=2.7777778, shape="rect", a_m=1.0, b_m=0.5, length_m=13.0)
    assert rect["friction_pa"] == pytest.approx(rect["rm_pam"] * rect["length_m"], rel=1e-12)


def test_duct_segment_matches_duct_friction():
    q = 2.7777778
    seg = duct.duct_segment(q_m3s=q, d_m=0.63, length_m=30.0)
    ref = duct.duct_friction(q_m3s=q, d_m=0.63)
    for key in ("rm_pam", "v_mps", "re", "lambda"):
        assert seg[key] == pytest.approx(ref[key], rel=1e-12)

    seg_rect = duct.duct_segment(q_m3s=q, shape="rect", a_m=1.0, b_m=0.5, length_m=10.0)
    ref_rect = duct.duct_friction(q_m3s=q, shape="rect", a_m=1.0, b_m=0.5)
    for key in ("rm_pam", "v_mps", "re", "lambda"):
        assert seg_rect[key] == pytest.approx(ref_rect[key], rel=1e-12)


def test_duct_segment_v_input_equals_q_input():
    v, d, length = 6.0, 0.4, 25.0
    q = v * math.pi * d * d / 4.0
    by_q = duct.duct_segment(q_m3s=q, d_m=d, length_m=length)
    by_v = duct.duct_segment(v_mps=v, d_m=d, length_m=length)
    assert by_v["v_mps"] == pytest.approx(by_q["v_mps"], rel=1e-12)
    assert by_v["q_m3s"] == pytest.approx(q, rel=1e-12)
    assert by_v["rm_pam"] == pytest.approx(by_q["rm_pam"], rel=1e-12)
    assert by_v["friction_pa"] == pytest.approx(by_q["friction_pa"], rel=1e-12)

    a, b = 1.0, 0.5
    rect_q = duct.duct_segment(q_m3s=v * a * b, shape="rect", a_m=a, b_m=b, length_m=length)
    rect_v = duct.duct_segment(v_mps=v, shape="rect", a_m=a, b_m=b, length_m=length)
    assert rect_v["v_mps"] == pytest.approx(rect_q["v_mps"], rel=1e-12)
    assert rect_v["rm_pam"] == pytest.approx(rect_q["rm_pam"], rel=1e-12)
    assert rect_v["friction_pa"] == pytest.approx(rect_q["friction_pa"], rel=1e-12)


def test_duct_segment_rect_uses_velocity_equivalent_diameter():
    a, b, length = 1.0, 0.5, 20.0
    q = 2.0
    dv = 2.0 * a * b / (a + b)
    v = q / (a * b)
    rect = duct.duct_segment(q_m3s=q, shape="rect", a_m=a, b_m=b, length_m=length)
    rnd = duct.duct_segment(v_mps=v, d_m=dv, length_m=length)
    # 流速按真实截面，阻力按流速当量直径 Dv = 2ab/(a+b)
    assert rect["d_m"] == pytest.approx(dv)
    assert rect["dv_m"] == pytest.approx(dv)
    assert rect["v_mps"] == pytest.approx(v, rel=1e-12)
    assert rect["area_m2"] == pytest.approx(a * b)
    for key in ("re", "lambda", "rm_pam", "friction_pa"):
        assert rect[key] == pytest.approx(rnd[key], rel=1e-9)
    # 矩形额外键：长边/短边/流量当量直径（仅回显，不参与阻力）
    assert rect["a_m"] == pytest.approx(a)
    assert rect["b_m"] == pytest.approx(b)
    assert rect["dl_m"] == pytest.approx(1.3 * (a * b) ** 0.625 / (a + b) ** 0.25)

    swapped = duct.duct_segment(q_m3s=q, shape="rect", a_m=b, b_m=a, length_m=length)
    for key in ("a_m", "b_m", "dv_m", "dl_m", "area_m2", "re", "lambda", "rm_pam", "friction_pa"):
        assert swapped[key] == pytest.approx(rect[key], rel=1e-12)
    assert swapped["a_m"] == pytest.approx(max(a, b))  # 长边
    assert swapped["b_m"] == pytest.approx(min(a, b))  # 短边


def test_duct_segment_rho_override():
    q = 2.7777778
    base = duct.duct_segment(q_m3s=q, d_m=0.63, length_m=30.0)
    assert base["air"]["rho_source"] == "core.fluid.air_properties（理想气体）"
    rho_def = base["air"]["rho_kgm3"]
    rho_user = 1.0
    custom = duct.duct_segment(q_m3s=q, d_m=0.63, length_m=30.0, rho_kgm3=rho_user)
    assert custom["warnings"]
    assert any("密度为用户指定值" in w for w in custom["warnings"])
    assert custom["air"]["rho_source"] == "用户指定"
    assert custom["air"]["rho_kgm3"] == pytest.approx(rho_user, rel=1e-12)
    # 契约口径：ν = air["mu_pas"] / ρ_user，故 Re 与 λ 随用户密度按同一物性路径重算
    assert custom["air"]["nu_m2s"] == pytest.approx(custom["air"]["mu_pas"] / rho_user, rel=1e-12)
    assert custom["v_mps"] == pytest.approx(base["v_mps"], rel=1e-12)
    assert custom["re"] / base["re"] == pytest.approx(rho_user / rho_def, rel=1e-12)
    assert custom["rm_pam"] == pytest.approx(
        custom["lambda"] / custom["d_m"] * rho_user * custom["v_mps"] ** 2 / 2.0, rel=1e-12)


def test_duct_segment_roughness_override():
    base = duct.duct_segment(q_m3s=2.7777778, d_m=0.63, length_m=30.0)
    rough = duct.duct_segment(q_m3s=2.7777778, d_m=0.63, length_m=30.0, roughness_mm=1.0)
    assert base["settings"]["roughness_mm"] == pytest.approx(0.15)
    assert rough["settings"]["roughness_mm"] == pytest.approx(1.0)
    assert rough["re"] == pytest.approx(base["re"], rel=1e-12)
    assert rough["lambda"] > base["lambda"] * 1.001


def test_duct_segment_shape_error():
    with pytest.raises(DomainError) as exc:
        duct.duct_segment(q_m3s=1.0, d_m=0.63, length_m=10.0, shape="oval")
    assert exc.value.code == "DUCT_SHAPE_INVALID"


def test_duct_segment_length_errors():
    with pytest.raises(DomainError) as exc:
        duct.duct_segment(q_m3s=1.0, d_m=0.63)
    assert exc.value.code == "LENGTH_REQUIRED"
    for bad in (0.0, -5.0):
        with pytest.raises(DomainError) as exc:
            duct.duct_segment(q_m3s=1.0, d_m=0.63, length_m=bad)
        assert exc.value.code == "LENGTH_NONPOSITIVE"


def test_duct_segment_input_pair_errors():
    with pytest.raises(DomainError) as exc:
        duct.duct_segment(d_m=0.63, length_m=10.0)
    assert exc.value.code == "INPUT_PAIR_REQUIRED"
    with pytest.raises(DomainError) as exc:
        duct.duct_segment(q_m3s=1.0, v_mps=5.0, d_m=0.63, length_m=10.0)
    assert exc.value.code == "INPUT_PAIR_REQUIRED"


def test_duct_segment_flow_velocity_errors():
    with pytest.raises(DomainError) as exc:
        duct.duct_segment(q_m3s=0.0, d_m=0.63, length_m=10.0)
    assert exc.value.code == "FLOW_NONPOSITIVE"
    with pytest.raises(DomainError) as exc:
        duct.duct_segment(v_mps=-1.0, d_m=0.63, length_m=10.0)
    assert exc.value.code == "VELOCITY_NONPOSITIVE"


def test_duct_segment_dimension_errors():
    with pytest.raises(DomainError) as exc:
        duct.duct_segment(q_m3s=1.0, length_m=10.0)
    assert exc.value.code == "DIAMETER_REQUIRED"
    with pytest.raises(DomainError) as exc:
        duct.duct_segment(q_m3s=1.0, d_m=0.0, length_m=10.0)
    assert exc.value.code == "DIAMETER_NONPOSITIVE"
    for kwargs in ({"a_m": 1.0}, {"b_m": 0.5}, {"a_m": 0.0, "b_m": 0.5}, {"a_m": 1.0, "b_m": -0.5}):
        with pytest.raises(DomainError) as exc:
            duct.duct_segment(q_m3s=1.0, shape="rect", length_m=10.0, **kwargs)
        assert exc.value.code == "RECT_DIMENSIONS_REQUIRED"


def test_duct_segment_rho_and_material_errors():
    for bad in (0.0, -1.2):
        with pytest.raises(DomainError) as exc:
            duct.duct_segment(q_m3s=1.0, d_m=0.63, length_m=10.0, rho_kgm3=bad)
        assert exc.value.code == "RHO_NONPOSITIVE"
    with pytest.raises(DomainError) as exc:
        duct.duct_segment(q_m3s=1.0, d_m=0.63, length_m=10.0, material="不存在")
    assert exc.value.code == "DUCT_MATERIAL_UNKNOWN"