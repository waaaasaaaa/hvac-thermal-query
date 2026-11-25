"""制冷剂物性（FR-201 ~ FR-204）：CoolProp 实时计算，不读取预生成物性表。

焓、熵基准：默认 IIR（0 ℃ 饱和液 h = 200 kJ/kg、s = 1 kJ/(kg·K)）。
切换基准时按常数平移 h、s（CoolProp 的基准切换等价于整体平移），并随响应返回基准说明。
"""

from __future__ import annotations

import threading

import CoolProp.CoolProp as CP

from . import dataset
from .errors import DomainError, require

SOURCE = "CoolProp 8.1.0（Helmholtz 型多参数状态方程，数据源 REFPROP/ASHRAE）"
DEFAULT_REFERENCE = "IIR"
REFERENCES = {
    "IIR": "IIR：0 ℃ 饱和液 h = 200 kJ/kg、s = 1 kJ/(kg·K)",
    "ASHRAE": "ASHRAE：-40 ℃ 饱和液 h = 0、s = 0",
    "NBP": "NBP：正常沸点饱和液 h = 0、s = 0",
    "DEFAULT": "物性库默认基准（CoolProp 内置）",
}

_lock = threading.Lock()
_shift_cache: dict[tuple[str, str], tuple[float, float]] = {}


def fluids() -> tuple[dict, ...]:
    return dataset.refrigerants()


def _check_fluid(fluid: str) -> dict:
    for row in fluids():
        if row["fluid"] == fluid:
            return row
    raise DomainError(
        "FLUID_UNKNOWN",
        f"不支持的工质：{fluid}",
        {"allowed": [r["fluid"] for r in fluids()]},
    )


def fluid_info(fluid: str) -> dict:
    _check_fluid(fluid)
    try:
        return {
            "fluid": fluid,
            "t_critical_k": float(CP.PropsSI("Tcrit", fluid)),
            "p_critical_pa": float(CP.PropsSI("Pcrit", fluid)),
            "t_min_k": float(CP.PropsSI("Tmin", fluid)),
            "t_triple_k": float(CP.PropsSI("Ttriple", fluid)),
            "p_triple_pa": float(CP.PropsSI("ptriple", fluid)),
            "molar_mass_kgmol": float(CP.PropsSI("M", fluid)),
        }
    except Exception as exc:
        raise DomainError("FLUID_INFO_FAILED", f"读取工质 {fluid} 基础信息失败", {"error": str(exc)}) from exc


def _shift(fluid: str, reference: str) -> tuple[float, float]:
    """返回相对 IIR 基准的 (Δh, Δs)。"""
    require(reference in REFERENCES, "REFERENCE_UNKNOWN", f"未知焓基准：{reference}",
            {"allowed": list(REFERENCES)})
    if reference == "IIR":
        return 0.0, 0.0
    key = (fluid, reference)
    with _lock:
        if key in _shift_cache:
            return _shift_cache[key]
        try:
            CP.set_reference_state(fluid, "IIR")
            h0 = CP.PropsSI("H", "T", 300.0, "P", 1e6, fluid)
            s0 = CP.PropsSI("S", "T", 300.0, "P", 1e6, fluid)
            CP.set_reference_state(fluid, reference)
            h1 = CP.PropsSI("H", "T", 300.0, "P", 1e6, fluid)
            s1 = CP.PropsSI("S", "T", 300.0, "P", 1e6, fluid)
            shift = (float(h1 - h0), float(s1 - s0))
        except Exception:
            shift = (0.0, 0.0)
        finally:
            try:
                CP.set_reference_state(fluid, "IIR")
            except Exception:
                pass
        _shift_cache[key] = shift
    return shift


def _call(fluid: str, output: str, k1: str, v1: float, k2: str, v2: float) -> float:
    try:
        return float(CP.PropsSI(output, k1, v1, k2, v2, fluid))
    except Exception as exc:
        raise DomainError(
            "PROPERTY_CALC_FAILED",
            f"物性计算失败（{fluid} {k1}={v1:g} {k2}={v2:g}）：超出状态方程适用域",
            {"fluid": fluid, "error": str(exc), "inputs": {k1: v1, k2: v2}},
        ) from exc


