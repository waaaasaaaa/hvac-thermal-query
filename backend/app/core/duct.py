"""风系统：风管规格吸附、比摩阻、三量反查（FR-401 ~ FR-403）。"""

from __future__ import annotations

import math

from . import dataset
from .errors import DomainError, require
from .fluid import air_properties, darcy_weisbach, friction_factor, solve_diameter_for_rm

SHAPES = {"round", "rect"}
SNAPS = {"up", "down", "nearest"}
PRESSURE_CLASSES = {"low", "medium", "high"}

SOURCE_DUCT = "GB 50243 常用风管规格系列；Darcy-Weisbach + Colebrook-White（规格与壁厚待与规范原文核对）"


def _material_roughness(material: str) -> float:
    for row in dataset.duct_materials():
        if row["material"] == material:
            return row["roughness_mm"] / 1000.0
    raise DomainError(
        "DUCT_MATERIAL_UNKNOWN",
        f"未知风管材质：{material}",
        {"allowed": [r["material"] for r in dataset.duct_materials()]},
    )


def _wall_thickness(shape: str, long_side_mm: float, pressure_class: str) -> float:
    require(pressure_class in PRESSURE_CLASSES, "PRESSURE_CLASS_INVALID", "压力等级应为 low / medium / high")
    rows = [r for r in dataset.wall_thickness() if r["shape"] == shape and r["pressure_class"] == pressure_class]
    rows.sort(key=lambda r: r["max_long_side_mm"])
    for r in rows:
        if long_side_mm <= r["max_long_side_mm"]:
            return r["thickness_mm"]
    return rows[-1]["thickness_mm"]


def _snap_index(values: list[float], target: float, snap: str) -> int:
    lo = [i for i, v in enumerate(values) if v <= target]
    hi = [i for i, v in enumerate(values) if v >= target]
    if snap == "up":
        if not hi:
            raise DomainError(
                "DUCT_SIZE_TOO_LARGE",
                "所需尺寸超出标准系列上限，请增大风速或减小风量",
                {"target_m": target, "max_m": values[-1]},
            )
        return hi[0]
    if snap == "down":
        if not lo:
            raise DomainError(
                "DUCT_SIZE_TOO_SMALL",
                "所需尺寸小于标准系列下限，请减小风速或增大风量",
                {"target_m": target, "min_m": values[0]},
            )
        return lo[-1]
    return min(range(len(values)), key=lambda i: abs(values[i] - target))


def _rect_geometry(a: float, b: float, q: float, rho: float, nu: float, rough: float) -> dict:
    """矩形管：流速按真实截面，阻力按流速当量直径 Dv。"""
    area = a * b
    v = q / area
    dv = 2.0 * a * b / (a + b)
    dl = 1.3 * (a * b) ** 0.625 / (a + b) ** 0.25
    re = v * dv / nu
    lam = friction_factor(re, rough / dv)
    rm = lam / dv * rho * v * v / 2.0
    return {
        "label": f"{round(a * 1000)}×{round(b * 1000)}",
        "a_m": a,
        "b_m": b,
        "d_m": dv,
        "dv_m": dv,
        "dl_m": dl,
        "area_m2": area,
        "v_mps": v,
        "re": re,
        "lambda": lam,
        "rm_pam": rm,
    }


def _round_geometry(d: float, q: float, rho: float, nu: float, rough: float) -> dict:
    res = darcy_weisbach(q, d, rho, nu, rough)
    return {
        "label": f"Φ{round(d * 1000)}",
        "a_m": None,
        "b_m": None,
        "d_m": d,
        "area_m2": math.pi * d * d / 4.0,
        "v_mps": res["v_mps"],
        "re": res["re"],
        "lambda": res["lambda"],
        "rm_pam": res["rm_pam"],
    }


