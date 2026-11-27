"""制冷循环分析（M8）：循环模板 + 状态点指定。

推导口径：吴业正《制冷原理及设备》单级蒸气压缩理论循环（ASHRAE Fundamentals Ch.2 旁注）。
制冷量分段口径（用户 2026-11-26 确认）：q0 只计蒸发段有效制冷，吸气过热段单独列出，
另给含过热的 q0_total；理论 COP 与实际 COP 双出。

内部计算一律用 IIR 原始焓熵（CoolProp 基准），基准平移只在输出时叠加；
性能指标（q0、w、COP 等）为焓差，与基准无关。
"""

from __future__ import annotations

from . import refrigerant
from .coolprop_rt import CP
from .errors import DomainError, require

SOURCE = ("循环推导：吴业正《制冷原理及设备》（单级蒸气压缩理论循环，ASHRAE Fundamentals Ch.2 旁注）；"
          "物性 CoolProp 8.1.0 实时计算")

CYCLES = {
    "basic": {"label": "单级基本理论循环", "superheat": "fixed0", "subcool": "fixed0"},
    "superheat_subcool": {"label": "过冷 / 过热循环", "superheat": "input", "subcool": "input"},
    "regenerator": {"label": "回热循环（气-液热交换器）", "superheat": "input", "subcool": "computed"},
}

MAX_DT_K = 80.0
OVERRIDE_KEYS = ("t_suction_k", "t_liquid_k", "t_discharge_k")


def cycles_catalog() -> list[dict]:
    return [{"cycle": key, "label": val["label"]} for key, val in CYCLES.items()]


def _sat_p(fluid: str, t_k: float, q: float) -> float:
    try:
        return float(CP.PropsSI("P", "T", t_k, "Q", q, fluid))
    except Exception as exc:
        raise DomainError("CYCLE_SAT_FAILED", f"{fluid} 在 {t_k - 273.15:.2f} ℃ 的饱和压力求解失败",
                          {"t_k": t_k}) from exc


def _h_pt(fluid: str, p_pa: float, t_k: float) -> float:
    return refrigerant._call(fluid, "H", "P", p_pa, "T", t_k)


def _s_pt(fluid: str, p_pa: float, t_k: float) -> float:
    return refrigerant._call(fluid, "S", "P", p_pa, "T", t_k)


def _h_ps(fluid: str, p_pa: float, s_jkgk: float) -> float:
    try:
        return refrigerant._call(fluid, "H", "P", p_pa, "S", s_jkgk)
    except Exception as exc:
        raise DomainError("CYCLE_ISENTROPIC_FAILED",
                          "等熵压缩终点求解失败：排气压力下熵值超出状态方程适用域",
                          {"p_pa": p_pa, "s_jkgk": s_jkgk}) from exc


def _t_ph(fluid: str, p_pa: float, h_raw: float) -> float:
    try:
        return float(CP.PropsSI("T", "P", p_pa, "H", h_raw, fluid))
    except Exception as exc:
        raise DomainError("CYCLE_STATE_FAILED", f"{fluid} 在给定 P、h 下温度求解失败",
                          {"p_pa": p_pa}) from exc


def _point(fluid: str, label: str, name: str, p_pa: float, t_k: float, h_raw: float,
           s_raw: float, dh: float, ds: float, reference: str, x: float | None = None) -> dict:
    v = 1.0 / refrigerant._call(fluid, "D", "P", p_pa, "H", h_raw)
    phase = refrigerant._phase_name(fluid, "P", p_pa, "H", h_raw)
    if phase == "两相" and x is None:
        # 恰在饱和线上时 PhaseSI 报两相，按干度细分饱和液/饱和汽
        hf = refrigerant._call(fluid, "H", "P", p_pa, "Q", 0)
        hg = refrigerant._call(fluid, "H", "P", p_pa, "Q", 1)
        q = (h_raw - hf) / (hg - hf)
        if q >= 1.0 - 1e-8:
            phase = "饱和汽"
        elif q <= 1e-8:
            phase = "饱和液"
    if x is not None:
        phase = "两相"
    return {
        "label": label,
        "name": name,
        "p_pa": p_pa,
        "t_k": t_k,
        "h_jkg": h_raw + dh,
        "s_jkgk": s_raw + ds,
        "v_m3kg": v,
        "rho_kgm3": 1.0 / v,
        "x": x,
        "phase": phase,
        "reference": {"name": reference, "description": refrigerant.REFERENCES[reference]},
        "source": SOURCE,
    }


