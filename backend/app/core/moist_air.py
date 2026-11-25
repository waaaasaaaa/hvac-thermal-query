"""湿空气物性（FR-301、FR-302）。

ASHRAE 湿空气模型：干空气与水蒸气按理想气体混合；饱和线采用 Hyland-Wexler 公式；
湿球温度由迭代求解（容差 0.01 ℃）。温度内部用 ℃，输出同时给出 K。
"""

from __future__ import annotations

import math

from .errors import DomainError, require

R_DA = 287.042  # J/(kg*K) 干空气
RWV = 1.607858  # R_v / R_da
T_MIN = -60.0
T_MAX = 100.0
SOURCE = "ASHRAE Fundamentals 湿空气模型 + Hyland-Wexler 饱和压力式"
REFERENCE = {"name": "0 ℃ 干空气 / 0 ℃ 饱和水", "description": "湿空气比焓以 0 ℃ 干空气与 0 ℃ 饱和水为基准"}

PARAMS = ("t", "tw", "tdp", "rh", "w", "h", "pv")
PARAM_LABELS = {
    "t": "干球温度 t",
    "tw": "湿球温度 tw",
    "tdp": "露点温度 tdp",
    "rh": "相对湿度 φ",
    "w": "含湿量 d",
    "h": "比焓 h",
    "pv": "水蒸气分压力 pv",
}
# 互不独立的参数对（给定其一，另一个即被确定）
REDUNDANT_PAIRS = {frozenset(("tdp", "w")), frozenset(("tdp", "pv")), frozenset(("w", "pv"))}


def saturation_pressure_pa(t_c: float) -> float:
    """Hyland-Wexler 饱和水蒸气分压力（Pa）。t>0 用水平面，t<=0 用冰面。"""
    require(T_MIN - 40.0 <= t_c <= 200.0, "MOISTAIR_T_OUT_OF_RANGE",
            "温度超出湿空气模型适用范围（-100 ~ 200 ℃）", {"t_c": t_c})
    T = t_c + 273.15
    if t_c >= 0.0:
        ln_p = (
            -5.8002206e3 / T
            + 1.3914993
            - 4.8640239e-2 * T
            + 4.1764768e-5 * T * T
            - 1.4452093e-8 * T * T * T
            + 6.5459673 * math.log(T)
        )
    else:
        ln_p = (
            -5.6745359e3 / T
            + 6.3925247
            - 9.677843e-3 * T
            + 6.2215701e-7 * T * T
            + 2.0747825e-9 * T ** 3
            - 9.484024e-13 * T ** 4
            + 4.1635019 * math.log(T)
        )
    return math.exp(ln_p)


def humidity_ratio_from_pv(pv_pa: float, p_pa: float) -> float:
    require(pv_pa >= 0, "PV_NEGATIVE", "水蒸气分压力不能为负")
    require(pv_pa < p_pa, "PV_ABOVE_PRESSURE", "水蒸气分压力不能大于大气压", {"pv_pa": pv_pa, "p_pa": p_pa})
    return 0.621945 * pv_pa / (p_pa - pv_pa)


def _saturation_humidity_ratio(t_c: float, p_pa: float) -> float:
    """饱和含湿量；当饱和压力接近或超过大气压时按 0.999p 截断，避免除零与负分母。"""
    pv = min(saturation_pressure_pa(t_c), 0.999999 * p_pa)
    return 0.621945 * pv / (p_pa - pv)


def pv_from_humidity_ratio(w: float, p_pa: float) -> float:
    require(w >= 0, "HUMIDITY_RATIO_NEGATIVE", "含湿量不能为负")
    return p_pa * w / (0.621945 + w)


def enthalpy_jkg(t_c: float, w: float) -> float:
    """湿空气比焓（以 0 ℃ 干空气与 0 ℃ 饱和水为基准），J/kg 干空气。"""
    return (1.006 * t_c + w * (2501.0 + 1.86 * t_c)) * 1000.0


def specific_volume(t_c: float, w: float, p_pa: float) -> float:
    """湿空气比容，m³/kg 干空气。"""
    return R_DA * (t_c + 273.15) * (1.0 + RWV * w) / p_pa


