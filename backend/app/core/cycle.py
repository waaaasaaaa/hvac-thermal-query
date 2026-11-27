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
    "basic": {"label": "单级基本理论循环", "kind": "single", "superheat": "fixed0", "subcool": "fixed0"},
    "superheat_subcool": {"label": "过冷 / 过热循环", "kind": "single", "superheat": "input", "subcool": "input"},
    "regenerator": {"label": "回热循环（气-液热交换器）", "kind": "single", "superheat": "input", "subcool": "computed"},
    "two_stage_complete": {"label": "双级压缩·一次节流·中间完全冷却（氨）", "kind": "two_stage"},
    "two_stage_incomplete": {"label": "双级压缩·一次节流·中间不完全冷却（氟，盘管式）", "kind": "two_stage"},
    "cascade": {"label": "复叠式（低温级 + 高温级）", "kind": "cascade"},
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


def _compress(fluid: str, h_in: float, s_in: float, p_out: float, eta: float) -> tuple[float, float, float]:
    """压缩级：返回 (等熵终点焓, 实际终点焓, 实际排气温度)，IIR 原始值。"""
    h_s = _h_ps(fluid, p_out, s_in)
    require(h_s > h_in, "CYCLE_COMPRESS_INVALID", "压缩终点焓不大于吸气焓，请检查蒸发/冷凝参数",
            {"h_in_jkg": h_in, "h_isentropic_jkg": h_s})
    h_out = h_in + (h_s - h_in) / eta
    t_out = _t_ph(fluid, p_out, h_out)
    return h_s, h_out, t_out


def _finalize(cycle: str, tmpl: dict, fluid: str, fluid_name: str, reference: str,
              dh: float, ds: float, points_spec: list, perf: dict, warnings: list,
              lgph_sat: list | None) -> dict:
    points = []
    for label, name, stage, p_pa, h_raw, s_raw, x in points_spec:
        t_k = _t_ph(fluid, p_pa, h_raw)
        if s_raw is None:
            s_raw = refrigerant._call(fluid, "S", "P", p_pa, "H", h_raw)
        points.append(_point(fluid, label, name, p_pa, t_k, h_raw, s_raw, dh, ds, reference, x, stage))
    return {
        "fluid": fluid,
        "fluid_name": fluid_name,
        "cycle": cycle,
        "cycle_label": tmpl["label"],
        "points": points,
        "performance": perf,
        "warnings": warnings,
        "lgph": {"saturation": lgph_sat} if lgph_sat is not None else None,
        "reference": {"name": reference, "description": refrigerant.REFERENCES[reference]},
        "source": SOURCE,
    }


def _check_eta(eta: float, tag: str = "") -> float:
    eta = float(eta)
    label = f"{tag}等熵效率" if tag else "等熵效率"
    require(0.0 < eta <= 1.0, "CYCLE_ETA_RANGE", f"{label}应在 (0, 1] 内", {"eta_isen": eta})
    return eta


def _middle_state(fluid: str, t_middle_k: float | None, p_evap: float, p_cond: float,
                  t_evap_k: float, t_cond_k: float) -> tuple[float, float, bool]:
    """中间状态：返回 (p_middle, t_middle, 是否经验式)。指定中间温度取泡点压力；缺省按 Pa=√(Pe·Pc)。"""
    if t_middle_k is None:
        p_mid = (p_evap * p_cond) ** 0.5
        t_mid = _sat_t(fluid, p_mid)
        auto = True
    else:
        t_mid = float(t_middle_k)
        auto = False
    require(t_evap_k < t_mid < t_cond_k, "CYCLE_MIDDLE_TEMP_RANGE",
            f"中间温度 {t_mid - 273.15:.2f} ℃ 必须介于蒸发温度与冷凝温度之间",
            {"t_evap_k": t_evap_k, "t_middle_k": t_mid, "t_cond_k": t_cond_k})
    p_mid = _sat_p(fluid, t_mid, 0.0)
    return p_mid, t_mid, auto


def _sat_t(fluid: str, p_pa: float) -> float:
    try:
        return float(CP.PropsSI("T", "P", p_pa, "Q", 0, fluid))
    except Exception as exc:
        raise DomainError("CYCLE_SAT_FAILED", f"{fluid} 在 {p_pa / 1e6:.4f} MPa 的饱和温度求解失败",
                          {"p_pa": p_pa}) from exc


