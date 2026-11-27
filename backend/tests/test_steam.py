"""水蒸气内核测试：IAPWS-IF97 官方校验值。"""

import pytest

from app.core import steam
from app.core.errors import DomainError


def test_if97_region1_verification():
    # IAPWS-IF97 官方校验值：T=300 K, P=3 MPa
    s = steam.state_pt(3.0e6, 300.0)
    assert s["v_m3kg"] == pytest.approx(0.100215168e-2, rel=1e-6)
    assert s["h_jkg"] * 1e-3 == pytest.approx(0.115331273e3, rel=1e-6)
    assert s["s_jkgk"] * 1e-3 == pytest.approx(0.392294792, rel=1e-6)


def test_if97_region2_verification():
    # IAPWS-IF97 官方校验值：T=300 K, P=0.0035 MPa
    s = steam.state_pt(0.0035e6, 300.0)
    assert s["v_m3kg"] == pytest.approx(0.394913866e2, rel=1e-6)
    assert s["h_jkg"] * 1e-3 == pytest.approx(0.254991145e4, rel=1e-6)
    assert s["s_jkgk"] * 1e-3 == pytest.approx(0.852238967e1, rel=1e-6)


def test_if97_saturation_verification():
    # IAPWS-IF97 官方校验值：Psat(300 K)、Tsat(0.1 MPa)
    assert steam.psat(300.0) * 1e-6 == pytest.approx(0.353658941e-2, rel=1e-6)
    assert steam.tsat(0.1e6) == pytest.approx(0.372755919e3, rel=1e-6)


def test_saturation_at_1mpa():
    sat = steam.saturation_at_pressure(1.0e6)
    assert sat["t_sat_k"] == pytest.approx(453.04, abs=0.05)
    assert sat["h_f_jkg"] * 1e-3 == pytest.approx(762.68, abs=0.5)
    assert sat["h_g_jkg"] * 1e-3 == pytest.approx(2777.1, abs=1.0)
    assert sat["r_jkg"] * 1e-3 == pytest.approx(2014.4, abs=1.0)


def test_state_ph_two_phase():
    sat = steam.saturation_at_pressure(1.0e6)
    h = sat["h_f_jkg"] + 0.5 * (sat["h_g_jkg"] - sat["h_f_jkg"])
    s = steam.state_ph(1.0e6, h)
    assert s["x"] == pytest.approx(0.5, abs=1e-4)
    assert s["t_k"] == pytest.approx(sat["t_sat_k"], abs=0.01)
    assert s["phase"] == "两相"


def test_state_tx():
    s = steam.state_tx(373.15, 0.2)
    assert s["p_pa"] == pytest.approx(101_325, rel=1e-3)
    assert s["h_jkg"] * 1e-3 == pytest.approx(419.1 + 0.2 * 2257.0, rel=0.01)


def test_out_of_range():
    with pytest.raises(DomainError) as exc:
        steam.state_pt(1e6, 1200.0)
    assert exc.value.code == "STEAM_T_OUT_OF_RANGE"
    with pytest.raises(DomainError) as exc:
        steam.saturation_at_temperature(700.0)
    assert exc.value.code == "STEAM_ABOVE_CRITICAL"


def test_saturation_table_by_pressure():
    table = steam.saturation_table("pressure", 0.1e6, 1.6e6, 0.1e6)
    assert len(table["rows"]) == 16
    assert table["rows"][0]["t_sat_k"] == pytest.approx(372.76, abs=0.05)
    assert table["rows"][-1]["t_sat_k"] == pytest.approx(201.37 + 273.15, abs=0.1)
    for row in table["rows"]:
        assert row["r_jkg"] == pytest.approx(row["h_g_jkg"] - row["h_f_jkg"], rel=1e-9)


def test_saturation_table_by_temperature():
    table = steam.saturation_table("temperature", 273.16, 373.16, 10.0)
    assert len(table["rows"]) == 11
    assert table["rows"][-1]["p_sat_pa"] == pytest.approx(101_800, abs=600)


def test_saturation_table_validation():
    with pytest.raises(DomainError) as exc:
        steam.saturation_table("pressure", 1e6, 2e6, 0.0)
    assert exc.value.code == "STEP_NONPOSITIVE"
    with pytest.raises(DomainError) as exc:
        steam.saturation_table("pressure", 1e6, 1e6, 0.1e6)
    assert exc.value.code == "RANGE_INVALID"
    with pytest.raises(DomainError) as exc:
        steam.saturation_table("pressure", 0.1e6, 30e6, 0.001e6)
    assert exc.value.code == "TABLE_TOO_LARGE"
    with pytest.raises(DomainError) as exc:
        steam.saturation_table("pressure", 0.1e6, 30e6, 0.1e6)
    assert exc.value.code == "STEAM_ABOVE_CRITICAL"