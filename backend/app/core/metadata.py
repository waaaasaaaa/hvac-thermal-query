"""版本、单位表与能力目录（/meta、/health 的数据来源）。"""

from __future__ import annotations

import platform

from . import coolprop_rt, dataset, refrigerant
from .errors import DomainError

APP_NAME = "暖通热力参数查询"
APP_VERSION = "2.1.0"

QUANTITY_LABELS = {
    "pressure": "压力",
    "temperature": "温度",
    "temperature_difference": "温差",
    "energy_specific": "比焓",
    "entropy_specific": "比熵",
    "percent": "相对湿度",
    "fraction": "干度 / 无量纲",
    "power": "功率 / 冷量",
    "flow_volume": "体积流量",
    "velocity": "流速",
    "length": "长度",
    "mass_flow": "质量流量",
    "humidity_ratio": "含湿量",
    "resistance_per_length": "比摩阻",
    "volume": "体积",
    "area": "面积",
    "density": "密度",
    "dynamic_viscosity": "动力粘度",
    "kinematic_viscosity": "运动粘度",
    "thermal_conductivity": "导热系数",
}
DEFAULT_UNITS = {
    "pressure": "kPa",
    "temperature": "C",
    "temperature_difference": "C",
    "energy_specific": "kJ/kg",
    "entropy_specific": "kJ/(kg·K)",
    "percent": "%",
    "fraction": "-",
    "power": "kW",
    "flow_volume": "m3/h",
    "velocity": "m/s",
    "length": "mm",
    "mass_flow": "kg/h",
    "humidity_ratio": "g/kg",
    "resistance_per_length": "Pa/m",
    "volume": "m3",
    "area": "m2",
    "density": "kg/m3",
    "dynamic_viscosity": "uPa*s",
    "kinematic_viscosity": "mm2/s",
    "thermal_conductivity": "W/(m*K)",
}

DEFAULTS = {
    "p_atm_pa": 101325.0,
    "duct_roughness_mm": 0.15,
    "duct_air_t_c": 20.0,
    "duct_air_t_k": 293.15,
    "pipe_roughness_mm": 0.2,
    "fan_efficiency": 0.70,
    "pump_efficiency": 0.70,
    "motor_margin_small": 1.15,
    "motor_margin_large": 1.30,
    "anticondensation_margin_k": 0.5,
    "rt_us_kw": 3.517,
}


def versions() -> dict[str, str]:
    return {
        "app": APP_VERSION,
        "data": dataset.data_version(),
        "coolprop": coolprop_rt.version(),
        "python": platform.python_version(),
    }


def units() -> dict[str, dict]:
    grouped: dict[str, dict] = {}
    for row in dataset.unit_conversions():
        q = row["quantity"]
        if q not in QUANTITY_LABELS:
            continue
        bucket = grouped.setdefault(
            q,
            {"quantity": q, "label": QUANTITY_LABELS[q], "default": DEFAULT_UNITS.get(q), "units": []},
        )
        bucket["units"].append(
            {"unit": row["unit"], "symbol": row["symbol"], "scale": row["scale"],
             "offset": row["offset"], "note": row["note"]}
        )
    return grouped


def convert(value: float, quantity: str, from_unit: str, to_unit: str) -> float:
    table = units()
    if quantity not in table:
        raise DomainError("UNIT_QUANTITY_UNKNOWN", f"未知物理量：{quantity}", {"allowed": list(table)})
    index = {u["unit"]: u for u in table[quantity]["units"]}
    for name in (from_unit, to_unit):
        if name not in index:
            raise DomainError(
                "UNIT_UNKNOWN",
                f"{QUANTITY_LABELS[quantity]}不支持单位：{name}",
                {"allowed": list(index)},
            )
    src, dst = index[from_unit], index[to_unit]
    si = value * src["scale"] + src["offset"]
    return (si - dst["offset"]) / dst["scale"]


def health() -> dict:
    return {"status": "ok", "app": APP_NAME, "versions": versions()}