def _envelope(fluid: str, t_lo: float, dh: float, ds: float, n_sat: int = 48) -> list[dict]:
    """lgP-h 饱和包络采样（IIR 原始值 + 基准平移），温度下限自动钳到工质三相点以上。"""
    tcrit = float(CP.PropsSI("Tcrit", fluid))
    t_triple = float(CP.PropsSI("Ttriple", fluid))
    t_lo = max(t_lo, t_triple + 1.0)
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
    return sat


def _point(fluid: str, label: str, name: str, p_pa: float, t_k: float, h_raw: float,
           s_raw: float, dh: float, ds: float, reference: str, x: float | None = None,
           stage: str = "") -> dict:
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
        "stage": stage,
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


def _solve_single_stage(fluid: str, cycle: str, tmpl: dict, t_evap_k: float, t_cond_k: float,
                        superheat_k: float = 0.0, subcool_k: float = 0.0,
                        eta_isen: float = 0.80, q_evap_kw: float | None = None,
                        overrides: dict | None = None,
                        reference: str = refrigerant.DEFAULT_REFERENCE) -> dict:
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
    sat = _envelope(fluid, min(t_evap_k, t_cond_k) - 15.0, dh, ds)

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


# ---------------- 二批：双级压缩与复叠式 ----------------

def _near_critical_warning(info: dict, temps: list[float]) -> list[str]:
    if info["t_critical_k"] - max(temps) <= 2.0:
        return ["近临界区（距临界温度 2 K 内），物性变化剧烈，精度下降"]
    return []


def _check_stage_temps(fluid: str, t_evap_k: float, t_cond_k: float) -> None:
    refrigerant._check_t(fluid, t_evap_k)
    refrigerant._check_t(fluid, t_cond_k)
    require(t_cond_k > t_evap_k, "CYCLE_TEMP_ORDER",
            f"冷凝温度必须高于蒸发温度（当前 {t_evap_k - 273.15:.1f} ℃ / {t_cond_k - 273.15:.1f} ℃）",
            {"t_evap_k": t_evap_k, "t_cond_k": t_cond_k})