def size_duct(
    q_m3s: float,
    shape: str = "round",
    v_mps: float | None = None,
    rm_pam: float | None = None,
    snap: str = "up",
    material: str = "镀锌钢板",
    pressure_class: str = "medium",
    t_c: float = 20.0,
    p_pa: float = 101325.0,
    roughness_mm: float | None = None,
) -> dict:
    """按风速或比摩阻选风管规格，并列出前后各 1 个候选。"""
    require(q_m3s > 0, "FLOW_NONPOSITIVE", "风量必须大于 0")
    require(shape in SHAPES, "DUCT_SHAPE_INVALID", "风管形状应为 round（圆形）或 rect（矩形）")
    require(snap in SNAPS, "SNAP_INVALID", "吸附方式应为 up / down / nearest")
    require((v_mps is None) != (rm_pam is None), "INPUT_PAIR_REQUIRED", "请给定风速或比摩阻中的恰好一个")
    if v_mps is not None:
        require(v_mps > 0, "VELOCITY_NONPOSITIVE", "风速必须大于 0")
    if rm_pam is not None:
        require(rm_pam > 0, "RM_NONPOSITIVE", "比摩阻必须大于 0")

    air = air_properties(t_c, p_pa)
    rho, nu = air["rho_kgm3"], air["nu_m2s"]
    rough = _material_roughness(material) if roughness_mm is None else roughness_mm / 1000.0

    warnings: list[str] = []
    aspect = None

    if shape == "round":
        series = list(dataset.round_diameters_m())
        if v_mps is not None:
            target_d = math.sqrt(4.0 * q_m3s / (math.pi * v_mps))
        else:
            target_d = solve_diameter_for_rm(q_m3s, rm_pam, rho, nu, rough)
        idx = _snap_index(series, target_d, snap)
        selected = _round_geometry(series[idx], q_m3s, rho, nu, rough)
        candidates = [
            _round_geometry(series[i], q_m3s, rho, nu, rough)
            for i in range(max(0, idx - 1), min(len(series), idx + 2))
        ]
        wall = _wall_thickness("round", selected["d_m"] * 1000, pressure_class)
    else:
        series = list(dataset.rect_sides_m())
        pairs = [(a, b) for a in series for b in series if a >= b and a / b <= 4.0]
        if not pairs:
            raise DomainError("DUCT_SERIES_EMPTY", "矩形风管规格系列为空")
        if v_mps is not None:
            target_area = q_m3s / v_mps
            pairs.sort(key=lambda p: abs(math.log((p[0] * p[1]) / target_area)))
        else:
            target_d = solve_diameter_for_rm(q_m3s, rm_pam, rho, nu, rough)
            pairs.sort(key=lambda p: abs(2.0 * p[0] * p[1] / (p[0] + p[1]) - target_d))
        selected = _rect_geometry(*pairs[0], q_m3s, rho, nu, rough)
        candidates = [_rect_geometry(*p, q_m3s, rho, nu, rough) for p in pairs[:4]]
        wall = _wall_thickness("rect", max(selected["a_m"], selected["b_m"]) * 1000, pressure_class)
        aspect = selected["a_m"] / selected["b_m"]
        if aspect > 4.0:
            warnings.append("长宽比大于 4，气流分布差、阻力大，建议拆分风管")
        elif aspect > 3.0:
            warnings.append("长宽比大于 3，建议调整截面尺寸")

    if v_mps is not None and (selected["v_mps"] < 0.5 * v_mps or selected["v_mps"] > 1.5 * v_mps):
        warnings.append("吸附后实际风速与目标偏差较大，可改用其他吸附方式")
    if selected["rm_pam"] > 1.5 and shape == "round":
        warnings.append("比摩阻偏高，建议加大管径")

    return {
        "shape": shape,
        "target": {"v_mps": v_mps, "rm_pam": rm_pam, "q_m3s": q_m3s},
        "selected": {**selected, "wall_thickness_mm": wall, "aspect_ratio": aspect},
        "candidates": candidates,
        "air": air,
        "settings": {
            "material": material,
            "roughness_mm": rough * 1000.0,
            "pressure_class": pressure_class,
            "snap": snap,
            "t_k": t_c + 273.15,
            "p_pa": p_pa,
        },
        "warnings": warnings,
        "source": SOURCE_DUCT,
    }


