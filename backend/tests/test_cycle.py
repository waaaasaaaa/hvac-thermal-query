"""制冷循环内核测试：热力学恒等式、物理界、口径一致性。

教材例题逐点对照需用户提供教材扫描页（同未决事项 3），先以恒等式与
独立 CoolProp 手算值验证求解器接线。
"""

import pytest

from app.core import cycle, refrigerant
from app.core.errors import DomainError

FLUID = "R134a"
TE = 278.15  # 5 ℃ 空调工况
TC = 313.15  # 40 ℃


def _sat_p(t_k, q):
    import CoolProp.CoolProp as CP
    return float(CP.PropsSI("P", "T", t_k, "Q", q, FLUID))


def _props(out, k1, v1, k2, v2):
    import CoolProp.CoolProp as CP
    return float(CP.PropsSI(out, k1, v1, k2, v2, FLUID))


def test_basic_identities():
    res = cycle.solve(FLUID, "basic", TE, TC, eta_isen=1.0)
    p1, p2, p3, p4 = res["points"]
    perf = res["performance"]
    assert p1["phase"] == "饱和汽" or p1["phase"] == "过热汽"  # 恰在饱和线上
    assert p4["h_jkg"] == pytest.approx(p3["h_jkg"], abs=1e-6)  # 等焓节流
    assert p2["s_jkgk"] == pytest.approx(p1["s_jkgk"], abs=1e-6)  # 等熵压缩（ηs=1）
    assert perf["qk_jkg"] == pytest.approx(perf["q0_evap_jkg"] + perf["w_jkg"], rel=1e-9)  # 能量平衡
    assert 0.0 < p4["x"] < 1.0
    carnot = TE / (TC - TE)
    assert perf["cop_theoretical"] < carnot
    assert perf["cop_theoretical"] == pytest.approx(
        perf["q0_evap_jkg"] / perf["w_isentropic_jkg"], rel=1e-9)


def test_basic_matches_manual_coolprop_wiring():
    """与逐点 CoolProp 手算对照，验证求解器接线（焓差口径，与基准无关）。"""
    res = cycle.solve(FLUID, "basic", TE, TC, eta_isen=1.0)
    pe = _sat_p(TE, 1)
    pc = _sat_p(TC, 0)
    h1 = _props("H", "T", TE, "Q", 1)
    s1 = _props("S", "T", TE, "Q", 1)
    h2s = _props("H", "P", pc, "S", s1)
    h3 = _props("H", "T", TC, "Q", 0)
    perf = res["performance"]
    assert perf["p_evap_pa"] == pytest.approx(pe, rel=1e-9)
    assert perf["p_cond_pa"] == pytest.approx(pc, rel=1e-9)
    assert perf["q0_evap_jkg"] == pytest.approx(h1 - h3, rel=1e-9)
    assert perf["w_isentropic_jkg"] == pytest.approx(h2s - h1, rel=1e-9)
    assert perf["cop_theoretical"] == pytest.approx((h1 - h3) / (h2s - h1), rel=1e-9)


def test_actual_cop_below_theoretical_and_discharge_hotter():
    res_th = cycle.solve(FLUID, "basic", TE, TC, eta_isen=1.0)
    res_ac = cycle.solve(FLUID, "basic", TE, TC, eta_isen=0.80)
    assert res_ac["performance"]["cop_actual"] < res_th["performance"]["cop_theoretical"]
    assert res_ac["performance"]["t_discharge_k"] > res_th["performance"]["t_discharge_k"]
    assert res_ac["performance"]["eta_isen_actual"] == pytest.approx(0.80)


def test_subcool_increases_q0():
    basic = cycle.solve(FLUID, "superheat_subcool", TE, TC, superheat_k=0, subcool_k=0)
    sub = cycle.solve(FLUID, "superheat_subcool", TE, TC, superheat_k=0, subcool_k=5.0)
    assert sub["performance"]["q0_evap_jkg"] > basic["performance"]["q0_evap_jkg"]
    assert sub["performance"]["subcool_liquid_k"] == pytest.approx(5.0, abs=0.01)
    assert sub["performance"]["cop_actual"] > basic["performance"]["cop_actual"]


def test_superheat_segmented_accounting():
    """分段口径：蒸发段 q0 不因蒸发器外过热变化，q0_total = q0 + q_sh。"""
    sh = cycle.solve(FLUID, "superheat_subcool", TE, TC, superheat_k=10.0, subcool_k=0)
    base = cycle.solve(FLUID, "superheat_subcool", TE, TC, superheat_k=0, subcool_k=0)
    perf, base_perf = sh["performance"], base["performance"]
    assert perf["q0_evap_jkg"] == pytest.approx(base_perf["q0_evap_jkg"], rel=1e-9)
    assert perf["q_superheat_jkg"] > 0
    assert perf["q0_total_jkg"] == pytest.approx(
        perf["q0_evap_jkg"] + perf["q_superheat_jkg"], rel=1e-9)
    # 吸气过热使压缩功增大 → 实际 COP 低于基本循环（同 ηs）
    assert perf["cop_actual"] < base_perf["cop_actual"]


