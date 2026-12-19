"""干空气物性（状态点计算器介质 air，FR-101）。

干空气按物性库 `Air`（R729）实时计算：热力性质为 Lemmon 等的 Helmholtz 型状态方程（与 REFPROP 同源），
黏度、导热系数为 Lemmon & Jacobsen 输运关联式；不读预生成物性表。
风管与局部阻力所用的 `fluid.air_properties`（理想气体 + Sutherland，首屏用，不依赖物性库）口径不变，
两者在常温常压下密度偏差 < 0.1%。

比焓、比熵基准：0 ℃（273.15 K）、101325 Pa 的干空气 h = 0、s = 0，与湿空气模块“0 ℃ 干空气”的焓基准
一致。物性库内置基准与本基准只差常数，按 `_reference_shift` 平移，不改动物性库的全局基准状态。

适用域（硬限制，不外推）：温度取临界温度 ~ 状态方程上限，压力取 5 kPa ~ 状态方程上限。
温度低于临界温度时空气进入液空两相区（物性库的伪纯物质模型不支持，也不属于暖通工况）；物性库对
超过状态方程上限的温度、压力会静默外推，因此上下限由本模块显式拦截。
温度高于 1300 K 时参考表计入 NOₓ 生成、解离等组分变化，定组分模型偏差明显增大，给出提示而不拦截。
"""

from __future__ import annotations

from functools import lru_cache

from .coolprop_rt import CP
from .errors import DomainError, require

FLUID = "Air"
SOURCE = "CoolProp 8.1.0（干空气 Helmholtz 型状态方程，输运物性 Lemmon & Jacobsen 关联式）"
REFERENCE = {
    "name": "0 ℃ 干空气（101325 Pa）",
    "description": "干空气比焓、比熵以 0 ℃（273.15 K）、101325 Pa 为零点，与湿空气模块的干空气焓基准一致",
}
T_REF_K = 273.15
P_REF_PA = 101325.0
P_MIN_PA = 5000.0  # 与湿空气模块的大气压下限一致，拦截单位用错（Pa 当成 kPa）之类的输入
T_HIGH_WARN_K = 1300.0  # 参考表显示自 1400 K 起定组分模型的 cp、导热系数偏差明显增大（docs/校验报告.md 3.2）

# 物性库相区名 → 面向暖通的中文：温度高于临界温度的干空气就是通常意义的“气体”
_PHASE_LABELS = {
    "gas": "气体",
    "supercritical_gas": "气体",
    "supercritical": "超临界流体",
    "supercritical_liquid": "超临界流体",
}


def _call(output: str, k1: str, v1: float, k2: str, v2: float) -> float:
    try:
        return float(CP.PropsSI(output, k1, v1, k2, v2, FLUID))
    except Exception as exc:
        raise DomainError(
            "AIR_CALC_FAILED",
            f"干空气物性计算失败（{k1}={v1:g} {k2}={v2:g}）：状态超出状态方程适用域",
            {"inputs": {k1: v1, k2: v2}, "error": str(exc)},
        ) from exc


@lru_cache(maxsize=1)
def _domain() -> tuple[float, float, float, float]:
    """(温度下限 = 临界温度, 温度上限, 临界压力, 压力上限)，取物性库对干空气声明的适用域。"""
    try:
        return (
            float(CP.PropsSI("Tcrit", FLUID)),
            float(CP.PropsSI("Tmax", FLUID)),
            float(CP.PropsSI("Pcrit", FLUID)),
            float(CP.PropsSI("pmax", FLUID)),
        )
    except Exception as exc:
        raise DomainError("AIR_CALC_FAILED", "读取干空气适用域失败：物性库未就绪或不可用",
                          {"error": str(exc)}) from exc


@lru_cache(maxsize=1)
def _reference_shift() -> tuple[float, float]:
    """物性库基准 → 本模块基准的平移量 (Δh, Δs)：h = h_库 − Δh，s = s_库 − Δs。"""
    return (
        _call("H", "T", T_REF_K, "P", P_REF_PA),
        _call("S", "T", T_REF_K, "P", P_REF_PA),
    )


def _check_t(t_k: float) -> None:
    t_min, t_max, _, _ = _domain()
    require(t_k >= t_min, "AIR_T_BELOW_CRITICAL",
            f"温度低于干空气临界温度（{t_min - 273.15:.2f} ℃）：更低温度下空气呈液空两相态，"
            "超出本工具适用范围", {"t_k": t_k, "t_critical_k": t_min})
    require(t_k <= t_max, "AIR_T_OUT_OF_RANGE",
            f"温度超出干空气状态方程适用上限（{t_max:g} K / {t_max - 273.15:.0f} ℃）",
            {"t_k": t_k, "t_max_k": t_max})