def solve(fluid: str, cycle: str, t_evap_k: float, t_cond_k: float,
          superheat_k: float = 0.0, subcool_k: float = 0.0,
          eta_isen: float = 0.80, q_evap_kw: float | None = None,
          overrides: dict | None = None,
          reference: str = refrigerant.DEFAULT_REFERENCE) -> dict:
    require(cycle in CYCLES, "CYCLE_UNKNOWN", f"不支持的循环类型：{cycle}", {"allowed": list(CYCLES)})
    tmpl = CYCLES[cycle]
    refrigerant._check_fluid(fluid)
    info = refrigerant.fluid_info(fluid)
    fluid_name = refrigerant._check_fluid(fluid)["name"]
    require(reference in refrigerant.REFERENCES, "REFERENCE_UNKNOWN",
            f"未知焓基准：{reference}", {"allowed": list(refrigerant.REFERENCES)})
    if reference == "IIR":
        # CoolProp 冷启动默认基准与 IIR 有约 0.01 J/kg 偏差，显式钉住 IIR 保证内部原始值一致
        try:
            CP.set_reference_state(fluid, "IIR")
        except Exception:
            pass
    dh, ds = refrigerant._shift(fluid, reference)

    overrides = overrides or {}
    unknown = set(overrides) - set(OVERRIDE_KEYS)
    require(not unknown, "CYCLE_OVERRIDE_UNKNOWN", f"不支持的状态点指定：{sorted(unknown)}",
            {"allowed": list(OVERRIDE_KEYS)})

    t_evap_k = float(t_evap_k)
    t_cond_k = float(t_cond_k)
    refrigerant._check_t(fluid, t_evap_k)
    refrigerant._check_t(fluid, t_cond_k)
    require(t_cond_k > t_evap_k, "CYCLE_TEMP_ORDER",
            f"冷凝温度必须高于蒸发温度（当前 {t_evap_k - 273.15:.1f} ℃ / {t_cond_k - 273.15:.1f} ℃）",
            {"t_evap_k": t_evap_k, "t_cond_k": t_cond_k})

    if tmpl["superheat"] == "fixed0" and overrides.get("t_suction_k") is None:
        superheat_k = 0.0
    else:
        require(superheat_k is not None and 0.0 <= superheat_k <= MAX_DT_K,
                "CYCLE_SUPERHEAT_RANGE", f"吸气过热度应在 0 ~ {MAX_DT_K} K 内", {"superheat_k": superheat_k})
    if tmpl["subcool"] == "fixed0" and overrides.get("t_liquid_k") is None:
        subcool_k = 0.0
    elif tmpl["subcool"] == "input":
        require(subcool_k is not None and 0.0 <= subcool_k <= MAX_DT_K,
                "CYCLE_SUBCOOL_RANGE", f"液体过冷度应在 0 ~ {MAX_DT_K} K 内", {"subcool_k": subcool_k})
    eta_isen = float(eta_isen)
    require(0.0 < eta_isen <= 1.0, "CYCLE_ETA_RANGE", "等熵效率应在 (0, 1] 内", {"eta_isen": eta_isen})
    if q_evap_kw is not None:
        require(float(q_evap_kw) > 0, "CYCLE_Q_RANGE", "制冷量必须大于 0", {"q_evap_kw": q_evap_kw})

    warnings = []
    if info["t_critical_k"] - max(t_evap_k, t_cond_k) <= 2.0:
        warnings.append("近临界区（距临界温度 2 K 内），物性变化剧烈，精度下降")

    # 压力取点：蒸发压按 te 露点（点 1 为 te 饱和汽）、冷凝压按 tc 泡点（点 3 为 tc 饱和液），
    # 纯工质两者一致；混合物存在滑移时按点定义各自取压并提示
    p_evap = _sat_p(fluid, t_evap_k, 1.0)
    p_cond = _sat_p(fluid, t_cond_k, 0.0)

    # ---- 点 1：蒸发器出口（te 饱和汽，IIR 原始值） ----
    h1 = refrigerant._call(fluid, "H", "T", t_evap_k, "Q", 1)
    s1 = refrigerant._call(fluid, "S", "T", t_evap_k, "Q", 1)

    # ---- 点 1'：压缩机吸气 ----
    t_suction_override = overrides.get("t_suction_k")
    if t_suction_override is not None:
        require(t_suction_override > t_evap_k,
                "CYCLE_OVERRIDE_SUCTION",
                f"指定吸气温度 {t_suction_override - 273.15:.2f} ℃ 必须高于蒸发温度（露点）{t_evap_k - 273.15:.2f} ℃",
                {"t_suction_k": t_suction_override, "t_evap_k": t_evap_k})
        t1p = float(t_suction_override)
    else:
        t1p = t_evap_k + float(superheat_k)
    if t1p > t_evap_k:
        h1p = _h_pt(fluid, p_evap, t1p)
        s1p = _s_pt(fluid, p_evap, t1p)
    else:
        h1p, s1p = h1, s1
    q_sh = h1p - h1

    # ---- 点 2：压缩机排气 ----
    h2s = _h_ps(fluid, p_cond, s1p)
    t_discharge_override = overrides.get("t_discharge_k")
    if t_discharge_override is not None:
        require(t_discharge_override > t_cond_k,
                "CYCLE_OVERRIDE_DISCHARGE",
                f"指定排气温度 {t_discharge_override - 273.15:.2f} ℃ 必须高于冷凝温度 {t_cond_k - 273.15:.2f} ℃",
                {"t_discharge_k": t_discharge_override, "t_cond_k": t_cond_k})
        h2 = _h_pt(fluid, p_cond, float(t_discharge_override))
        require(h2 > h2s, "CYCLE_OVERRIDE_DISCHARGE_UNPHYSICAL",
                "指定排气温度对应的焓低于等熵压缩终点，违反热力学第二定律，请检查输入",
                {"h_jkg": h2 + dh, "h_isentropic_jkg": h2s + dh})
        eta_actual = (h2s - h1p) / (h2 - h1p)
    else:
        h2 = h1p + (h2s - h1p) / eta_isen
        eta_actual = eta_isen
    t2 = _t_ph(fluid, p_cond, h2)

    # ---- 点 3：冷凝器出口（tc 饱和液） ----
    h3 = refrigerant._call(fluid, "H", "T", t_cond_k, "Q", 0)
    s3 = refrigerant._call(fluid, "S", "T", t_cond_k, "Q", 0)

    # ---- 点 3'：节流前（过冷液 / 回热后过冷液） ----
    h_f_evap = refrigerant._call(fluid, "H", "P", p_evap, "Q", 0)
    t_liquid_override = overrides.get("t_liquid_k")
    if tmpl["subcool"] == "computed" and t_liquid_override is None:
        h3p = h3 - q_sh
        if subcool_k not in (None, 0.0, 0):
            warnings.append("回热循环的过冷度由回热器能量平衡确定，输入的过冷度已忽略")
    elif t_liquid_override is not None:
        require(t_liquid_override < t_cond_k,
                "CYCLE_OVERRIDE_LIQUID",
                f"指定节流前温度 {t_liquid_override - 273.15:.2f} ℃ 必须低于冷凝温度 {t_cond_k - 273.15:.2f} ℃（过冷液）",
                {"t_liquid_k": t_liquid_override, "t_cond_k": t_cond_k})
        h3p = _h_pt(fluid, p_cond, float(t_liquid_override))
    elif subcool_k > 0:
        h3p = _h_pt(fluid, p_cond, t_cond_k - float(subcool_k))
    else:
        h3p = h3
    require(h3p <= h3 + 1e-6, "CYCLE_NOT_SUBCOOLED",
            "节流前状态不是过冷液（焓不低于冷凝压力下的饱和液），请降低节流前温度或过冷度",
            {"h_jkg": h3p + dh, "h_f_cond_jkg": h3 + dh})
    require(h3p >= h_f_evap - 1e-6, "CYCLE_LIQUID_FLASH",
            "节流前焓低于蒸发压力下饱和液焓，液管会在阀前闪蒸，请提高节流前温度或减小过冷度",
            {"h_jkg": h3p + dh, "h_f_evap_jkg": h_f_evap + dh})
    t3p = _t_ph(fluid, p_cond, h3p)

    # ---- 点 4：节流后（等焓，蒸发压两相） ----
    h4 = h3p
    x4 = (h4 - h_f_evap) / (h1 - h_f_evap)
    require(0.0 <= x4 < 1.0, "CYCLE_X4_INVALID",
            "节流后干度超出 (0, 1)，请检查蒸发/冷凝温度与过冷度", {"x4": x4})
    s4 = refrigerant._call(fluid, "S", "P", p_evap, "H", h4)

    # ---- 性能指标（分段口径，焓差与基准无关） ----
    q0 = h1 - h4              # 蒸发段有效制冷量
    q0_total = h1p - h4       # 含吸气过热段
    w = h2 - h1p              # 实际单位压缩功
    w_s = h2s - h1p           # 等熵单位压缩功
    qk = h2 - h3p             # 单位冷凝放热量
    require(w > 0, "CYCLE_WORK_NONPOSITIVE", "压缩功非正，请检查蒸发/冷凝温度", {"w_jkg": w})
    cop_theoretical = q0 / w_s
    cop_actual = q0 / w
    v1p = 1.0 / refrigerant._call(fluid, "D", "P", p_evap, "H", h1p)
    qv = q0 / v1p

    perf = {
        "p_evap_pa": p_evap,
        "p_cond_pa": p_cond,
        "pressure_ratio": p_cond / p_evap,
        "q0_evap_jkg": q0,
        "q_superheat_jkg": q_sh,
        "q0_total_jkg": q0_total,
        "w_jkg": w,
        "w_isentropic_jkg": w_s,
        "qk_jkg": qk,
        "cop_theoretical": cop_theoretical,
        "cop_actual": cop_actual,
        "qv_jm3": qv,
        "eta_isen_actual": eta_actual,
        "t_discharge_k": t2,
        "superheat_suction_k": t1p - t_evap_k,
        "subcool_liquid_k": 0.0 if abs(t_cond_k - t3p) < 1e-6 else t_cond_k - t3p,
        "t_liquid_before_valve_k": t3p,
    }
    if q_evap_kw is not None:
        m = float(q_evap_kw) * 1000.0 / q0
        perf.update({
            "mass_flow_kgs": m,
            "power_compressor_kw": m * w / 1000.0,
            "q_condenser_kw": m * qk / 1000.0,
            "volume_flow_m3s": m * v1p,
        })

    # ---- 状态点表 ----
    glide = float(CP.PropsSI("T", "P", p_evap, "Q", 1, fluid)) - float(CP.PropsSI("T", "P", p_evap, "Q", 0, fluid))
    if glide > 0.5:
        warnings.append(f"混合物存在温度滑移（蒸发侧约 {glide:.1f} K），循环按露点/泡点简化处理，结果供估算")

    if cycle == "basic":
        spec = [
            ("1", "压缩机吸气 = 蒸发器出口（饱和汽）", p_evap, h1p, s1p, None),
            ("2", "压缩机排气", p_cond, h2, None, None),
            ("3", "节流前 = 冷凝器出口（饱和液）", p_cond, h3, s3, None),
            ("4", "节流后（两相）", p_evap, h4, s4, x4),
        ]
    else:
        prefix = "回热器气侧出口 / " if cycle == "regenerator" else ""
        suffix = "回热器液侧出口 / " if cycle == "regenerator" else ""
        spec = [
            ("1", "蒸发器出口（饱和汽）", p_evap, h1, s1, None),
            ("1'", f"{prefix}压缩机吸气（过热）", p_evap, h1p, s1p, None),
            ("2", "压缩机排气", p_cond, h2, None, None),
            ("3", "冷凝器出口（饱和液）", p_cond, h3, s3, None),
            ("3'", f"{suffix}节流前（过冷液）", p_cond, h3p, None, None),
            ("4", "节流后（两相）", p_evap, h4, s4, x4),
        ]

    points = []
    for label, name, p_pa, h_raw, s_raw, x in spec:
        t_k = t2 if label == "2" else (t3p if label == "3'" else None)
        if t_k is None:
            t_k = _t_ph(fluid, p_pa, h_raw)
        if s_raw is None:
            s_raw = refrigerant._call(fluid, "S", "P", p_pa, "H", h_raw)
        points.append(_point(fluid, label, name, p_pa, t_k, h_raw, s_raw, dh, ds, reference, x))

    # ---- lgP-h 简图数据：饱和包络采样 ----
    tcrit = info["t_critical_k"]
    t_lo = max(min(t_evap_k, t_cond_k) - 15.0, info["t_triple_k"] + 1.0)
    n_sat = 48
    sat = []
    for i in range(n_sat):
        t = t_lo + (tcrit - 0.5 - t_lo) * i / (n_sat - 1)
        try:
            sat.append({
                "p_pa": float(CP.PropsSI("P", "T", t, "Q", 1, fluid)),
                "h_f_jkg": refrigerant._call(fluid, "H", "T", t, "Q", 0) + dh,
                "h_g_jkg": refrigerant._call(fluid, "H", "T", t, "Q", 1) + dh,
            })
        except Exception:
            continue

    return {
        "fluid": fluid,
        "fluid_name": fluid_name,
        "cycle": cycle,
        "cycle_label": tmpl["label"],
        "points": points,
        "performance": perf,
        "warnings": warnings,
        "lgph": {"saturation": sat},
        "reference": {"name": reference, "description": refrigerant.REFERENCES[reference]},
        "source": SOURCE,
    }