def wet_bulb_c(t_c: float, w: float, p_pa: float) -> float:
    """由干球温度与含湿量求湿球温度（ASHRAE 公式，迭代至 0.01 ℃）。"""
    require(0.0 <= w <= 1.0, "HUMIDITY_RATIO_OUT_OF_RANGE", "含湿量超出适用范围", {"w_kgkg": w})
    if w >= _saturation_humidity_ratio(t_c, p_pa):
        return t_c

    def residual(tw: float) -> float:
        ws_tw = _saturation_humidity_ratio(tw, p_pa)
        if tw >= 0.0:
            num = (2501.0 - 2.326 * tw) * ws_tw - 1.006 * (t_c - tw)
            den = 2501.0 + 1.86 * t_c - 4.186 * tw
        else:
            num = (2830.0 - 0.24 * tw) * ws_tw - 1.006 * (t_c - tw)
            den = 2830.0 + 1.86 * t_c - 2.1 * tw
        return num / den - w

    lo, hi = max(T_MIN - 30.0, t_c - 60.0), t_c
    flo, fhi = residual(lo), residual(hi)
    if flo > 0:
        return lo
    if fhi < 0:
        return t_c
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        fm = residual(mid)
        if abs(fm) < 1e-9 or hi - lo < 1e-4:
            return mid
        if fm > 0:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def dew_point_c(w: float, p_pa: float) -> float | None:
    """由含湿量求露点温度（℃）。含湿量为 0 时无定义。"""
    if w <= 0.0:
        return None
    pv = pv_from_humidity_ratio(w, p_pa)
    lo, hi = -100.0, 150.0
    for _ in range(120):
        mid = 0.5 * (lo + hi)
        if saturation_pressure_pa(mid) < pv:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _temperature_from_saturation_pressure(pv_pa: float) -> float:
    require(pv_pa > 0, "PV_NONPOSITIVE", "水蒸气分压力必须大于 0")
    lo, hi = -100.0, 150.0
    for _ in range(120):
        mid = 0.5 * (lo + hi)
        if saturation_pressure_pa(mid) < pv_pa:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _w_from_constraint(t_c: float, key: str, value: float, p_pa: float) -> float:
    """在给定干球温度 t 时，由另一个参数直接求含湿量。"""
    if key == "tdp":
        pv = min(saturation_pressure_pa(value), 0.999999 * p_pa)
        return humidity_ratio_from_pv(pv, p_pa)
    if key == "rh":
        require(0.0 <= value <= 200.0, "RH_OUT_OF_RANGE", "相对湿度应在 0~200% 之间", {"rh_pct": value})
        pv = min(value / 100.0 * saturation_pressure_pa(t_c), 0.999999 * p_pa)
        return humidity_ratio_from_pv(pv, p_pa)
    if key == "w":
        return value
    if key == "pv":
        return humidity_ratio_from_pv(value, p_pa)
    if key == "h":
        h_kj = value / 1000.0
        den = 2501.0 + 1.86 * t_c
        w = (h_kj - 1.006 * t_c) / den
        if w < -1e-9:
            raise DomainError("INPUT_INCONSISTENT", "该焓值与干球温度对应负含湿量，请检查输入")
        return max(w, 0.0)
    if key == "tw":
        require(value <= t_c + 1e-6, "TW_ABOVE_T", "湿球温度不应高于干球温度")
        ws_tw = _saturation_humidity_ratio(value, p_pa)
        if value >= 0.0:
            num = (2501.0 - 2.326 * value) * ws_tw - 1.006 * (t_c - value)
            den = 2501.0 + 1.86 * t_c - 4.186 * value
        else:
            num = (2830.0 - 0.24 * value) * ws_tw - 1.006 * (t_c - value)
            den = 2830.0 + 1.86 * t_c - 2.1 * value
        return max(num / den, 0.0)
    raise DomainError("PARAM_UNKNOWN", f"未知参数：{key}")


def _bisect_t(func, lo: float = T_MIN, hi: float = T_MAX) -> float:
    flo, fhi = func(lo), func(hi)
    if flo * fhi > 0:
        grid = [T_MIN + i * (T_MAX - T_MIN) / 400.0 for i in range(401)]
        vals = [func(x) for x in grid]
        idx = None
        for i in range(len(vals) - 1):
            if vals[i] == 0:
                return grid[i]
            if vals[i] * vals[i + 1] < 0:
                idx = i
                break
        if idx is None:
            raise DomainError("STATE_UNSOLVABLE", "给定参数组合在合理范围内无解，请检查输入", {})
        lo, hi = grid[idx], grid[idx + 1]
        flo, fhi = vals[idx], vals[idx + 1]
    for _ in range(120):
        mid = 0.5 * (lo + hi)
        fm = func(mid)
        if abs(fm) < 1e-10 or hi - lo < 1e-6:
            return mid
        if flo * fm <= 0:
            hi = mid
        else:
            lo, flo = mid, fm
    return 0.5 * (lo + hi)