def test_regen_energy_balance():
    dt_sh = 5.0
    res = cycle.solve(FLUID, "regenerator", TE, TC, superheat_k=dt_sh, subcool_k=0)
    pts = {p["label"]: p for p in res["points"]}
    perf = res["performance"]
    # 回热器能量平衡：气侧吸热 = 液侧放热
    assert pts["1'"]["h_jkg"] - pts["1"]["h_jkg"] == pytest.approx(
        pts["3"]["h_jkg"] - pts["3'"]["h_jkg"], rel=1e-9)
    assert pts["3'"]["t_k"] < TC  # 液侧确有过冷
    assert perf["subcool_liquid_k"] > 0
    # 回热过冷使 q0 增大
    basic = cycle.solve(FLUID, "basic", TE, TC)
    assert perf["q0_evap_jkg"] > basic["performance"]["q0_evap_jkg"]


def test_mass_flow_consistency():
    q_kw = 100.0
    res = cycle.solve(FLUID, "basic", TE, TC, q_evap_kw=q_kw)
    perf = res["performance"]
    assert perf["mass_flow_kgs"] * perf["q0_evap_jkg"] == pytest.approx(q_kw * 1000.0, rel=1e-9)
    assert perf["power_compressor_kw"] == pytest.approx(
        perf["mass_flow_kgs"] * perf["w_jkg"] / 1000.0, rel=1e-9)
    assert perf["q_condenser_kw"] == pytest.approx(
        perf["mass_flow_kgs"] * perf["qk_jkg"] / 1000.0, rel=1e-9)


def test_overrides_specify_points():
    res = cycle.solve(FLUID, "superheat_subcool", TE, TC,
                      overrides={"t_suction_k": TE + 15.0, "t_liquid_k": TC - 8.0})
    perf = res["performance"]
    assert perf["superheat_suction_k"] == pytest.approx(15.0, abs=0.01)
    assert perf["subcool_liquid_k"] == pytest.approx(8.0, abs=0.01)
    assert perf["t_liquid_before_valve_k"] == pytest.approx(TC - 8.0, abs=0.01)

    # 指定排气温度 → 反算实际等熵效率 < 1
    res2 = cycle.solve(FLUID, "basic", TE, TC, eta_isen=1.0)
    t2_isen = res2["performance"]["t_discharge_k"]
    res3 = cycle.solve(FLUID, "basic", TE, TC,
                       overrides={"t_discharge_k": t2_isen + 10.0})
    assert 0 < res3["performance"]["eta_isen_actual"] < 1.0


def test_override_unphysical_discharge_rejected():
    res_th = cycle.solve(FLUID, "basic", TE, TC, eta_isen=1.0)
    t2_isen = res_th["performance"]["t_discharge_k"]
    t_bad = TC + max(0.5, (t2_isen - TC) / 2.0)  # 高于 tc、低于等熵排气温度
    with pytest.raises(DomainError) as exc:
        cycle.solve(FLUID, "basic", TE, TC, overrides={"t_discharge_k": t_bad})
    assert exc.value.code == "CYCLE_OVERRIDE_DISCHARGE_UNPHYSICAL"


def test_validation_errors():
    with pytest.raises(DomainError) as exc:
        cycle.solve(FLUID, "no_such_cycle", TE, TC)
    assert exc.value.code == "CYCLE_UNKNOWN"
    with pytest.raises(DomainError) as exc:
        cycle.solve(FLUID, "basic", TC, TE)
    assert exc.value.code == "CYCLE_TEMP_ORDER"
    with pytest.raises(DomainError) as exc:
        cycle.solve(FLUID, "basic", TE, TC, eta_isen=0.0)
    assert exc.value.code == "CYCLE_ETA_RANGE"
    with pytest.raises(DomainError) as exc:
        cycle.solve(FLUID, "basic", TE, TC, overrides={"t_suction_k": TE - 1.0})
    assert exc.value.code == "CYCLE_OVERRIDE_SUCTION"
    with pytest.raises(DomainError) as exc:
        cycle.solve(FLUID, "basic", TE, TC, overrides={"t_liquid_k": TC + 1.0})
    assert exc.value.code == "CYCLE_OVERRIDE_LIQUID"
    with pytest.raises(DomainError) as exc:
        cycle.solve(FLUID, "basic", TE, TC, overrides={"h1_jkg": 400000.0})
    assert exc.value.code == "CYCLE_OVERRIDE_UNKNOWN"
    with pytest.raises(DomainError) as exc:
        cycle.solve(FLUID, "regenerator", TE, TC, superheat_k=500.0)
    assert exc.value.code == "CYCLE_SUPERHEAT_RANGE"


