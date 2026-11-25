"""水系统（FR-502、FR-503）：水物性、冷热量—流量—温差、水管选型与比摩阻。"""

from __future__ import annotations

import math

import CoolProp.CoolProp as CP

from . import dataset
from .errors import DomainError, require
from .fluid import darcy_weisbach, solve_diameter_for_rm

SOURCE_WATER = "IAPWS-IF97 水物性；Darcy-Weisbach + Colebrook-White"
USAGE_CATEGORY = {"chilled": "冷冻水", "cooled": "冷却水", "hot": "热水"}
DEFAULT_T_MEAN = {"chilled": 9.5, "cooled": 34.5, "hot": 55.0}


def water_properties(t_c: float, p_pa: float = 101325.0) -> dict:
    require(0.0 <= t_c <= 150.0, "WATER_T_OUT_OF_RANGE", "水温应在 0 ~ 150 ℃ 之间（本工具水物性范围）", {"t_c": t_c})
    t_k = t_c + 273.15
    try:
        rho = float(CP.PropsSI("D", "T", t_k, "P", p_pa, "IF97::Water"))
        cp = float(CP.PropsSI("CPMASS", "T", t_k, "P", p_pa, "IF97::Water"))
        mu = float(CP.PropsSI("VISCOSITY", "T", t_k, "P", p_pa, "IF97::Water"))
        k = float(CP.PropsSI("CONDUCTIVITY", "T", t_k, "P", p_pa, "IF97::Water"))
        pr = float(CP.PropsSI("PRANDTL", "T", t_k, "P", p_pa, "IF97::Water"))
    except Exception as exc:
        raise DomainError("WATER_PROPERTY_FAILED", "水物性计算失败", {"t_c": t_c, "error": str(exc)}) from exc
    return {
        "t_k": t_k,
        "p_pa": p_pa,
        "rho_kgm3": rho,
        "cp_jkgk": cp,
        "mu_pas": mu,
        "nu_m2s": mu / rho,
        "lambda_wmk": k,
        "pr": pr,
        "v_m3kg": 1.0 / rho,
        "source": SOURCE_WATER,
    }


def heat_flow_conversion(
    q_kw: float | None = None,
    g_m3h: float | None = None,
    dt_k: float | None = None,
    t_mean_c: float | None = None,
    usage: str = "chilled",
) -> dict:
    """FR-502：Q（kW）、G（m³/h）、Δt（K）任意两个求第三个。"""
    require(usage in USAGE_CATEGORY, "USAGE_INVALID", "用途应为 chilled / cooled / hot")
    given = [x is not None for x in (q_kw, g_m3h, dt_k)]
    require(sum(given) == 2, "INPUT_PAIR_REQUIRED", "请在冷热量 Q、流量 G、温差 Δt 中给定任意两个")
    for name, val in (("q_kw", q_kw), ("g_m3h", g_m3h), ("dt_k", dt_k)):
        if val is not None:
            require(val > 0, "NONPOSITIVE_INPUT", f"{name} 必须大于 0", {name: val})

    t_mean = DEFAULT_T_MEAN[usage] if t_mean_c is None else t_mean_c
    wp = water_properties(t_mean)
    rho, cp = wp["rho_kgm3"], wp["cp_jkgk"]

    if q_kw is not None and g_m3h is not None:
        dt_k = q_kw * 3.6e6 / (rho * cp * g_m3h)
    elif q_kw is not None and dt_k is not None:
        g_m3h = q_kw * 3.6e6 / (rho * cp * dt_k)
    else:  # g 与 dt
        q_kw = rho * cp * g_m3h * dt_k / 3.6e6

    q_approx = 1.163 * g_m3h * dt_k
    return {
        "usage": usage,
        "q_kw": q_kw,
        "g_m3h": g_m3h,
        "g_m3s": g_m3h / 3600.0,
        "mass_flow_kgh": g_m3h * rho,
        "dt_k": dt_k,
        "t_mean_c": t_mean,
        "t_mean_k": t_mean + 273.15,
        "water": wp,
        "q_approx_kw": q_approx,
        "approx_error_pct": 100.0 * (q_approx - q_kw) / q_kw,
        "formula": "Q = ρ·cp·G·Δt / 3600（工程近似 Q ≈ 1.163·G·Δt）",
        "source": SOURCE_WATER,
    }


def _pipe_material(material: str) -> str:
    materials = {row["material"] for row in dataset.pipe_specs()}
    if material not in materials:
        raise DomainError("PIPE_MATERIAL_UNKNOWN", f"未知管材：{material}", {"allowed": sorted(materials)})
    return material