def _t_from_h_and_w(h_jkg: float, w: float) -> float:
    h_kj = h_jkg / 1000.0
    return (h_kj - 2501.0 * w) / (1.006 + 1.86 * w)


def _solve(t_pair: tuple[str, str], a: float, b: float, p_pa: float) -> dict[str, float]:
    k1, k2 = t_pair
    require(k1 in PARAMS and k2 in PARAMS, "PARAM_UNKNOWN", "未知状态参数")
    require(k1 != k2, "PARAM_DUPLICATE", "请选择两个不同的状态参数")
    require(frozenset((k1, k2)) not in REDUNDANT_PAIRS, "PARAM_REDUNDANT",
            f"{PARAM_LABELS[k1]} 与 {PARAM_LABELS[k2]} 互不独立，请换一个参数",
            {"pair": [k1, k2]})

    vals = {k1: a, k2: b}
    t_c: float | None = None
    w: float | None = None

    if "t" in vals:
        t_c = vals["t"]
        other = k2 if k1 == "t" else k1
        w = _w_from_constraint(t_c, other, vals[other], p_pa)
    elif "w" in vals:
        w = vals["w"]
        other = k2 if k1 == "w" else k1
        if other == "h":
            t_c = _t_from_h_and_w(vals["h"], w)
        elif other == "tw":
            t_c = _bisect_t(lambda tt: wet_bulb_c(tt, w, p_pa) - vals["tw"])
        elif other == "rh":
            def f_rh(tt: float) -> float:
                pv = pv_from_humidity_ratio(w, p_pa)
                return 100.0 * pv / saturation_pressure_pa(tt) - vals["rh"]
            t_c = _bisect_t(f_rh)
        else:
            raise DomainError("PARAM_COMBINATION_UNSUPPORTED", f"含湿量与 {other} 组合暂不支持")
    elif "tdp" in vals:
        w = _w_from_constraint(0.0, "tdp", vals["tdp"], p_pa)
        other = k2 if k1 == "tdp" else k1
        if other == "h":
            t_c = _t_from_h_and_w(vals["h"], w)
        elif other == "rh":
            pv = pv_from_humidity_ratio(w, p_pa)
            t_c = _temperature_from_saturation_pressure(pv / (vals["rh"] / 100.0))
        elif other == "tw":
            t_c = _bisect_t(lambda tt: wet_bulb_c(tt, w, p_pa) - vals["tw"])
        else:
            raise DomainError("PARAM_COMBINATION_UNSUPPORTED", f"露点与 {other} 组合暂不支持")
    elif "h" in vals:
        h = vals["h"]
        other = k2 if k1 == "h" else k1
        if other == "rh":
            def f_h(tt: float) -> float:
                return enthalpy_jkg(tt, _w_from_constraint(tt, "rh", vals["rh"], p_pa)) - h
            t_c = _bisect_t(f_h)
            w = _w_from_constraint(t_c, "rh", vals["rh"], p_pa)
        elif other == "tw":
            def f_tw(tt: float) -> float:
                ww = max((h / 1000.0 - 1.006 * tt) / (2501.0 + 1.86 * tt), 0.0)
                return wet_bulb_c(tt, ww, p_pa) - vals["tw"]
            t_c = _bisect_t(f_tw)
            w = _w_from_constraint(t_c, "h", h, p_pa)
        elif other == "pv":
            w = humidity_ratio_from_pv(vals["pv"], p_pa)
            t_c = _t_from_h_and_w(h, w)
        else:
            raise DomainError("PARAM_COMBINATION_UNSUPPORTED", f"比焓与 {other} 组合暂不支持")
    elif "rh" in vals and "tw" in vals:
        def f_rhtw(tt: float) -> float:
            return wet_bulb_c(tt, _w_from_constraint(tt, "rh", vals["rh"], p_pa), p_pa) - vals["tw"]
        t_c = _bisect_t(f_rhtw)
        w = _w_from_constraint(t_c, "rh", vals["rh"], p_pa)
    elif "rh" in vals and "pv" in vals:
        t_c = _temperature_from_saturation_pressure(vals["pv"] / (vals["rh"] / 100.0))
        w = humidity_ratio_from_pv(vals["pv"], p_pa)
    elif "pv" in vals and "tw" in vals:
        w = humidity_ratio_from_pv(vals["pv"], p_pa)
        t_c = _bisect_t(lambda tt: wet_bulb_c(tt, w, p_pa) - vals["tw"])
    else:
        raise DomainError("PARAM_COMBINATION_UNSUPPORTED", "该参数组合暂不支持，请改用其他组合", {"pair": [k1, k2]})

    assert t_c is not None and w is not None
    require(T_MIN <= t_c <= T_MAX, "STATE_OUT_OF_RANGE",
            f"求解结果 {t_c:.1f} ℃ 超出湿空气适用范围（{T_MIN}~{T_MAX} ℃）", {"t_c": t_c})
    require(w >= 0.0, "HUMIDITY_RATIO_NEGATIVE", "求解得到负含湿量，请检查输入")
    return {"t_c": t_c, "w": w, "p_pa": p_pa}


