"""制冷剂内核测试：对照 ASHRAE/NIST 饱和压力与 IIR 基准。"""

import pytest

from app.core import refrigerant as ref
from app.core.errors import DomainError

# 各工质 0 ℃ 饱和压力参考值（kPa，ASHRAE Fundamentals / NIST，允许 1% 偏差）
SAT_P_0C = {
    "R22": 497.6,
    "R134a": 292.8,
    "R410A": 798.6,
    "R32": 813.1,
    "R404A": 609.5,
    "R717": 429.4,
    "R290": 474.3,
    "R744": 3484.0,
}


@pytest.mark.parametrize("fluid,p_ref", SAT_P_0C.items())
def test_saturation_pressure_at_0c(fluid, p_ref):
    sat = ref.saturation_at_temperature(fluid, 273.15)
    assert sat["p_bubble_pa"] / 1000 == pytest.approx(p_ref, rel=0.01)


def test_r134a_iir_reference():
    sat = ref.saturation_at_temperature("R134a", 273.15)
    assert sat["h_f_jkg"] == pytest.approx(200_000, rel=1e-4)
    assert sat["s_f_jkgk"] == pytest.approx(1000, rel=1e-4)
    assert sat["h_g_jkg"] == pytest.approx(398_600, rel=0.005)
    assert sat["latent_heat_jkg"] == pytest.approx(198_600, rel=0.01)


def test_reference_shift_preserves_difference():
    iir = ref.saturation_at_temperature("R134a", 273.15)
    ash = ref.saturation_at_temperature("R134a", 273.15, "ASHRAE")
    assert ash["h_g_jkg"] - ash["h_f_jkg"] == pytest.approx(iir["h_g_jkg"] - iir["h_f_jkg"], rel=1e-6)
    assert ash["h_f_jkg"] != pytest.approx(iir["h_f_jkg"], rel=1e-3)


def test_r407c_glide():
    sat = ref.saturation_at_pressure("R407C", 500_000)
    assert sat["t_bubble_k"] < sat["t_dew_k"]
    assert sat["temperature_glide_k"] == pytest.approx(6.2, abs=1.0)
    assert any("滑移" in w for w in sat["warnings"])


def test_superheated_properties():
    sp = ref.superheated("R134a", 500_000, 323.15)
    assert sp["t_sat_k"] < 323.15
    assert sp["v_m3kg"] == pytest.approx(0.0485, rel=0.02)
    assert sp["cp_jkgk"] > 600


def test_superheated_below_saturation_rejected():
    with pytest.raises(DomainError) as exc:
        ref.superheated("R134a", 500_000, 280.0)
    assert exc.value.code == "SUPERHEAT_BELOW_SAT"


def test_two_phase_quality():
    sat = ref.saturation_at_pressure("R134a", 400_000)
    two = ref.two_phase("R134a", p_pa=400_000, x=0.3)
    assert two["h_jkg"] == pytest.approx(sat["h_f_jkg"] + 0.3 * (sat["h_g_jkg"] - sat["h_f_jkg"]))
    assert two["x"] == pytest.approx(0.3)


def test_two_phase_h_outside_range():
    with pytest.raises(DomainError) as exc:
        ref.two_phase("R134a", p_pa=400_000, h_jkg=100_000)
    assert exc.value.code == "PHASE_MISMATCH"


def test_above_critical_rejected():
    with pytest.raises(DomainError) as exc:
        ref.saturation_at_temperature("R744", 310.0)
    assert exc.value.code == "T_ABOVE_CRITICAL"


def test_pt_table():
    table = ref.pt_table("R22", "temperature", 253.15, 283.15, 5.0)
    assert len(table["rows"]) == 7
    assert table["rows"][0]["p_pa"] < table["rows"][-1]["p_pa"]


def test_unknown_fluid():
    with pytest.raises(DomainError) as exc:
        ref.saturation_at_temperature("R999", 273.15)
    assert exc.value.code == "FLUID_UNKNOWN"