def duct_segment(
    q_m3s: float | None = None,
    v_mps: float | None = None,
    d_m: float | None = None,
    shape: str = "round",
    a_m: float | None = None,
    b_m: float | None = None,
    length_m: float | None = None,
    material: str = "镀锌钢板",
    t_c: float = 20.0,
    p_pa: float = 101325.0,
    roughness_mm: float | None = None,
    rho_kgm3: float | None = None,
) -> dict:
    """管段沿程阻力（FR-406）：ΔPy = Rm·L，矩形按流速当量直径 Dv。"""
    require(shape in SHAPES, "DUCT_SHAPE_INVALID", "风管形状应为 round 或 rect")
    require(length_m is not None, "LENGTH_REQUIRED", "请给定管段长度 length_m")
    require(length_m > 0, "LENGTH_NONPOSITIVE", "管段长度必须大于 0")
    require((q_m3s is None) != (v_mps is None), "INPUT_PAIR_REQUIRED",
            "请给定风量 q_m3s 或风速 v_mps 中的恰好一个")
    if q_m3s is not None:
        require(q_m3s > 0, "FLOW_NONPOSITIVE", "风量必须大于 0")
    if v_mps is not None:
        require(v_mps > 0, "VELOCITY_NONPOSITIVE", "风速必须大于 0")

    air = air_properties(t_c, p_pa)
    warnings: list[str] = []
    if rho_kgm3 is not None:
        require(rho_kgm3 > 0, "RHO_NONPOSITIVE", "密度必须大于 0")
        rho, rho_source = rho_kgm3, "用户指定"
        warnings.append("密度为用户指定值，未使用介质物性模型")
    else:
        rho, rho_source = air["rho_kgm3"], "core.fluid.air_properties（理想气体）"
    nu = air["mu_pas"] / rho
    rough = _material_roughness(material) if roughness_mm is None else roughness_mm / 1000.0

    if shape == "round":
        require(d_m is not None, "DIAMETER_REQUIRED", "圆形管需给定管径 d_m")
        require(d_m > 0, "DIAMETER_NONPOSITIVE", "管径必须大于 0")
        q = q_m3s if q_m3s is not None else v_mps * math.pi * d_m * d_m / 4.0
        geo = _round_geometry(d_m, q, rho, nu, rough)
    else:
        require(a_m is not None and b_m is not None and a_m > 0 and b_m > 0,
                "RECT_DIMENSIONS_REQUIRED", "矩形管需给定 a_m 与 b_m（> 0）")
        long_side, short_side = max(a_m, b_m), min(a_m, b_m)
        q = q_m3s if q_m3s is not None else v_mps * long_side * short_side
        geo = _rect_geometry(long_side, short_side, q, rho, nu, rough)

    result = {
        "shape": shape,
        "q_m3s": q,
        "v_mps": geo["v_mps"],
        "d_m": geo["d_m"],
        "dv_m": geo["d_m"],
        "area_m2": geo["area_m2"],
        "length_m": length_m,
        "re": geo["re"],
        "lambda": geo["lambda"],
        "rm_pam": geo["rm_pam"],
        "friction_pa": geo["rm_pam"] * length_m,
    }
    if shape == "rect":
        result.update({"a_m": geo["a_m"], "b_m": geo["b_m"], "dl_m": geo["dl_m"]})
    result.update({
        "air": {**air, "rho_kgm3": rho, "nu_m2s": nu, "rho_source": rho_source},
        "settings": {
            "material": material,
            "roughness_mm": rough * 1000.0,
            "t_k": t_c + 273.15,
            "p_pa": p_pa,
        },
        "warnings": warnings,
        "source": SOURCE_DUCT,
    })
    return result