def _duct_fittings_catalog() -> list[dict]:
    """附录5 风道管件目录：按 (fitting_id, spec) 聚合（单规格条目 spec=null）。

    无参数行给 zeta（数值或 null，null = 曲线图仅可人工查图）；参数行给 entries（仅 ζ 非空行）；
    params 每轴给升序去重 values（∞ / 范围等标签串缀于数值后，仅展示、不可查询）。
    """
    groups: dict[tuple[str, str], dict] = {}
    order: list[tuple[str, str]] = []
    for r in dataset.duct_fittings():
        key = (r["fitting_id"], r["spec"])
        if key not in groups:
            order.append(key)
            groups[key] = {
                "fitting_id": r["fitting_id"],
                "category": r["category"],
                "name": r["name"],
                "spec": r["spec"] or None,
                "basis": r["basis"],
                "page": r["page"],
                "note": r["note"],
                "params": [],
                "zeta": None,
                "entries": [],
            }
        entry = groups[key]
        if r["note"] and r["note"] not in entry["note"]:
            entry["note"] = f"{entry['note']}；{r['note']}" if entry["note"] else r["note"]
        if r["params"]:
            for pname, v in r["params"]:
                axis = next((a for a in entry["params"] if a["name"] == pname), None)
                if axis is None:
                    axis = {"name": pname, "values": []}
                    entry["params"].append(axis)
                if v is not None and v not in axis["values"]:
                    axis["values"].append(v)
            if r["zeta"] is not None:
                entry["entries"].append({"params": {n: v for n, v in r["params"]}, "zeta": r["zeta"]})
        else:
            entry["zeta"] = r["zeta"]
    for entry in (groups[k] for k in order):
        for axis in entry["params"]:
            floats = sorted(v for v in axis["values"] if isinstance(v, float))
            labels = [v for v in axis["values"] if not isinstance(v, float)]
            axis["values"] = floats + labels
    return [groups[k] for k in order]


def meta() -> dict:
    # 临界参数需要物性库；预热完成前不给这些字段，避免首屏 /meta 等 CoolProp 导入
    warmed = coolprop_rt.ready()
    fluid_rows = []
    for row in refrigerant.fluids():
        info = {}
        if warmed:
            try:
                info = refrigerant.fluid_info(row["fluid"])
            except DomainError:
                info = {}
        fluid_rows.append({
            "fluid": row["fluid"],
            "name": row["name"],
            "family": row["family"],
            **{k: v for k, v in info.items() if k != "fluid"},
        })

    duct_materials = [r["material"] for r in dataset.duct_materials()]
    pipes: dict[str, list] = {}
    for spec in dataset.pipe_specs():
        pipes.setdefault(spec["material"], []).append({
            "label": spec["label"], "dn": spec["dn"], "id_mm": spec["id_mm"],
            "od_mm": spec["od_mm"], "wall_mm": spec["wall_mm"],
        })

    from .state import media_catalog  # 延迟导入避免循环

    return {
        "app": {"name": APP_NAME, "version": APP_VERSION},
        "versions": versions(),
        "units": units(),
        "fluids": fluid_rows,
        "reference_states": [
            {"name": key, "description": val} for key, val in refrigerant.REFERENCES.items()
        ],
        "media": media_catalog(),
        "duct": {
            "materials": duct_materials,
            "shapes": [{"shape": "round", "label": "圆形"}, {"shape": "rect", "label": "矩形"}],
            "snap_modes": [{"mode": "up", "label": "向上取整"}, {"mode": "down", "label": "向下取整"},
                           {"mode": "nearest", "label": "最接近"}],
            "pressure_classes": [{"key": "low", "label": "低压（≤500 Pa）"},
                                 {"key": "medium", "label": "中压（500~1500 Pa）"},
                                 {"key": "high", "label": "高压（1500~2500 Pa）"}],
            "round_diameters_mm": [round(d * 1000, 1) for d in dataset.round_diameters_m()],
            "rect_sides_mm": [round(s * 1000, 1) for s in dataset.rect_sides_m()],
            "wall_thickness_note": "壁厚按 GB 50243 常用表录入，待与规范原文核对",
        },
        "pipes": {
            "materials": list(pipes.keys()),
            "series": pipes,
            "usage": [{"key": "chilled", "label": "冷冻水"}, {"key": "cooled", "label": "冷却水"},
                      {"key": "hot", "label": "热水"}],
        },
        "recommended_velocity": list(dataset.recommended_velocity()),
        "exhaust_hoods": [
            {
                "hood_id": r["hood_id"],
                "category": r["category"],
                "name": r["name"],
                "spec": r["spec"],
                "basis": r["basis"],
                "v_basis_min_mps": r["v_basis_min_mps"],
                "v_basis_max_mps": r["v_basis_max_mps"],
                "page": r["page"],
                "note": r["note"],
            }
            for r in dataset.exhaust_hoods()
        ],
        "duct_fittings": _duct_fittings_catalog(),
        "defaults": DEFAULTS,
        "sources": [
            "制冷剂：CoolProp 8.1.0（REFPROP/ASHRAE 数据源）",
            "水 / 水蒸气：IAPWS-IF97",
            "湿空气：ASHRAE Fundamentals 模型 + Hyland-Wexler",
            "干空气：CoolProp Air（Lemmon 状态方程 + Lemmon & Jacobsen 输运关联式）",
            "风管 / 水管：Darcy-Weisbach + Colebrook-White",
            f"工程数据版本：{dataset.data_version()}",
        ],
    }