"""二批循环模板测试：双级压缩两式与复叠式。口径：吴业正《制冷原理及设备》双级/复叠章节。"""

import pytest
from fastapi.testclient import TestClient

from app.core import cycle, refrigerant
from app.core.errors import DomainError
from app.main import app

TE = 238.15  # -35 ℃
TC = 313.15  # 40 ℃
T_MID = 263.15  # -10 ℃


def test_two_stage_complete_identities():
    res = cycle.solve("R717", "two_stage_complete", TE, TC, t_middle_k=T_MID, eta_isen=1.0)
    pts = {p["label"]: p for p in res["points"]}
    perf = res["performance"]
    assert len(res["points"]) == 8
    assert len(res["lgph"]["saturation"]) > 40  # p-h 图饱和包络
    # 完全冷却：点 2 为 pm 饱和汽；点 4 为 pm 饱和液
    assert pts["2"]["phase"] == "饱和汽"
    assert pts["4"]["phase"] == "饱和液"
    # 高压级与低压级节流均等焓
    assert pts["3'"]["h_jkg"] == pytest.approx(pts["3"]["h_jkg"], abs=1e-6)
    assert pts["5"]["h_jkg"] == pytest.approx(pts["4"]["h_jkg"], abs=1e-6)
    # 等熵压缩（ηs=1）
    assert pts["1'"]["s_jkgk"] == pytest.approx(pts["1"]["s_jkgk"], abs=1e-6)
    assert pts["2'"]["s_jkgk"] == pytest.approx(pts["2"]["s_jkgk"], abs=1e-6)
    # 中间冷却器质量平衡：y·(h1'−h4) = h2−h3'
    y = perf["mass_ratio"]
    assert 0.0 < y < 1.0
    assert y * (pts["1'"]["h_jkg"] - pts["4"]["h_jkg"]) == pytest.approx(
        pts["2"]["h_jkg"] - pts["3'"]["h_jkg"], rel=1e-9)
    # 能量平衡与 COP 口径
    assert perf["qk_jkg"] == pytest.approx(perf["q0_evap_jkg"] + perf["w_jkg"], rel=1e-9)
    assert perf["cop_actual"] == pytest.approx(perf["q0_evap_jkg"] / perf["w_jkg"], rel=1e-9)
    carnot = TE / (T_MID - TE)
    carnot_hp = T_MID / (TC - T_MID)
    assert perf["cop_theoretical"] < carnot * carnot_hp


def test_two_stage_complete_auto_middle_pressure():
    res = cycle.solve("R134a", "two_stage_complete", TE, TC)
    perf = res["performance"]
    assert perf["middle_pressure_auto"] is True
    assert perf["p_middle_pa"] == pytest.approx(
        (perf["p_evap_pa"] * perf["p_cond_pa"]) ** 0.5, rel=1e-9)
    # 指定中间温度覆盖经验式
    res2 = cycle.solve("R134a", "two_stage_complete", TE, TC, t_middle_k=T_MID)
    assert res2["performance"]["middle_pressure_auto"] is False
    assert res2["performance"]["t_middle_k"] == pytest.approx(T_MID)


def test_two_stage_incomplete_identities():
    res = cycle.solve("R134a", "two_stage_incomplete", TE, TC, t_middle_k=T_MID,
                      subcool_coil_k=5.0, eta_isen=1.0)
    pts = {p["label"]: p for p in res["points"]}
    perf = res["performance"]
    z = perf["mass_ratio"]
    assert 0.0 < z < 5.0
    # 盘管能量平衡：z = (h3−h3')/(hg_m−h3) → z·(hg_m−h3) = h3−h3'
    assert z * (pts["5"]["h_jkg"] - pts["3"]["h_jkg"]) == pytest.approx(
        pts["3"]["h_jkg"] - pts["3'"]["h_jkg"], rel=1e-9)
    # 混合点：(1+z)·h2 = h1' + z·hg_m
    assert (1 + z) * pts["2"]["h_jkg"] == pytest.approx(
        pts["1'"]["h_jkg"] + z * pts["5"]["h_jkg"], rel=1e-9)
    # 不完全冷却特征：混合点仍过热（h2 > hg_m）
    hg_m = refrigerant._call("R134a", "H", "T", T_MID, "Q", 1)
    assert pts["2"]["h_jkg"] > hg_m + refrigerant._shift("R134a", "IIR")[0]
    # 主节流等焓
    assert pts["4"]["h_jkg"] == pytest.approx(pts["3'"]["h_jkg"], abs=1e-6)
    assert perf["qk_jkg"] == pytest.approx(perf["q0_evap_jkg"] + perf["w_jkg"], rel=1e-9)