def duct_friction(
    q_m3s: float | None = None,
    v_mps: float | None = None,
    d_m: float | None = None,
    rm_pam: float | None = None,
    shape: str = "round",
    a_m: float | None = None,
    b_m: float | None = None,
    material: str = "镀锌钢板",
    t_c: float = 20.0,
    p_pa: float = 101325.0,
    roughness_mm: float | None = None,
) -> dict:
    """三量反查（FR-403）：Q、v、d、Rm 中任意两个求其余。

    矩形管：给定 a_m、b_m 和 Q / v / Rm 中任意一个，求其余；阻力按流速当量直径 Dv。
    """
    require(shape in SHAPES, "DUCT_SHAPE_INVALID", "风管形状应为 round 或 rect")
    air = air_properties(t_c, p_pa)
    rho, nu = air["rho_kgm3"], air["nu_m2s"]
    rough = _material_roughness(material) if roughness_mm is None else roughness_mm / 1000.0

    if shape == "rect":
        require(bool(a_m) and bool(b_m) and a_m > 0 and b_m > 0, "RECT_DIMENSIONS_REQUIRED", "矩形管需给定 a_m 与 b_m")
        long_side, short_side = max(a_m, b_m), min(a_m, b_m)
        area = long_side * short_side
        dv = 2.0 * long_side * short_side / (long_side + short_side)
        dl = 1.3 * (long_side * short_side) ** 0.625 / (long_side + short_side) ** 0.25
        given = [x is not None for x in (q_m3s, v_mps, rm_pam)]
        require(sum(given) >= 1, "INPUT_REQUIRED", "请在风量、风速、比摩阻中至少给定一个")
        if q_m3s is not None and v_mps is not None:
            expect = v_mps * area
            if abs(expect - q_m3s) / max(q_m3s, 1e-9) > 1e-3:
                raise DomainError("INPUT_CONFLICT", "风量与风速、截面尺寸不自洽", {"q_from_v": expect, "q_m3s": q_m3s})
        if q_m3s is not None:
            v = q_m3s / area
        elif v_mps is not None:
            v = v_mps
            q_m3s = v * area
        else:
            lo, hi = 0.1, 100.0
            for _ in range(120):
                mid = 0.5 * (lo + hi)
                rm = friction_factor(mid * dv / nu, rough / dv) / dv * rho * mid * mid / 2.0
                if rm < rm_pam:
                    lo = mid
                else:
                    hi = mid
            v = 0.5 * (lo + hi)
            q_m3s = v * area
        re = v * dv / nu
        lam = friction_factor(re, rough / dv)
        return {
            "shape": "rect",
            "q_m3s": q_m3s,
            "v_mps": v,
            "d_m": dv,
            "dv_m": dv,
            "dl_m": dl,
            "a_m": long_side,
            "b_m": short_side,
            "area_m2": area,
            "rm_pam": lam / dv * rho * v * v / 2.0,
            "re": re,
            "lambda": lam,
            "air": air,
            "source": SOURCE_DUCT,
        }

    # 圆形：Q、v、d、Rm 中任意两个
    require(d_m is not None or (q_m3s is not None and v_mps is not None), "DIAMETER_REQUIRED", "圆管需给定管径 d_m 或同时给定风量与风速")
    known = sum(x is not None for x in (q_m3s, v_mps, d_m, rm_pam))
    require(known >= 2, "INPUT_PAIR_REQUIRED", "请在风量 Q、风速 v、管径 d、比摩阻 Rm 中给定任意两个")

    if d_m is not None and d_m <= 0:
        raise DomainError("DIAMETER_NONPOSITIVE", "管径必须大于 0")
    if q_m3s is not None and q_m3s <= 0:
        raise DomainError("FLOW_NONPOSITIVE", "风量必须大于 0")

    if q_m3s is not None and v_mps is not None:
        if v_mps <= 0:
            raise DomainError("VELOCITY_NONPOSITIVE", "风速必须大于 0")
        d_m = math.sqrt(4.0 * q_m3s / (math.pi * v_mps))
        res = darcy_weisbach(q_m3s, d_m, rho, nu, rough)
    elif q_m3s is not None and d_m is not None:
        res = darcy_weisbach(q_m3s, d_m, rho, nu, rough)
    elif q_m3s is not None and rm_pam is not None:
        d_m = solve_diameter_for_rm(q_m3s, rm_pam, rho, nu, rough)
        res = darcy_weisbach(q_m3s, d_m, rho, nu, rough)
    elif v_mps is not None and d_m is not None:
        if v_mps <= 0:
            raise DomainError("VELOCITY_NONPOSITIVE", "风速必须大于 0")
        q_m3s = v_mps * math.pi * d_m * d_m / 4.0
        res = darcy_weisbach(q_m3s, d_m, rho, nu, rough)
    elif v_mps is not None and rm_pam is not None:
        def rm_at(dd: float) -> float:
            return darcy_weisbach(v_mps * math.pi * dd * dd / 4.0, dd, rho, nu, rough)["rm_pam"]

        lo, hi = 0.02, 5.0
        if rm_at(lo) < rm_pam or rm_at(hi) > rm_pam:
            raise DomainError("RM_OUT_OF_RANGE", "给定风速与比摩阻组合无解，请调整输入")
        for _ in range(120):
            mid = 0.5 * (lo + hi)
            if rm_at(mid) > rm_pam:
                lo = mid
            else:
                hi = mid
        d_m = 0.5 * (lo + hi)
        q_m3s = v_mps * math.pi * d_m * d_m / 4.0
        res = darcy_weisbach(q_m3s, d_m, rho, nu, rough)
    else:  # d 与 Rm
        def rm_at_v(vv: float) -> float:
            return darcy_weisbach(vv * math.pi * d_m * d_m / 4.0, d_m, rho, nu, rough)["rm_pam"]

        lo, hi = 0.05, 120.0
        if rm_at_v(lo) > rm_pam or rm_at_v(hi) < rm_pam:
            raise DomainError("RM_OUT_OF_RANGE", "给定管径与比摩阻组合无解，请调整输入")
        for _ in range(120):
            mid = 0.5 * (lo + hi)
            if rm_at_v(mid) < rm_pam:
                lo = mid
            else:
                hi = mid
        v_mps = 0.5 * (lo + hi)
        q_m3s = v_mps * math.pi * d_m * d_m / 4.0
        res = darcy_weisbach(q_m3s, d_m, rho, nu, rough)

    return {
        "shape": "round",
        "q_m3s": q_m3s,
        "v_mps": res["v_mps"],
        "d_m": d_m,
        "area_m2": res["area_m2"],
        "rm_pam": res["rm_pam"],
        "re": res["re"],
        "lambda": res["lambda"],
        "air": air,
        "source": SOURCE_DUCT,
    }