def _solve_two_stage_complete(fluid: str, tmpl: dict, t_evap_k: float, t_cond_k: float,
                              t_middle_k: float | None, eta_isen: float, eta_isen_hp: float | None,
                              q_evap_kw: float | None, reference: str) -> dict:
    """双级压缩·一次节流·中间完全冷却（氨系统典型）。

    低压级排气全部进入中间冷却器冷却至 pm 饱和汽；高压级节流液在中间冷却器内闪蒸。
    教材推导：吴业正《制冷原理及设备》双级压缩循环。
    """
    refrigerant._check_fluid(fluid)
    info = refrigerant.fluid_info(fluid)
    fluid_name = refrigerant._check_fluid(fluid)["name"]
    if reference == "IIR":
        try:
            CP.set_reference_state(fluid, "IIR")
        except Exception:
            pass
    dh, ds = refrigerant._shift(fluid, reference)
    warnings = _near_critical_warning(info, [t_evap_k, t_cond_k])

    te, tc = float(t_evap_k), float(t_cond_k)
    _check_stage_temps(fluid, te, tc)
    eta_lp = _check_eta(eta_isen)
    eta_hp = _check_eta(eta_isen_hp if eta_isen_hp is not None else eta_isen, "高压级")

    p_evap = _sat_p(fluid, te, 1.0)
    p_cond = _sat_p(fluid, tc, 0.0)
    p_mid, t_mid, mid_auto = _middle_state(fluid, t_middle_k, p_evap, p_cond, te, tc)
    if mid_auto:
        warnings.append(f"中间压力未指定，按 Pa = √(Pe·Pc) 经验式取，对应中间温度约 {t_mid - 273.15:.2f} ℃")

    # 低压级：1 → 1'
    h1 = refrigerant._call(fluid, "H", "T", te, "Q", 1)
    s1 = refrigerant._call(fluid, "S", "T", te, "Q", 1)
    h1s, h1p, t1p = _compress(fluid, h1, s1, p_mid, eta_lp)
    # 中间冷却器：1' 完全冷却为 pm 饱和汽（点 2），高压级节流液闪蒸
    h2 = refrigerant._call(fluid, "H", "T", t_mid, "Q", 1)
    s2 = refrigerant._call(fluid, "S", "T", t_mid, "Q", 1)
    require(h1p > h2, "CYCLE_MIDDLE_COOLING_INVALID",
            f"低压级排气焓低于中间压力 {p_mid / 1e6:.4f} MPa 下饱和汽焓，完全冷却不成立，请检查中间温度",
            {"h_discharge_jkg": h1p + dh, "h_g_middle_jkg": h2 + dh})
    # 高压级：2 → 2'
    h2s, h2p, t2p = _compress(fluid, h2, s2, p_cond, eta_hp)
    # 冷凝与节流：3 → 3'（等焓入中间冷却器）、4（pm 饱和液出）
    h3 = refrigerant._call(fluid, "H", "T", tc, "Q", 0)
    s3 = refrigerant._call(fluid, "S", "T", tc, "Q", 0)
    h3p = h3
    h4 = refrigerant._call(fluid, "H", "P", p_mid, "Q", 0)
    x3p = (h3p - h4) / (h2 - h4)
    require(0.0 < x3p < 1.0, "CYCLE_FLASH_INVALID",
            "高压级节流后干度超出 (0, 1)，请检查中间温度", {"x": x3p})
    # 低压级节流：4 → 5
    h_f_evap = refrigerant._call(fluid, "H", "P", p_evap, "Q", 0)
    h5 = h4
    x5 = (h5 - h_f_evap) / (h1 - h_f_evap)
    require(0.0 <= x5 < 1.0, "CYCLE_X4_INVALID",
            "低压级节流后干度超出 (0, 1)，请检查蒸发/冷凝温度", {"x4": x5})
    s5 = refrigerant._call(fluid, "S", "P", p_evap, "H", h5)

    # 中间冷却器质量/能量平衡：m_lp·(h1' − h4) = m_hp·(h2 − h3')
    y = (h2 - h3p) / (h1p - h4)
    require(0.0 < y < 1.0, "CYCLE_MASS_RATIO_INVALID",
            "中间冷却器质量平衡解出的流量比异常，请检查中间温度与各级效率",
            {"y": y})

    q0 = h1 - h5
    w_low = h1p - h1
    w_high_unit = h2p - h2
    w = w_low + w_high_unit / y
    qk = (h2p - h3) / y
    require(w > 0, "CYCLE_WORK_NONPOSITIVE", "总压缩功非正，请检查参数", {"w_jkg": w})
    y_s = (h2 - h3p) / (h1s - h4)
    w_s_total = (h1s - h1) + (h2s - h2) / y_s
    v1 = 1.0 / refrigerant._call(fluid, "D", "P", p_evap, "H", h1)

    perf = {
        "p_evap_pa": p_evap,
        "p_middle_pa": p_mid,
        "p_cond_pa": p_cond,
        "t_middle_k": t_mid,
        "middle_pressure_auto": mid_auto,
        "pressure_ratio_low": p_mid / p_evap,
        "pressure_ratio_high": p_cond / p_mid,
        "q0_evap_jkg": q0,
        "w_low_jkg": w_low,
        "w_high_jkg": w_high_unit,
        "w_jkg": w,
        "qk_jkg": qk,
        "cop_theoretical": q0 / w_s_total,
        "cop_actual": q0 / w,
        "qv_jm3": q0 / v1,
        "mass_ratio": y,
        "mass_ratio_note": "y = 低压级流量 / 高压级流量（中间冷却器质量平衡）",
        "t_discharge_low_k": t1p,
        "t_discharge_high_k": t2p,
        "eta_isen_actual_lp": eta_lp,
        "eta_isen_actual_hp": eta_hp,
        "t_liquid_before_valve_k": t_mid,
    }
    if q_evap_kw is not None:
        m_low = float(q_evap_kw) * 1000.0 / q0
        perf.update({
            "mass_flow_low_kgs": m_low,
            "mass_flow_high_kgs": m_low / y,
            "power_compressor_kw": m_low * w / 1000.0,
            "q_condenser_kw": m_low * qk / 1000.0,
            "volume_flow_m3s": m_low * v1,
        })

    spec = [
        ("1", "低压级吸气 = 蒸发器出口（饱和汽）", "低压级", p_evap, h1, s1, None),
        ("1'", "低压级排气（过热）", "低压级", p_mid, h1p, None, None),
        ("2", "中间冷却器出口 = 高压级吸气（饱和汽，完全冷却）", "中间冷却器", p_mid, h2, s2, None),
        ("2'", "高压级排气（过热）", "高压级", p_cond, h2p, None, None),
        ("3", "冷凝器出口（饱和液）", "高压级", p_cond, h3, s3, None),
        ("3'", "高压级节流后（两相）", "中间冷却器", p_mid, h3p, None, x3p),
        ("4", "中间冷却器出口液 = 低压级节流前（饱和液）", "中间冷却器", p_mid, h4, None, None),
        ("5", "低压级节流后（两相）", "低压级", p_evap, h5, s5, x5),
    ]
    sat = _envelope(fluid, min(te, t_mid) - 15.0, dh, ds)
    return _finalize("two_stage_complete", tmpl, fluid, fluid_name, reference, dh, ds, spec, perf, warnings, sat)