def test_cascade_identities():
    res = cycle.solve("R404A", "cascade", 228.15, 313.15, fluid_ht="R134a", eta_isen=1.0)
    pts = {p["label"]: p for p in res["points"]}
    perf = res["performance"]
    assert len(res["points"]) == 8
    stages = {p["stage"] for p in res["points"]}
    assert stages == {"低温级", "高温级"}
    # 各级等熵与等焓
    assert pts["1'"]["s_jkgk"] == pytest.approx(pts["1"]["s_jkgk"], abs=1e-6)
    assert pts["4'"]["s_jkgk"] == pytest.approx(pts["4"]["s_jkgk"], abs=1e-6)
    assert pts["3"]["h_jkg"] == pytest.approx(pts["2"]["h_jkg"], abs=1e-6)
    assert pts["6"]["h_jkg"] == pytest.approx(pts["5"]["h_jkg"], abs=1e-6)
    # 冷凝蒸发器耦合：r = qk_lt / q0_ht
    r = perf["mass_ratio"]
    assert r > 0
    qk_lt = pts["1'"]["h_jkg"] - pts["2"]["h_jkg"]
    q0_ht = pts["4"]["h_jkg"] - pts["6"]["h_jkg"]
    assert r == pytest.approx(qk_lt / q0_ht, rel=1e-9)
    # 总 COP 与分级 COP 一致
    assert perf["cop_actual"] == pytest.approx(
        perf["q0_evap_jkg"] / (perf["w_low_jkg"] + r * perf["w_high_jkg"]), rel=1e-9)
    assert perf["cop_low_stage"] == pytest.approx(
        perf["q0_evap_jkg"] / perf["w_low_jkg"], rel=1e-9)
    assert perf["cop_high_stage"] == pytest.approx(q0_ht / perf["w_high_jkg"], rel=1e-9)
    assert res["lgph"] is None
    # 复叠按级输出两套包络（工质不同，各画一张 p-h 图）
    assert len(res["lgph_stages"]) == 2
    assert {s["stage"] for s in res["lgph_stages"]} == {"低温级", "高温级"}
    for s in res["lgph_stages"]:
        assert len(s["saturation"]) > 40


def test_cascade_auto_middle_temp_and_stage_eta():
    res = cycle.solve("R404A", "cascade", 228.15, 313.15, fluid_ht="R134a", eta_isen_hp=0.7)
    perf = res["performance"]
    assert perf["middle_pressure_auto"] is True
    assert perf["t_middle_k"] == pytest.approx((228.15 * 313.15) ** 0.5, rel=1e-9)
    assert perf["eta_isen_actual_lp"] == pytest.approx(0.8)
    assert perf["eta_isen_actual_hp"] == pytest.approx(0.7)


def test_two_stage_mass_flow_consistency():
    q_kw = 100.0
    res = cycle.solve("R134a", "two_stage_complete", TE, TC, t_middle_k=T_MID, q_evap_kw=q_kw)
    perf = res["performance"]
    assert perf["mass_flow_low_kgs"] * perf["q0_evap_jkg"] == pytest.approx(q_kw * 1000.0, rel=1e-9)
    assert perf["mass_flow_high_kgs"] == pytest.approx(perf["mass_flow_low_kgs"] / perf["mass_ratio"], rel=1e-9)
    assert perf["power_compressor_kw"] == pytest.approx(
        perf["mass_flow_low_kgs"] * perf["w_jkg"] / 1000.0, rel=1e-9)


def test_batch2_validation_errors():
    with pytest.raises(DomainError) as exc:
        cycle.solve("R134a", "two_stage_complete", TC, TE)
    assert exc.value.code == "CYCLE_TEMP_ORDER"
    with pytest.raises(DomainError) as exc:
        cycle.solve("R134a", "two_stage_complete", TE, TC, t_middle_k=TE - 5.0)
    assert exc.value.code == "CYCLE_MIDDLE_TEMP_RANGE"
    with pytest.raises(DomainError) as exc:
        cycle.solve("R134a", "cascade", 228.15, 313.15, approach_k=0.0)
    assert exc.value.code == "CYCLE_APPROACH_RANGE"
    with pytest.raises(DomainError) as exc:
        cycle.solve("R134a", "cascade", 228.15, 313.15, t_middle_k=320.0)
    assert exc.value.code == "CYCLE_MIDDLE_TEMP_RANGE"
    with pytest.raises(DomainError) as exc:
        cycle.solve("R134a", "two_stage_incomplete", TE, TC, subcool_coil_k=-1.0)
    assert exc.value.code == "CYCLE_SUBCOOL_RANGE"
    with pytest.raises(DomainError) as exc:
        cycle.solve("R134a", "two_stage_complete", TE, TC, overrides={"t_suction_k": TE + 5.0})
    assert exc.value.code == "CYCLE_OVERRIDE_UNSUPPORTED"


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_api_two_stage_and_cascade(client):
    for cycle_key, extra in (
        ("two_stage_complete", {"t_middle_k": T_MID}),
        ("two_stage_incomplete", {"t_middle_k": T_MID, "subcool_coil_k": 5.0}),
        ("cascade", {"fluid_ht": "R134a", "approach_k": 5.0}),
    ):
        r = client.post("/api/v1/cycle/solve", json={
            "fluid": "R134a" if cycle_key != "cascade" else "R404A",
            "cycle": cycle_key, "t_evap_k": TE, "t_cond_k": TC,
            "eta_isen": 0.8, "q_evap_kw": 100.0, **extra,
        })
        assert r.status_code == 200, cycle_key
        body = r.json()
        assert len(body["points"]) == 8
        assert body["performance"]["cop_actual"] > 0
        assert body["performance"]["mass_flow_low_kgs"] > 0