def size_pipe(
    q_m3s: float,
    material: str = "焊接钢管",
    v_mps: float | None = None,
    rm_pam: float | None = None,
    usage: str = "chilled",
    snap: str = "up",
    t_c: float | None = None,
) -> dict:
    """FR-503：按流速或比摩阻选管径（按管材标准系列吸附）。"""
    require(q_m3s > 0, "FLOW_NONPOSITIVE", "流量必须大于 0")
    require((v_mps is None) != (rm_pam is None), "INPUT_PAIR_REQUIRED", "请给定流速或比摩阻中的恰好一个")
    require(usage in USAGE_CATEGORY, "USAGE_INVALID", "用途应为 chilled / cooled / hot")
    require(snap in ("up", "down", "nearest"), "SNAP_INVALID", "吸附方式应为 up / down / nearest")
    material = _pipe_material(material)

    t_mean = DEFAULT_T_MEAN[usage] if t_c is None else t_c
    wp = water_properties(t_mean)
    rho, nu = wp["rho_kgm3"], wp["nu_m2s"]
    specs = [s for s in dataset.pipe_specs() if s["material"] == material]
    specs.sort(key=lambda s: s["id_mm"])
    rough = specs[0]["roughness_mm"] / 1000.0
    ids = [s["id_mm"] / 1000.0 for s in specs]

    if v_mps is not None:
        require(v_mps > 0, "VELOCITY_NONPOSITIVE", "流速必须大于 0")
        target_d = math.sqrt(4.0 * q_m3s / (math.pi * v_mps))
    else:
        require(rm_pam > 0, "RM_NONPOSITIVE", "比摩阻必须大于 0")
        target_d = solve_diameter_for_rm(q_m3s, rm_pam, rho, nu, rough)

    lo = [i for i, d in enumerate(ids) if d <= target_d]
    hi = [i for i, d in enumerate(ids) if d >= target_d]
    if snap == "up":
        if not hi:
            raise DomainError("PIPE_SIZE_TOO_LARGE", "所需管径超出系列上限，请增大流速或减小流量")
        idx = hi[0]
    elif snap == "down":
        if not lo:
            raise DomainError("PIPE_SIZE_TOO_SMALL", "所需管径小于系列下限，请减小流速或增大流量")
        idx = lo[-1]
    else:
        idx = min(range(len(ids)), key=lambda i: abs(ids[i] - target_d))

    def entry(i: int) -> dict:
        s = specs[i]
        res = darcy_weisbach(q_m3s, s["id_mm"] / 1000.0, rho, nu, rough)
        return {
            "material": s["material"],
            "label": s["label"],
            "dn": s["dn"],
            "id_m": s["id_mm"] / 1000.0,
            "od_mm": s["od_mm"],
            "wall_mm": s["wall_mm"],
            "v_mps": res["v_mps"],
            "rm_pam": res["rm_pam"],
            "re": res["re"],
            "lambda": res["lambda"],
        }

    selected = entry(idx)
    candidates = [entry(i) for i in range(max(0, idx - 1), min(len(specs), idx + 2))]

    label = USAGE_CATEGORY[usage]
    rec = next((r for r in dataset.recommended_velocity() if r["label"] == label), None)
    warnings: list[str] = []
    if rec:
        if selected["v_mps"] > rec["max_mps"]:
            warnings.append(f"流速 {selected['v_mps']:.2f} m/s 高于{label}推荐上限 {rec['max_mps']} m/s")
        elif selected["v_mps"] < rec["min_mps"]:
            warnings.append(f"流速 {selected['v_mps']:.2f} m/s 低于{label}推荐下限 {rec['min_mps']} m/s")
    if selected["rm_pam"] < 100.0:
        warnings.append("比摩阻低于 100 Pa/m，管径偏大、初投资偏高")
    elif selected["rm_pam"] > 400.0:
        warnings.append("比摩阻高于 400 Pa/m，运行能耗与噪声偏大")

    return {
        "selected": selected,
        "candidates": candidates,
        "usage": usage,
        "target": {"q_m3s": q_m3s, "v_mps": v_mps, "rm_pam": rm_pam},
        "water": wp,
        "recommended_velocity": rec,
        "warnings": warnings,
        "settings": {"material": material, "roughness_mm": rough * 1000.0, "t_c": t_mean, "snap": snap},
        "source": SOURCE_WATER,
    }