def _solve_two_stage_incomplete(fluid: str, tmpl: dict, t_evap_k: float, t_cond_k: float,
                                t_middle_k: float | None, eta_isen: float, eta_isen_hp: float | None,
                                subcool_coil_k: float | None, q_evap_kw: float | None,
                                reference: str) -> dict:
    """双级压缩·一次节流·中间不完全冷却（氟系统典型，盘管式中间冷却器）。

    冷凝器出口主流体经中间冷却器盘管过冷（3 → 3'），盘管放热量蒸发出补气蒸气（5，pm 饱和汽），
    补气与低压级排气混合为高压级吸气（点 2，仍过热，即"不完全冷却"）。
    """
    refrigerant._check_fluid(fluid)
    info = refrigerant.fluid_info(fluid)
    fluid_name = refrigerant._check_fluid(fluid)["name"]
    if reference == "IIR":
        try:
            CP.set_reference_state(fluid, "IIR")
        except Exception:
            pass
    dh, ds = refrigerant._shift(fluid, reference)
    warnings = _near_critical_warning(info, [t_evap_k, t_cond_k])

    te, tc = float(t_evap_k), float(t_cond_k)
    _check_stage_temps(fluid, te, tc)
    eta_lp = _check_eta(eta_isen)
    eta_hp = _check_eta(eta_isen_hp if eta_isen_hp is not None else eta_isen, "高压级")
    coil_sub = 5.0 if subcool_coil_k is None else float(subcool_coil_k)
    require(0.0 <= coil_sub <= MAX_DT_K, "CYCLE_SUBCOOL_RANGE",
            f"盘管出口过冷度应在 0 ~ {MAX_DT_K} K 内", {"subcool_coil_k": coil_sub})

    p_evap = _sat_p(fluid, te, 1.0)
    p_cond = _sat_p(fluid, tc, 0.0)
    p_mid, t_mid, mid_auto = _middle_state(fluid, t_middle_k, p_evap, p_cond, te, tc)
    if mid_auto:
        warnings.append(f"中间压力未指定，按 Pa = √(Pe·Pc) 经验式取，对应中间温度约 {t_mid - 273.15:.2f} ℃")

    # 低压级：1 → 1'
    h1 = refrigerant._call(fluid, "H", "T", te, "Q", 1)
    s1 = refrigerant._call(fluid, "S", "T", te, "Q", 1)
    h1s, h1p, t1p = _compress(fluid, h1, s1, p_mid, eta_lp)
    # 盘管过冷：3 → 3'；放热量决定补气比 z
    h3 = refrigerant._call(fluid, "H", "T", tc, "Q", 0)
    s3 = refrigerant._call(fluid, "S", "T", tc, "Q", 0)
    h3c = h3 if coil_sub == 0 else _h_pt(fluid, p_cond, tc - coil_sub)
    h_f_evap = refrigerant._call(fluid, "H", "P", p_evap, "Q", 0)
    require(h3c >= h_f_evap - 1e-6, "CYCLE_LIQUID_FLASH",
            "盘管出口焓低于蒸发压力下饱和液焓，液管会在阀前闪蒸，请减小盘管过冷度",
            {"h_jkg": h3c + dh, "h_f_evap_jkg": h_f_evap + dh})
    hg_m = refrigerant._call(fluid, "H", "T", t_mid, "Q", 1)
    z = (h3 - h3c) / (hg_m - h3)
    require(0.0 <= z < 5.0, "CYCLE_MASS_RATIO_INVALID",
            "盘管平衡解出的补气比异常，请检查盘管过冷度与中间温度", {"z": z})
    if z == 0.0:
        warnings.append("盘管过冷度为 0，无补气蒸气，中间冷却器不起作用")
    # 混合：1' 与 5（pm 饱和汽）→ 2（不完全冷却，仍过热）
    h2 = (h1p + z * hg_m) / (1.0 + z)
    require(h2 >= hg_m - 1e-6, "CYCLE_MIXING_INVALID",
            "混合点焓低于中间压力饱和汽焓，与不完全冷却假设矛盾，请检查参数",
            {"h_mix_jkg": h2 + dh, "h_g_middle_jkg": hg_m + dh})
    s2 = refrigerant._call(fluid, "S", "P", p_mid, "H", h2)
    # 高压级：2 → 2'
    h2s, h2p, t2p = _compress(fluid, h2, s2, p_cond, eta_hp)
    # 主节流：3' → 4（等焓）
    h4 = h3c
    x4 = (h4 - h_f_evap) / (h1 - h_f_evap)
    require(0.0 <= x4 < 1.0, "CYCLE_X4_INVALID",
            "主回路节流后干度超出 (0, 1)，请检查蒸发/冷凝温度与盘管过冷度", {"x4": x4})
    s4 = refrigerant._call(fluid, "S", "P", p_evap, "H", h4)

    q0 = h1 - h4
    w_low = h1p - h1
    w_high_unit = h2p - h2
    w = w_low + (1.0 + z) * w_high_unit
    qk = (1.0 + z) * (h2p - h3)
    require(w > 0, "CYCLE_WORK_NONPOSITIVE", "总压缩功非正，请检查参数", {"w_jkg": w})
    h2_mix_s = (h1s + z * hg_m) / (1.0 + z)
    s2_mix_s = refrigerant._call(fluid, "S", "P", p_mid, "H", h2_mix_s)
    h2p_s = _h_ps(fluid, p_cond, s2_mix_s)
    w_s_total = (h1s - h1) + (1.0 + z) * (h2p_s - h2_mix_s)
    v1 = 1.0 / refrigerant._call(fluid, "D", "P", p_evap, "H", h1)

    perf = {
        "p_evap_pa": p_evap,
        "p_middle_pa": p_mid,
        "p_cond_pa": p_cond,
        "t_middle_k": t_mid,
        "middle_pressure_auto": mid_auto,
        "pressure_ratio_low": p_mid / p_evap,
        "pressure_ratio_high": p_cond / p_mid,
        "q0_evap_jkg": q0,
        "w_low_jkg": w_low,
        "w_high_jkg": w_high_unit,
        "w_jkg": w,
        "qk_jkg": qk,
        "cop_theoretical": q0 / w_s_total,
        "cop_actual": q0 / w,
        "qv_jm3": q0 / v1,
        "mass_ratio": z,
        "mass_ratio_note": "z = 补气蒸气流量 / 低压级流量（盘管能量平衡）",
        "t_discharge_low_k": t1p,
        "t_discharge_high_k": t2p,
        "eta_isen_actual_lp": eta_lp,
        "eta_isen_actual_hp": eta_hp,
        "t_liquid_before_valve_k": _t_ph(fluid, p_cond, h3c),
        "coil_outlet_subcool_k": coil_sub,
    }
    if q_evap_kw is not None:
        m_low = float(q_evap_kw) * 1000.0 / q0
        perf.update({
            "mass_flow_low_kgs": m_low,
            "mass_flow_high_kgs": m_low * (1.0 + z),
            "power_compressor_kw": m_low * w / 1000.0,
            "q_condenser_kw": m_low * qk / 1000.0,
            "volume_flow_m3s": m_low * v1,
        })

    spec = [
        ("1", "低压级吸气 = 蒸发器出口（饱和汽）", "低压级", p_evap, h1, s1, None),
        ("1'", "低压级排气（过热）", "低压级", p_mid, h1p, None, None),
        ("2", "混合点 = 高压级吸气（过热，不完全冷却）", "高压级", p_mid, h2, None, None),
        ("2'", "高压级排气（过热）", "高压级", p_cond, h2p, None, None),
        ("3", "冷凝器出口（饱和液）", "共同", p_cond, h3, s3, None),
        ("3'", "中间冷却器盘管出口 = 主回路节流前（过冷液）", "中间冷却器", p_cond, h3c, None, None),
        ("4", "主回路节流后（两相）", "低压级", p_evap, h4, s4, x4),
        ("5", "补气闪蒸蒸气（中间压力饱和汽）", "中间冷却器", p_mid, hg_m, None, None),
    ]
    sat = _envelope(fluid, min(te, t_mid) - 15.0, dh, ds)
    return _finalize("two_stage_incomplete", tmpl, fluid, fluid_name, reference, dh, ds, spec, perf, warnings, sat)