def _phase_name(fluid: str, k1: str, v1: float, k2: str, v2: float) -> str:
    try:
        phase = CP.PhaseSI(k1, v1, k2, v2, fluid)
    except Exception:
        phase = ""
    mapping = {
        "liquid": "过冷液",
        "gas": "过热汽",
        "supercritical_gas": "超临界气体",
        "supercritical_liquid": "超临界液体",
        "twophase": "两相",
        "critical_point": "临界点",
        "unknown": "未知",
    }
    return mapping.get(phase, phase or "未知")


def _domain(fluid: str) -> tuple[float, float, float, float]:
    Tc = float(CP.PropsSI("Tcrit", fluid))
    Tmin = float(CP.PropsSI("Tmin", fluid))
    Pc = float(CP.PropsSI("Pcrit", fluid))
    Pmin = float(CP.PropsSI("P", "T", Tmin + 0.01, "Q", 0, fluid))
    return Tmin, Tc, Pmin, Pc


def _check_t(fluid: str, t_k: float) -> None:
    Tmin, Tc, _, _ = _domain(fluid)
    require(t_k >= Tmin, "T_BELOW_TRIPLE",
            f"温度低于 {fluid} 适用下限（{Tmin - 273.15:.1f} ℃ / {Tmin:.2f} K）", {"t_k": t_k, "t_min_k": Tmin})
    require(t_k < Tc, "T_ABOVE_CRITICAL",
            f"温度达到或超过临界温度（{Tc - 273.15:.2f} ℃），不存在饱和线，请按超临界状态处理",
            {"t_k": t_k, "t_critical_k": Tc})


def _check_p(fluid: str, p_pa: float) -> None:
    _, _, Pmin, Pc = _domain(fluid)
    require(p_pa >= Pmin * 0.999, "P_BELOW_MIN",
            f"压力低于 {fluid} 三相点附近压力（{Pmin / 1000:.3f} kPa）", {"p_pa": p_pa, "p_min_pa": Pmin})
    require(p_pa < Pc, "P_ABOVE_CRITICAL",
            f"压力达到或超过临界压力（{Pc / 1e6:.3f} MPa），不存在汽液两相区",
            {"p_pa": p_pa, "p_critical_pa": Pc})


def _near_critical(fluid: str, t_k: float) -> list[str]:
    Tc = float(CP.PropsSI("Tcrit", fluid))
    if Tc - t_k <= 2.0:
        return ["近临界区（距临界温度 2 K 内），物性变化剧烈，精度下降"]
    return []


def _sat_payload(fluid: str, reference: str, t_bubble_k: float, t_dew_k: float,
                 p_bubble_pa: float, p_dew_pa: float) -> dict:
    dh, ds = _shift(fluid, reference)
    hf = _call(fluid, "H", "T", t_bubble_k, "Q", 0) + dh
    hg = _call(fluid, "H", "T", t_dew_k, "Q", 1) + dh
    sf = _call(fluid, "S", "T", t_bubble_k, "Q", 0) + ds
    sg = _call(fluid, "S", "T", t_dew_k, "Q", 1) + ds
    rhof = _call(fluid, "D", "T", t_bubble_k, "Q", 0)
    rhog = _call(fluid, "D", "T", t_dew_k, "Q", 1)
    warnings = []
    if min(t_bubble_k, t_dew_k) > CP.PropsSI("Tcrit", fluid) - 2.0:
        warnings += _near_critical(fluid, min(t_bubble_k, t_dew_k))
    if abs(t_dew_k - t_bubble_k) > 0.5:
        warnings.append("混合物存在温度滑移，泡点与露点不同，请按用途选取")
    return {
        "fluid": fluid,
        "t_bubble_k": t_bubble_k,
        "t_dew_k": t_dew_k,
        "p_bubble_pa": p_bubble_pa,
        "p_dew_pa": p_dew_pa,
        "temperature_glide_k": t_dew_k - t_bubble_k,
        "rho_f_kgm3": rhof,
        "rho_g_kgm3": rhog,
        "v_f_m3kg": 1.0 / rhof,
        "v_g_m3kg": 1.0 / rhog,
        "h_f_jkg": hf,
        "h_g_jkg": hg,
        "s_f_jkgk": sf,
        "s_g_jkgk": sg,
        "latent_heat_jkg": hg - hf,
        "reference": {"name": reference, "description": REFERENCES[reference]},
        "warnings": warnings,
        "source": SOURCE,
    }


