"""水与水蒸气（IAPWS-IF97）。

FR-601 饱和水蒸气表；同时为状态点计算器提供水 / 蒸汽介质。
"""

from __future__ import annotations

from .coolprop_rt import CP
from .errors import DomainError, require

FLUID = "IF97::Water"
SOURCE = "IAPWS-IF97 区域方程（CoolProp 8.1.0 IF97 后端）"
REFERENCE = {"name": "IAPWS-IF97", "description": "h、s 以三相点（0.01 ℃）饱和液为基准"}
T_MIN_K = 273.16
T_MAX_K = 1073.15
P_MIN_PA = 611.657
P_MAX_PA = 100.0e6
P_CRIT_PA = 22.064e6
T_CRIT_K = 647.096


def _call(output: str, k1: str, v1: float, k2: str, v2: float) -> float:
    try:
        return float(CP.PropsSI(output, k1, v1, k2, v2, FLUID))
    except Exception as exc:
        raise DomainError(
            "STEAM_CALC_FAILED",
            "IAPWS-IF97 计算失败：状态超出适用范围",
            {"inputs": {k1: v1, k2: v2}, "error": str(exc)},
        ) from exc


def _check_t(t_k: float) -> None:
    require(T_MIN_K <= t_k <= T_MAX_K, "STEAM_T_OUT_OF_RANGE",
            "温度超出 IF97 适用范围（0.01 ~ 800 ℃）", {"t_k": t_k})


def _check_p(p_pa: float) -> None:
    require(P_MIN_PA <= p_pa <= P_MAX_PA, "STEAM_P_OUT_OF_RANGE",
            "压力超出 IF97 适用范围（0.611 kPa ~ 100 MPa）", {"p_pa": p_pa})


def tsat(p_pa: float) -> float:
    _check_p(p_pa)
    require(p_pa < P_CRIT_PA, "STEAM_ABOVE_CRITICAL", "压力达到或超过临界压力，不存在饱和温度", {"p_pa": p_pa})
    return _call("T", "P", p_pa, "Q", 0)


def psat(t_k: float) -> float:
    _check_t(t_k)
    require(t_k < T_CRIT_K, "STEAM_ABOVE_CRITICAL", "温度达到或超过临界温度，不存在饱和压力", {"t_k": t_k})
    return _call("P", "T", t_k, "Q", 0)


def saturation_at_pressure(p_pa: float) -> dict:
    _check_p(p_pa)
    t = tsat(p_pa)
    return _sat_payload(t, p_pa)


def saturation_at_temperature(t_k: float) -> dict:
    _check_t(t_k)
    p = psat(t_k)
    return _sat_payload(t_k, p)


def saturation_table(by: str, start: float, end: float, step: float, max_rows: int = 500) -> dict:
    """FR-601 饱和水蒸气整表。

    by="temperature" 时 start/end/step 为 K；by="pressure" 时为 Pa。
    """
    require(by in ("temperature", "pressure"), "TABLE_DIRECTION_INVALID",
            "对照方向应为 temperature 或 pressure", {"by": by})
    require(step > 0, "STEP_NONPOSITIVE", "步长必须大于 0", {"step": step})
    require(end > start, "RANGE_INVALID", "终止值必须大于起始值", {"start": start, "end": end})
    n = int(round((end - start) / step, 9)) + 1
    require(n <= max_rows, "TABLE_TOO_LARGE", f"行数 {n} 超过上限 {max_rows}，请增大步长", {"n": n})
    rows = []
    for i in range(n):
        value = start + i * step
        sat = saturation_at_temperature(value) if by == "temperature" else saturation_at_pressure(value)
        rows.append({
            "t_sat_k": sat["t_sat_k"],
            "p_sat_pa": sat["p_sat_pa"],
            "v_f_m3kg": sat["v_f_m3kg"],
            "v_g_m3kg": sat["v_g_m3kg"],
            "h_f_jkg": sat["h_f_jkg"],
            "h_g_jkg": sat["h_g_jkg"],
            "r_jkg": sat["r_jkg"],
            "s_f_jkgk": sat["s_f_jkgk"],
            "s_g_jkgk": sat["s_g_jkgk"],
        })
    return {
        "medium": "steam",
        "by": by,
        "rows": rows,
        "warnings": [],
        "reference": REFERENCE,
        "source": SOURCE,
    }