def _solve_cascade(fluid: str, tmpl: dict, t_evap_k: float, t_cond_k: float,
                   t_middle_k: float | None, approach_k: float | None, eta_isen: float,
                   eta_isen_hp: float | None, q_evap_kw: float | None, fluid_ht: str | None,
                   reference: str) -> dict:
    """复叠式：低温级 + 冷凝蒸发器 + 高温级，两级各自为基本理论循环。

    中间温度 t_mid = 低温级冷凝温度；高温级蒸发温度 = t_mid − 换热温差（默认 5 K）。
    高温级工质默认与低温级相同，可指定（如低温级 R23、高温级 R134a）。
    """
    fluid_lt = fluid
    fluid_ht = fluid_ht or fluid
    refrigerant._check_fluid(fluid_lt)
    refrigerant._check_fluid(fluid_ht)
    info_lt = refrigerant.fluid_info(fluid_lt)
    info_ht = refrigerant.fluid_info(fluid_ht)
    name_lt = refrigerant._check_fluid(fluid_lt)["name"]
    name_ht = refrigerant._check_fluid(fluid_ht)["name"]
    if reference == "IIR":
        for f in {fluid_lt, fluid_ht}:
            try:
                CP.set_reference_state(f, "IIR")
            except Exception:
                pass
    dh_lt, ds_lt = refrigerant._shift(fluid_lt, reference)
    dh_ht, ds_ht = refrigerant._shift(fluid_ht, reference)

    te, tc = float(t_evap_k), float(t_cond_k)
    refrigerant._check_t(fluid_lt, te)
    refrigerant._check_t(fluid_ht, tc)
    require(tc > te, "CYCLE_TEMP_ORDER",
            f"高温级冷凝温度必须高于低温级蒸发温度（当前 {te - 273.15:.1f} ℃ / {tc - 273.15:.1f} ℃）",
            {"t_evap_k": te, "t_cond_k": tc})
    eta_lt = _check_eta(eta_isen, "低温级")
    eta_ht = _check_eta(eta_isen_hp if eta_isen_hp is not None else eta_isen, "高温级")
    approach = 5.0 if approach_k is None else float(approach_k)
    require(0.0 < approach <= 30.0, "CYCLE_APPROACH_RANGE",
            "复叠换热温差应在 0 ~ 30 K 内", {"approach_k": approach})

    if t_middle_k is None:
        t_mid = (te * tc) ** 0.5
        mid_auto = True
    else:
        t_mid = float(t_middle_k)
        mid_auto = False
    require(te < t_mid < tc, "CYCLE_MIDDLE_TEMP_RANGE",
            f"中间温度 {t_mid - 273.15:.2f} ℃ 必须介于低温级蒸发温度与高温级冷凝温度之间",
            {"t_evap_k": te, "t_middle_k": t_mid, "t_cond_k": tc})
    t_ht_evap = t_mid - approach
    refrigerant._check_t(fluid_ht, t_ht_evap)
    warnings = (_near_critical_warning(info_lt, [te, t_mid])
                + _near_critical_warning(info_ht, [t_ht_evap, tc]))
    if mid_auto:
        warnings.append(f"中间温度未指定，按 √(Te·Tc) = {t_mid - 273.15:.2f} ℃ 经验式取")

    # ---- 低温级（basic 循环） ----
    p_eL = _sat_p(fluid_lt, te, 1.0)
    p_cL = _sat_p(fluid_lt, t_mid, 0.0)
    hL1 = refrigerant._call(fluid_lt, "H", "T", te, "Q", 1)
    sL1 = refrigerant._call(fluid_lt, "S", "T", te, "Q", 1)
    hL1s, hL2, tL2 = _compress(fluid_lt, hL1, sL1, p_cL, eta_lt)
    hL3 = refrigerant._call(fluid_lt, "H", "T", t_mid, "Q", 0)
    sL3 = refrigerant._call(fluid_lt, "S", "T", t_mid, "Q", 0)
    hL4 = hL3
    h_fL = refrigerant._call(fluid_lt, "H", "P", p_eL, "Q", 0)
    xL4 = (hL4 - h_fL) / (hL1 - h_fL)
    require(0.0 <= xL4 < 1.0, "CYCLE_X4_INVALID",
            "低温级节流后干度超出 (0, 1)，请检查温度参数", {"x4": xL4})
    sL4 = refrigerant._call(fluid_lt, "S", "P", p_eL, "H", hL4)
    q0_lt = hL1 - hL4
    w_lt = hL2 - hL1
    w_lt_s = hL1s - hL1
    qk_lt = hL2 - hL3

    # ---- 高温级（basic 循环，蒸发温度 = t_mid − 换热温差） ----
    p_eH = _sat_p(fluid_ht, t_ht_evap, 1.0)
    p_cH = _sat_p(fluid_ht, tc, 0.0)
    hH1 = refrigerant._call(fluid_ht, "H", "T", t_ht_evap, "Q", 1)
    sH1 = refrigerant._call(fluid_ht, "S", "T", t_ht_evap, "Q", 1)
    hH1s, hH2, tH2 = _compress(fluid_ht, hH1, sH1, p_cH, eta_ht)
    hH3 = refrigerant._call(fluid_ht, "H", "T", tc, "Q", 0)
    sH3 = refrigerant._call(fluid_ht, "S", "T", tc, "Q", 0)
    hH4 = hH3
    h_fH = refrigerant._call(fluid_ht, "H", "P", p_eH, "Q", 0)
    xH4 = (hH4 - h_fH) / (hH1 - h_fH)
    require(0.0 <= xH4 < 1.0, "CYCLE_X4_INVALID",
            "高温级节流后干度超出 (0, 1)，请检查温度参数", {"x4": xH4})
    sH4 = refrigerant._call(fluid_ht, "S", "P", p_eH, "H", hH4)
    q0_ht = hH1 - hH4
    w_ht = hH2 - hH1
    w_ht_s = hH1s - hH1
    require(q0_ht > 0 and w_ht > 0, "CYCLE_WORK_NONPOSITIVE",
            "高温级循环性能异常，请检查温度参数", {"q0_ht_jkg": q0_ht, "w_ht_jkg": w_ht})

    # 耦合：冷凝蒸发器能量平衡 → m_ht/m_lt = qk_lt / q0_ht
    r = qk_lt / q0_ht
    require(r > 0.0, "CYCLE_MASS_RATIO_INVALID", "复叠流量比异常，请检查温度参数", {"r": r})

    q0 = q0_lt
    w = w_lt + r * w_ht
    qk_total = r * (hH2 - hH3)
    require(w > 0, "CYCLE_WORK_NONPOSITIVE", "总压缩功非正，请检查参数", {"w_jkg": w})
    v1 = 1.0 / refrigerant._call(fluid_lt, "D", "P", p_eL, "H", hL1)

    perf = {
        "p_evap_pa": p_eL,
        "p_middle_pa": p_cL,
        "p_cond_pa": p_cH,
        "t_middle_k": t_mid,
        "middle_pressure_auto": mid_auto,
        "approach_k": approach,
        "t_ht_evap_k": t_ht_evap,
        "pressure_ratio_low": p_cL / p_eL,
        "pressure_ratio_high": p_cH / p_eH,
        "q0_evap_jkg": q0,
        "w_low_jkg": w_lt,
        "w_high_jkg": w_ht,
        "w_jkg": w,
        "qk_jkg": qk_total,
        "cop_low_stage": q0_lt / w_lt,
        "cop_high_stage": q0_ht / w_ht,
        "cop_theoretical": q0 / (w_lt_s + r * w_ht_s),
        "cop_actual": q0 / w,
        "qv_jm3": q0 / v1,
        "mass_ratio": r,
        "mass_ratio_note": "r = 高温级流量 / 低温级流量（冷凝蒸发器能量平衡）",
        "t_discharge_low_k": tL2,
        "t_discharge_high_k": tH2,
        "eta_isen_actual_lp": eta_lt,
        "eta_isen_actual_hp": eta_ht,
        "fluid_ht": fluid_ht,
    }
    if q_evap_kw is not None:
        m_lt = float(q_evap_kw) * 1000.0 / q0
        perf.update({
            "mass_flow_low_kgs": m_lt,
            "mass_flow_high_kgs": m_lt * r,
            "power_compressor_kw": m_lt * w / 1000.0,
            "q_condenser_kw": m_lt * qk_total / 1000.0,
            "volume_flow_m3s": m_lt * v1,
        })

    points = []
    lt_spec = [
        ("1", "低温级蒸发器出口 = 压缩机吸气（饱和汽）", p_eL, hL1, sL1, None),
        ("1'", "低温级压缩机排气（过热）", p_cL, hL2, None, None),
        ("2", "低温级冷凝器出口（饱和液，冷凝蒸发器）", p_cL, hL3, sL3, None),
        ("3", "低温级节流后（两相）", p_eL, hL4, sL4, xL4),
    ]
    ht_spec = [
        ("4", "高温级蒸发器出口 = 压缩机吸气（饱和汽，冷凝蒸发器）", p_eH, hH1, sH1, None),
        ("4'", "高温级压缩机排气（过热）", p_cH, hH2, None, None),
        ("5", "高温级冷凝器出口（饱和液）", p_cH, hH3, sH3, None),
        ("6", "高温级节流后（两相）", p_eH, hH4, sH4, xH4),
    ]
    for label, name, p_pa, h_raw, s_raw, x in lt_spec:
        t_k = _t_ph(fluid_lt, p_pa, h_raw)
        if s_raw is None:
            s_raw = refrigerant._call(fluid_lt, "S", "P", p_pa, "H", h_raw)
        points.append(_point(fluid_lt, label, name, p_pa, t_k, h_raw, s_raw, dh_lt, ds_lt, reference, x, "低温级"))
    for label, name, p_pa, h_raw, s_raw, x in ht_spec:
        t_k = _t_ph(fluid_ht, p_pa, h_raw)
        if s_raw is None:
            s_raw = refrigerant._call(fluid_ht, "S", "P", p_pa, "H", h_raw)
        points.append(_point(fluid_ht, label, name, p_pa, t_k, h_raw, s_raw, dh_ht, ds_ht, reference, x, "高温级"))

    return {
        "fluid": fluid_lt,
        "fluid_name": name_lt,
        "fluid_ht": fluid_ht,
        "fluid_ht_name": name_ht,
        "cycle": "cascade",
        "cycle_label": tmpl["label"],
        "points": points,
        "performance": perf,
        "warnings": warnings,
        "lgph": None,
        "lgph_stages": [
            {"stage": "低温级", "fluid": fluid_lt, "fluid_name": name_lt,
             "saturation": _envelope(fluid_lt, min(te, t_mid) - 15.0, dh_lt, ds_lt)},
            {"stage": "高温级", "fluid": fluid_ht, "fluid_name": name_ht,
             "saturation": _envelope(fluid_ht, min(t_ht_evap, tc) - 15.0, dh_ht, ds_ht)},
        ],
        "reference": {"name": reference, "description": refrigerant.REFERENCES[reference]},
        "source": SOURCE,
    }


