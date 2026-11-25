"""流体力学公共计算：空气物性、Colebrook-White 沿程阻力系数、Darcy-Weisbach 比摩阻。

全部 SI 单位：m, m/s, m3/s, Pa, Pa/m, kg/m3, m2/s。
"""

from __future__ import annotations

import math

from .errors import DomainError, require

# 标准空气常数（干空气）
R_DA = 287.05  # J/(kg*K)
MU_0 = 1.716e-5  # Pa*s @ 273.15 K
SUTHERLAND_S = 110.4  # K


def air_properties(t_c: float, p_pa: float = 101325.0) -> dict[str, float]:
    """20 ℃ 附近空气物性。密度按理想气体，粘度按 Sutherland 公式。

    返回 rho (kg/m3), mu (Pa*s), nu (m2/s), cp (J/kg/K), lambda_w (W/m/K), pr。
    """
    T = t_c + 273.15
    require(T > 100.0, "AIR_T_OUT_OF_RANGE", "空气温度超出适用范围（-173 ~ 200 ℃）", {"t_c": t_c})
    mu = MU_0 * (T / 273.15) ** 1.5 * (273.15 + SUTHERLAND_S) / (T + SUTHERLAND_S)
    rho = p_pa / (R_DA * T)
    cp = 1006.0
    k = 0.02424 * (T / 293.15) ** 0.9
    return {
        "t_c": t_c,
        "p_pa": p_pa,
        "rho_kgm3": rho,
        "mu_pas": mu,
        "nu_m2s": mu / rho,
        "cp_jkgk": cp,
        "lambda_wmk": k,
        "pr": cp * mu / k,
    }


def friction_factor(re: float, rel_roughness: float) -> float:
    """沿程阻力系数 λ。

    Re < 2300 用层流 64/Re；否则 Colebrook-White 迭代：
    1/sqrt(λ) = -2 lg[ K/(3.7d) + 2.51/(Re sqrt(λ)) ]
    """
    require(re > 0, "RE_INVALID", "雷诺数必须为正", {"re": re})
    if re < 2300.0:
        return 64.0 / re
    lam = 0.3164 / max(re, 1.0) ** 0.25  # Blasius 初值
    lam = max(lam, 0.005)
    for _ in range(80):
        rhs = -2.0 * math.log10(rel_roughness / 3.7 + 2.51 / (re * math.sqrt(lam)))
        new = 1.0 / (rhs * rhs)
        new = 0.5 * new + 0.5 * lam
        if abs(new - lam) < 1e-12:
            lam = new
            break
        lam = new
    return lam


def darcy_weisbach(q_m3s: float, d_m: float, rho: float, nu: float, roughness_m: float) -> dict[str, float]:
    """由流量与管径算流速、Re、λ、比摩阻 Rm（Pa/m）。"""
    require(q_m3s > 0, "FLOW_NONPOSITIVE", "体积流量必须大于 0", {"q_m3s": q_m3s})
    require(d_m > 0, "DIAMETER_NONPOSITIVE", "管径必须大于 0", {"d_m": d_m})
    area = math.pi * d_m * d_m / 4.0
    v = q_m3s / area
    re = v * d_m / nu
    lam = friction_factor(re, roughness_m / d_m)
    rm = lam / d_m * rho * v * v / 2.0
    return {
        "v_mps": v,
        "re": re,
        "lambda": lam,
        "rm_pam": rm,
        "area_m2": area,
    }


def velocity_from_flow(q_m3s: float, d_m: float) -> float:
    require(q_m3s > 0, "FLOW_NONPOSITIVE", "体积流量必须大于 0", {"q_m3s": q_m3s})
    require(d_m > 0, "DIAMETER_NONPOSITIVE", "管径必须大于 0", {"d_m": d_m})
    return q_m3s / (math.pi * d_m * d_m / 4.0)


def solve_diameter_for_rm(
    q_m3s: float, rm_target: float, rho: float, nu: float, roughness_m: float,
    d_min: float = 0.02, d_max: float = 5.0,
) -> float:
    """由流量与目标比摩阻反解管径（Rm 随 d 单调下降，用二分法）。"""
    require(q_m3s > 0, "FLOW_NONPOSITIVE", "体积流量必须大于 0", {"q_m3s": q_m3s})
    require(rm_target > 0, "RM_NONPOSITIVE", "比摩阻必须大于 0", {"rm_pam": rm_target})

    def rm_at(d: float) -> float:
        return darcy_weisbach(q_m3s, d, rho, nu, roughness_m)["rm_pam"]

    lo, hi = d_min, d_max
    if rm_at(lo) < rm_target:
        raise DomainError(
            "RM_TOO_LARGE",
            "目标比摩阻超出可解范围：即使最小管径也达不到该比摩阻，请增大比摩阻目标或减小流量",
            {"rm_pam": rm_target, "d_min_m": d_min, "rm_at_dmin": rm_at(lo)},
        )
    if rm_at(hi) > rm_target:
        raise DomainError(
            "RM_TOO_SMALL",
            "目标比摩阻超出可解范围：即使最大管径也达不到该比摩阻，请减小比摩阻目标或增大流量",
            {"rm_pam": rm_target, "d_max_m": d_max, "rm_at_dmax": rm_at(hi)},
        )
    for _ in range(120):
        mid = 0.5 * (lo + hi)
        if rm_at(mid) > rm_target:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-7:
            break
    return 0.5 * (lo + hi)