def test_reference_shift_only_translates():
    """切换焓基准：各点 h/s 平移，性能指标（焓差）不变。"""
    iir = cycle.solve(FLUID, "basic", TE, TC, eta_isen=0.8, reference="IIR")
    ash = cycle.solve(FLUID, "basic", TE, TC, eta_isen=0.8, reference="ASHRAE")
    dh, _ = refrigerant._shift(FLUID, "ASHRAE")
    assert dh != 0.0
    for a, b in zip(iir["points"], ash["points"]):
        assert b["h_jkg"] == pytest.approx(a["h_jkg"] + dh, rel=1e-9)
    assert ash["performance"]["cop_actual"] == pytest.approx(iir["performance"]["cop_actual"], rel=1e-9)
    assert ash["performance"]["q0_evap_jkg"] == pytest.approx(iir["performance"]["q0_evap_jkg"], rel=1e-9)


def test_ashrae_table_anchors():
    """对照 ASHRAE 基准公开饱和表（NIST WebBook 数据，-40 ℃ 饱和液 h=0、s=0）。

    锚点来源：Çengel《Thermodynamics》Table A-11 同源表
    （people.ohio.edu/urieli R134a 温度表，数据源 NIST Chemistry WebBook）：
    0 ℃: P=292.8 kPa, hf=51.86, hg=250.46, sf=0.2044, sg=0.9315
    40 ℃: P=1016.6 kPa, hf=108.27, hg=271.28, sf=0.3949, sg=0.9155
    表值保留 2 位小数，容差按舍入位取。
    """
    res = cycle.solve(FLUID, "basic", 273.15, 313.15, eta_isen=1.0, reference="ASHRAE")
    pts = {p["label"]: p for p in res["points"]}
    perf = res["performance"]
    assert perf["p_evap_pa"] == pytest.approx(292_800, abs=400)
    assert perf["p_cond_pa"] == pytest.approx(1_016_600, abs=600)
    assert pts["1"]["h_jkg"] == pytest.approx(250.46e3, abs=60)
    assert pts["1"]["s_jkgk"] == pytest.approx(0.9315e3, abs=3)
    assert pts["3"]["h_jkg"] == pytest.approx(108.27e3, abs=60)
    # q0 与 x4 为表值直接推算，不受舍入放大
    assert perf["q0_evap_jkg"] == pytest.approx((250.46 - 108.27) * 1000, abs=120)
    assert pts["4"]["x"] == pytest.approx((108.27 - 51.86) / 198.60, abs=6e-4)
    # 40 ℃ 饱和汽/液熵锚点（经制冷剂饱和表）
    sat = refrigerant.saturation_at_temperature(FLUID, 313.15, "ASHRAE")
    assert sat["h_f_jkg"] == pytest.approx(108.27e3, abs=60)
    assert sat["s_g_jkgk"] == pytest.approx(0.9155e3, abs=3)


def test_lgph_envelope_present():
    res = cycle.solve(FLUID, "basic", TE, TC)
    sat = res["lgph"]["saturation"]
    assert len(sat) > 40
    for row in sat:
        assert row["h_f_jkg"] < row["h_g_jkg"]
        assert row["p_pa"] < res["performance"]["p_cond_pa"] * 1e3
    # 包络随温度单调上升（压力）
    ps = [row["p_pa"] for row in sat]
    assert all(b > a for a, b in zip(ps, ps[1:]))


# ---- API 层 ----

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_api_cycle_solve(client):
    r = client.post("/api/v1/cycle/solve", json={
        "fluid": FLUID, "cycle": "basic", "t_evap_k": TE, "t_cond_k": TC,
        "eta_isen": 0.8, "q_evap_kw": 100.0,
    })
    assert r.status_code == 200
    body = r.json()
    assert len(body["points"]) == 4
    assert body["performance"]["cop_actual"] > 0
    assert body["performance"]["mass_flow_kgs"] > 0
    assert body["source"]
    assert body["versions"]["coolprop"]


def test_api_cycle_domain_error(client):
    r = client.post("/api/v1/cycle/solve", json={
        "fluid": FLUID, "cycle": "basic", "t_evap_k": TC, "t_cond_k": TE,
    })
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "CYCLE_TEMP_ORDER"


def test_api_cycle_validation_error(client):
    r = client.post("/api/v1/cycle/solve", json={
        "fluid": FLUID, "cycle": "basic", "t_evap_k": TE, "t_cond_k": TC,
        "eta_isen": 1.5,
    })
    assert r.status_code == 422
    assert r.json()["code"] == "VALIDATION_ERROR"