def _sat_payload(t_k: float, p_pa: float) -> dict:
    hf = _call("H", "T", t_k, "Q", 0)
    hg = _call("H", "T", t_k, "Q", 1)
    vf = 1.0 / _call("D", "T", t_k, "Q", 0)
    vg = 1.0 / _call("D", "T", t_k, "Q", 1)
    warnings = []
    if t_k > T_CRIT_K - 2.0:
        warnings.append("近临界区，物性变化剧烈，精度下降")
    return {
        "medium": "steam",
        "t_sat_k": t_k,
        "p_sat_pa": p_pa,
        "v_f_m3kg": vf,
        "v_g_m3kg": vg,
        "rho_f_kgm3": 1.0 / vf,
        "rho_g_kgm3": 1.0 / vg,
        "h_f_jkg": hf,
        "h_g_jkg": hg,
        "r_jkg": hg - hf,
        "s_f_jkgk": _call("S", "T", t_k, "Q", 0),
        "s_g_jkgk": _call("S", "T", t_k, "Q", 1),
        "warnings": warnings,
        "reference": REFERENCE,
        "source": SOURCE,
    }


def state_pt(p_pa: float, t_k: float) -> dict:
    """给定 P、T 求水/蒸汽状态（用于状态点计算器）。"""
    _check_p(p_pa)
    _check_t(t_k)
    try:
        phase = CP.PhaseSI("P", p_pa, "T", t_k, FLUID)
    except Exception:
        phase = ""
    v = 1.0 / _call("D", "P", p_pa, "T", t_k)
    label = {
        "liquid": "过冷液",
        "gas": "过热汽",
        "supercritical_gas": "超临界流体",
        "supercritical_liquid": "超临界流体",
        "twophase": "两相",
        "critical_point": "临界点",
    }.get(phase, "未知")
    out = {
        "medium": "steam",
        "p_pa": p_pa,
        "t_k": t_k,
        "v_m3kg": v,
        "rho_kgm3": 1.0 / v,
        "h_jkg": _call("H", "P", p_pa, "T", t_k),
        "s_jkgk": _call("S", "P", p_pa, "T", t_k),
        "cp_jkgk": _call("CPMASS", "P", p_pa, "T", t_k),
        "phase": label,
        "reference": REFERENCE,
        "source": SOURCE,
    }
    if p_pa < P_CRIT_PA and abs(t_k - tsat(p_pa)) < 2.0:
        out["warnings"] = ["接近饱和线，请确认相区"]
        out["t_sat_k"] = tsat(p_pa)
    return out


def state_ph(p_pa: float, h_jkg: float) -> dict:
    _check_p(p_pa)
    t = _call("T", "P", p_pa, "H", h_jkg)
    v = 1.0 / _call("D", "P", p_pa, "H", h_jkg)
    ts = tsat(p_pa) if p_pa < P_CRIT_PA else None
    q = None
    if ts is not None:
        hf = _call("H", "P", p_pa, "Q", 0)
        hg = _call("H", "P", p_pa, "Q", 1)
        if hf <= h_jkg <= hg:
            q = (h_jkg - hf) / (hg - hf)
    if q is not None:
        phase = "两相" if 1e-9 < q < 1.0 - 1e-9 else ("饱和液" if q <= 1e-9 else "饱和汽")
    elif ts is None:
        phase = "超临界流体"
    else:
        phase = "过热汽" if t > ts else "过冷液"
    return {
        "medium": "steam",
        "p_pa": p_pa,
        "t_k": t,
        "t_sat_k": ts,
        "x": q,
        "v_m3kg": v,
        "rho_kgm3": 1.0 / v,
        "h_jkg": h_jkg,
        "s_jkgk": _call("S", "P", p_pa, "H", h_jkg),
        "phase": phase,
        "reference": REFERENCE,
        "source": SOURCE,
    }


def state_tx(t_k: float, x: float) -> dict:
    _check_t(t_k)
    require(0.0 <= x <= 1.0, "QUALITY_OUT_OF_RANGE", "干度 x 应在 [0, 1] 内", {"x": x})
    sat = saturation_at_temperature(t_k)
    return {
        "medium": "steam",
        "p_pa": sat["p_sat_pa"],
        "t_k": t_k,
        "t_sat_k": t_k,
        "x": x,
        "v_m3kg": sat["v_f_m3kg"] + x * (sat["v_g_m3kg"] - sat["v_f_m3kg"]),
        "rho_kgm3": 1.0 / (sat["v_f_m3kg"] + x * (sat["v_g_m3kg"] - sat["v_f_m3kg"])),
        "h_jkg": sat["h_f_jkg"] + x * (sat["h_g_jkg"] - sat["h_f_jkg"]),
        "s_jkgk": sat["s_f_jkgk"] + x * (sat["s_g_jkgk"] - sat["s_f_jkgk"]),
        "phase": "两相",
        "reference": REFERENCE,
        "source": SOURCE,
    }