def _check_p(p_pa: float) -> None:
    _, _, _, p_max = _domain()
    require(P_MIN_PA <= p_pa <= p_max, "AIR_P_OUT_OF_RANGE",
            f"压力超出干空气适用范围（{P_MIN_PA / 1000:g} kPa ~ {p_max / 1e6:g} MPa）",
            {"p_pa": p_pa, "p_min_pa": P_MIN_PA, "p_max_pa": p_max})


def _check_solved_t(t_k: float) -> float:
    """由比焓 / 比熵反解出的温度：落在适用域外说明给定值对应的是液空或超出方程范围。

    反解结果在边界上可能差一个浮点舍入（约 1e-7 K），留出容差并夹回适用域后返回。
    """
    t_min, t_max, _, _ = _domain()
    eps = 1e-4
    require(t_min - eps <= t_k <= t_max + eps, "STATE_OUT_OF_RANGE",
            f"该参数值对应的干空气温度 {t_k:.2f} K 超出适用范围（{t_min:.2f} ~ {t_max:g} K），请检查输入",
            {"t_k": t_k, "t_min_k": t_min, "t_max_k": t_max})
    return min(max(t_k, t_min), t_max)


def _payload(p_pa: float, t_k: float) -> dict:
    dh, ds = _reference_shift()
    t_min, _, p_crit, _ = _domain()
    rho = _call("D", "P", p_pa, "T", t_k)
    cp = _call("CPMASS", "P", p_pa, "T", t_k)
    cv = _call("CVMASS", "P", p_pa, "T", t_k)
    mu = _call("V", "P", p_pa, "T", t_k)
    lam = _call("L", "P", p_pa, "T", t_k)
    try:
        phase = CP.PhaseSI("P", p_pa, "T", t_k, FLUID)
    except Exception:
        phase = ""

    warnings: list[str] = []
    if p_pa >= p_crit:
        warnings.append(f"压力不低于干空气临界压力（{p_crit / 1e6:.3f} MPa），干空气呈超临界密集状态，"
                        "超出暖通常用工况，请确认压力单位与数值")
    if p_pa >= 0.5 * p_crit and t_k <= t_min + 2.0:
        warnings.append("近临界区，物性变化剧烈，精度下降")
    if t_k > T_HIGH_WARN_K:
        warnings.append(f"温度高于 {T_HIGH_WARN_K:g} K：高温下空气发生 NOₓ 生成、解离等组分变化，"
                        "定组分干空气模型的比热、比焓、比熵与导热系数偏差明显增大，结果仅供参考")
    return {
        "medium": "air",
        "p_pa": p_pa,
        "t_k": t_k,
        "v_m3kg": 1.0 / rho,
        "rho_kgm3": rho,
        "h_jkg": _call("H", "P", p_pa, "T", t_k) - dh,
        "s_jkgk": _call("S", "P", p_pa, "T", t_k) - ds,
        "cp_jkgk": cp,
        "cv_jkgk": cv,
        "gamma": cp / cv,
        "mu_pas": mu,
        "nu_m2s": mu / rho,
        "lambda_wmk": lam,
        "pr": cp * mu / lam,
        "phase": _PHASE_LABELS.get(phase, "未知"),
        "reference": REFERENCE,
        "warnings": warnings,
        "source": SOURCE,
    }


def state_pt(p_pa: float, t_k: float) -> dict:
    """给定压力 P（Pa）、温度 T（K）求干空气状态点。"""
    _check_p(p_pa)
    _check_t(t_k)
    return _payload(p_pa, t_k)


def state_ph(p_pa: float, h_jkg: float) -> dict:
    """给定压力 P（Pa）、比焓 h（J/kg，本模块基准）求干空气状态点。"""
    _check_p(p_pa)
    dh, _ = _reference_shift()
    t_k = _check_solved_t(_call("T", "P", p_pa, "H", h_jkg + dh))
    return _payload(p_pa, t_k)


def state_ps(p_pa: float, s_jkgk: float) -> dict:
    """给定压力 P（Pa）、比熵 s（J/(kg·K)，本模块基准）求干空气状态点。"""
    _check_p(p_pa)
    _, ds = _reference_shift()
    t_k = _check_solved_t(_call("T", "P", p_pa, "S", s_jkgk + ds))
    return _payload(p_pa, t_k)