def solve(fluid: str, cycle: str, t_evap_k: float, t_cond_k: float,
          superheat_k: float = 0.0, subcool_k: float = 0.0,
          eta_isen: float = 0.80, q_evap_kw: float | None = None,
          overrides: dict | None = None,
          reference: str = refrigerant.DEFAULT_REFERENCE,
          t_middle_k: float | None = None, eta_isen_hp: float | None = None,
          subcool_coil_k: float | None = None, approach_k: float | None = None,
          fluid_ht: str | None = None) -> dict:
    """循环求解分发：按模板 kind 路由到单级 / 双级 / 复叠求解器。"""
    require(cycle in CYCLES, "CYCLE_UNKNOWN", f"不支持的循环类型：{cycle}", {"allowed": list(CYCLES)})
    tmpl = CYCLES[cycle]
    if q_evap_kw is not None:
        require(float(q_evap_kw) > 0, "CYCLE_Q_RANGE", "制冷量必须大于 0", {"q_evap_kw": q_evap_kw})
    require(reference in refrigerant.REFERENCES, "REFERENCE_UNKNOWN",
            f"未知焓基准：{reference}", {"allowed": list(refrigerant.REFERENCES)})
    kind = tmpl["kind"]
    if kind in ("two_stage", "cascade") and overrides:
        raise DomainError("CYCLE_OVERRIDE_UNSUPPORTED",
                          "双级与复叠循环暂不支持状态点覆盖；中间温度、各级等熵效率等参数已可指定",
                          {"cycle": cycle})
    if kind == "single":
        return _solve_single_stage(fluid, cycle, tmpl, t_evap_k, t_cond_k,
                                   superheat_k=superheat_k, subcool_k=subcool_k,
                                   eta_isen=eta_isen, q_evap_kw=q_evap_kw,
                                   overrides=overrides, reference=reference)
    if cycle == "two_stage_complete":
        return _solve_two_stage_complete(fluid, tmpl, t_evap_k, t_cond_k, t_middle_k,
                                         eta_isen, eta_isen_hp, q_evap_kw, reference)
    if cycle == "two_stage_incomplete":
        return _solve_two_stage_incomplete(fluid, tmpl, t_evap_k, t_cond_k, t_middle_k,
                                           eta_isen, eta_isen_hp, subcool_coil_k,
                                           q_evap_kw, reference)
    return _solve_cascade(fluid, tmpl, t_evap_k, t_cond_k, t_middle_k, approach_k,
                          eta_isen, eta_isen_hp, q_evap_kw, fluid_ht, reference)