def saturation_at_pressure(fluid: str, p_pa: float, reference: str = DEFAULT_REFERENCE) -> dict:
    _check_fluid(fluid)
    _check_p(fluid, p_pa)
    try:
        tb = float(CP.PropsSI("T", "P", p_pa, "Q", 0, fluid))
        td = float(CP.PropsSI("T", "P", p_pa, "Q", 1, fluid))
    except Exception as exc:
        raise DomainError("SATURATION_FAILED", f"{fluid} 在 {p_pa / 1000:.3f} kPa 下饱和参数求解失败",
                          {"error": str(exc)}) from exc
    return _sat_payload(fluid, reference, tb, td, p_pa, p_pa)


def saturation_at_temperature(fluid: str, t_k: float, reference: str = DEFAULT_REFERENCE) -> dict:
    _check_fluid(fluid)
    _check_t(fluid, t_k)
    try:
        pb = float(CP.PropsSI("P", "T", t_k, "Q", 0, fluid))
        pd = float(CP.PropsSI("P", "T", t_k, "Q", 1, fluid))
    except Exception as exc:
        raise DomainError("SATURATION_FAILED", f"{fluid} 在 {t_k - 273.15:.2f} ℃ 下饱和参数求解失败",
                          {"error": str(exc)}) from exc
    return _sat_payload(fluid, reference, t_k, t_k, pb, pd)


def superheated(fluid: str, p_pa: float, t_k: float, reference: str = DEFAULT_REFERENCE) -> dict:
    _check_fluid(fluid)
    _check_p(fluid, p_pa)
    tsat = float(CP.PropsSI("T", "P", p_pa, "Q", 0, fluid))
    if t_k <= tsat:
        raise DomainError(
            "SUPERHEAT_BELOW_SAT",
            f"给定温度 {t_k - 273.15:.2f} ℃ 不高于该压力下的饱和温度 {tsat - 273.15:.2f} ℃，"
            "请改用饱和表或两相区计算",
            {"t_k": t_k, "t_sat_k": tsat, "p_pa": p_pa},
        )
    dh, ds = _shift(fluid, reference)
    v = 1.0 / _call(fluid, "D", "P", p_pa, "T", t_k)
    return {
        "fluid": fluid,
        "t_k": t_k,
        "p_pa": p_pa,
        "t_sat_k": tsat,
        "superheat_k": t_k - tsat,
        "v_m3kg": v,
        "rho_kgm3": 1.0 / v,
        "h_jkg": _call(fluid, "H", "P", p_pa, "T", t_k) + dh,
        "s_jkgk": _call(fluid, "S", "P", p_pa, "T", t_k) + ds,
        "cp_jkgk": _call(fluid, "CPMASS", "P", p_pa, "T", t_k),
        "cv_jkgk": _call(fluid, "CVMASS", "P", p_pa, "T", t_k),
        "phase": _phase_name(fluid, "P", p_pa, "T", t_k),
        "reference": {"name": reference, "description": REFERENCES[reference]},
        "warnings": _near_critical(fluid, t_k),
        "source": SOURCE,
    }