def state_point(pair: tuple[str, str], a: float, b: float, p_pa: float = 101325.0) -> dict:
    """由任意两个独立参数求湿空气状态点全集。"""
    require(p_pa >= 5000.0, "PRESSURE_OUT_OF_RANGE", "大气压应不低于 5 kPa（按海拔修正时请检查输入）")
    sol = _solve(pair, a, b, p_pa)
    t_c, w = sol["t_c"], sol["w"]

    ps = saturation_pressure_pa(t_c)
    pv = pv_from_humidity_ratio(w, p_pa)
    ws = _saturation_humidity_ratio(t_c, p_pa)
    rh = 100.0 * pv / ps
    h = enthalpy_jkg(t_c, w)
    v = specific_volume(t_c, w, p_pa)
    tw = wet_bulb_c(t_c, w, p_pa)
    tdp = dew_point_c(w, p_pa)

    warnings: list[str] = []
    if rh > 100.0 + 1e-6:
        warnings.append("过饱和（φ > 100%），将结露；相对湿度按过饱和水蒸气计算")
    elif rh > 95.0:
        warnings.append("接近饱和，注意结露风险")

    return {
        "pair": [pair[0], pair[1]],
        "t_k": t_c + 273.15,
        "tw_k": tw + 273.15,
        "tdp_k": None if tdp is None else tdp + 273.15,
        "rh_pct": rh,
        "w_kgkg": w,
        "h_jkg": h,
        "pv_pa": pv,
        "ps_pa": ps,
        "v_m3kg": v,
        "rho_kgm3": (1.0 + w) / v,
        "ws_kgkg": ws,
        "degree_of_saturation_pct": 100.0 * w / ws if ws > 0 else None,
        "phase": "饱和湿空气" if rh >= 99.999 else ("过饱和湿空气" if rh > 100.0 else "未饱和湿空气"),
        "p_pa": p_pa,
        "reference": REFERENCE,
        "warnings": warnings,
        "source": SOURCE,
    }


def reverse_temperature(h_jkg: float, other: str, other_value: float, p_pa: float = 101325.0) -> list[dict]:
    """状态点反查（FR-302）：给定 h 与含湿量或相对湿度，返回全部温度解。"""
    require(other in ("w", "rh", "tdp", "pv"), "PARAM_UNKNOWN", "反查支持与 h 组合的含湿量 / 相对湿度 / 露点 / 分压力")
    solutions: list[dict] = []
    n = 800
    prev_t = T_MIN
    prev_val = None
    for i in range(n + 1):
        tt = T_MIN + (T_MAX - T_MIN) * i / n
        try:
            ww = _w_from_constraint(tt, other, other_value, p_pa)
            val = enthalpy_jkg(tt, ww) - h_jkg
        except DomainError:
            prev_val = None
            prev_t = tt
            continue
        if prev_val is not None and prev_val * val <= 0:
            def f(x: float) -> float:
                return enthalpy_jkg(x, _w_from_constraint(x, other, other_value, p_pa)) - h_jkg
            try:
                tt_sol = _bisect_t(f, prev_t, tt)
                sol = state_point(("t", "h"), tt_sol, h_jkg, p_pa)
                if not any(abs(s["t_k"] - sol["t_k"]) < 0.01 for s in solutions):
                    solutions.append(sol)
            except DomainError:
                pass
        prev_val, prev_t = val, tt
    if not solutions:
        for tt in (T_MIN, T_MAX):
            try:
                if abs(enthalpy_jkg(tt, _w_from_constraint(tt, other, other_value, p_pa)) - h_jkg) < 1e-6:
                    solutions.append(state_point(("t", "h"), tt, h_jkg, p_pa))
            except DomainError:
                pass
    return solutions