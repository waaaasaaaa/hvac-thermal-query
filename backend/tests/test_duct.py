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