def two_phase(fluid: str, p_pa: float | None = None, t_k: float | None = None,
              h_jkg: float | None = None, x: float | None = None,
              reference: str = DEFAULT_REFERENCE) -> dict:
    """两相区：支持 (P,h)、(P,x)、(T,x)。"""
    _check_fluid(fluid)
    require((p_pa is not None) or (t_k is not None), "INPUT_REQUIRED", "请给定压力或温度")
    if p_pa is not None:
        _check_p(fluid, p_pa)
        tb = float(CP.PropsSI("T", "P", p_pa, "Q", 0, fluid))
        td = float(CP.PropsSI("T", "P", p_pa, "Q", 1, fluid))
    else:
        _check_t(fluid, t_k)
        tb = td = t_k
        p_pa = float(CP.PropsSI("P", "T", t_k, "Q", 0, fluid))
    sat = _sat_payload(fluid, reference, tb, td, p_pa, p_pa)
    if x is not None:
        require(0.0 <= x <= 1.0, "QUALITY_OUT_OF_RANGE", "干度 x 应在 [0, 1] 内", {"x": x})
        quality = x
    elif h_jkg is not None:
        hf, hg = sat["h_f_jkg"], sat["h_g_jkg"]
        quality = (h_jkg - hf) / (hg - hf)
        if quality < -1e-9 or quality > 1.0 + 1e-9:
            raise DomainError(
                "PHASE_MISMATCH",
                f"给定焓值超出两相区（x = {quality:.3f}），请改用过热或过冷计算",
                {"x": quality, "h_f_jkg": hf, "h_g_jkg": hg},
            )
        quality = min(max(quality, 0.0), 1.0)
    else:
        raise DomainError("INPUT_REQUIRED", "两相区需给定干度 x 或焓 h")

    v = sat["v_f_m3kg"] + quality * (sat["v_g_m3kg"] - sat["v_f_m3kg"])
    rhof, rhog = sat["rho_f_kgm3"], sat["rho_g_kgm3"]
    rho = 1.0 / (quality / rhog + (1.0 - quality) / rhof)
    warnings = list(sat["warnings"])
    if quality < 1e-6:
        warnings.append("接近饱和液（x≈0），相区判断可能抖动")
    if quality > 1.0 - 1e-6:
        warnings.append("接近饱和汽（x≈1），相区判断可能抖动")
    return {
        "fluid": fluid,
        "p_pa": p_pa,
        "t_bubble_k": tb,
        "t_dew_k": td,
        "t_k": tb + quality * (td - tb),
        "x": quality,
        "v_m3kg": v,
        "rho_kgm3": rho,
        "h_jkg": sat["h_f_jkg"] + quality * (sat["h_g_jkg"] - sat["h_f_jkg"]),
        "s_jkgk": sat["s_f_jkgk"] + quality * (sat["s_g_jkgk"] - sat["s_f_jkgk"]),
        "sat": sat,
        "reference": {"name": reference, "description": REFERENCES[reference]},
        "warnings": warnings,
        "source": SOURCE,
    }


def pt_table(fluid: str, by: str, start: float, end: float, step: float,
             reference: str = DEFAULT_REFERENCE, max_rows: int = 500) -> dict:
    """FR-204 饱和 P-T 对照表。

    by="temperature" 时 start/end/step 为 K；by="pressure" 时为 Pa。
    """
    _check_fluid(fluid)
    require(by in ("temperature", "pressure"), "TABLE_DIRECTION_INVALID", "对照方向应为 temperature 或 pressure")
    require(step > 0, "STEP_NONPOSITIVE", "步长必须大于 0")
    require(end > start, "RANGE_INVALID", "终止值必须大于起始值")
    n = int(round((end - start) / step, 9)) + 1
    require(n <= max_rows, "TABLE_TOO_LARGE", f"行数 {n} 超过上限 {max_rows}，请增大步长", {"n": n})
    rows = []
    for i in range(n):
        value = start + i * step
        if by == "temperature":
            _check_t(fluid, value)
            sat = saturation_at_temperature(fluid, value, reference)
            rows.append({
                "t_bubble_k": sat["t_bubble_k"],
                "t_dew_k": sat["t_dew_k"],
                "p_bubble_pa": sat["p_bubble_pa"],
                "p_dew_pa": sat["p_dew_pa"],
                "p_pa": sat["p_bubble_pa"],
            })
        else:
            _check_p(fluid, value)
            sat = saturation_at_pressure(fluid, value, reference)
            rows.append({
                "t_bubble_k": sat["t_bubble_k"],
                "t_dew_k": sat["t_dew_k"],
                "p_bubble_pa": value,
                "p_dew_pa": value,
                "p_pa": value,
            })
    return {
        "fluid": fluid,
        "by": by,
        "step": step,
        "rows": rows,
        "reference": {"name": reference, "description": REFERENCES[reference]},
        "source": SOURCE,
    }