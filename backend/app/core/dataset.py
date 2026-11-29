"""工程数据加载器。

NFR-04：规范类数据以 CSV/JSON 存放在 core/data/，启动时加载并校验。
BE-03：数据文件缺失、列不全或为空时启动报错且信息可读。
"""

from __future__ import annotations

import csv
import json
import math
import threading
from functools import lru_cache
from pathlib import Path

from .errors import DomainError

DATA_DIR = Path(__file__).resolve().parent / "data"
_REQUIRED = {
    "version.json": None,
    "refrigerants.csv": ["fluid", "name", "family"],
    "duct_round_diameters.csv": ["diameter_mm"],
    "duct_rect_sides.csv": ["side_mm"],
    "duct_wall_thickness.csv": ["shape", "pressure_class", "max_long_side_mm", "thickness_mm"],
    "duct_materials.csv": ["material", "roughness_mm"],
    "pipe_specs.csv": ["material", "label", "id_mm", "od_mm", "wall_mm", "roughness_mm"],
    "recommended_velocity.csv": ["category", "label", "min_mps", "max_mps"],
    "unit_conversions.csv": ["quantity", "unit", "symbol", "scale", "offset", "note"],
    "exhaust_hoods.csv": ["hood_id", "category", "name", "spec", "zeta", "basis",
                          "v_basis_min_mps", "v_basis_max_mps", "page", "note"],
    "duct_fittings.csv": ["fitting_id", "category", "name", "spec",
                          "param1_name", "param1_value", "param2_name", "param2_value",
                          "param3_name", "param3_value", "zeta", "basis", "page", "note"],
}

_lock = threading.Lock()


@lru_cache(maxsize=1)
def data_version() -> str:
    raw = _read_json("version.json")
    version = raw.get("data_version")
    if not version:
        raise DomainError(
            "DATA_VERSION_MISSING",
            "工程数据版本号缺失：core/data/version.json 中应有 data_version 字段",
        )
    return str(version)


def _read_json(name: str) -> dict:
    path = DATA_DIR / name
    if not path.exists():
        raise DomainError(
            "DATA_FILE_MISSING",
            f"工程数据文件缺失：{path}。请恢复 core/data 目录后重启程序。",
            {"file": name},
        )
    try:
        with path.open("r", encoding="utf-8-sig") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        raise DomainError(
            "DATA_FILE_INVALID",
            f"工程数据文件格式错误：{path}（{exc}）",
            {"file": name},
        ) from exc


@lru_cache(maxsize=None)
def load_csv(name: str) -> tuple[dict[str, str], ...]:
    """读取并校验一个 CSV，返回不可变行字典序列。"""
    if name not in _REQUIRED:
        raise DomainError("DATA_FILE_UNKNOWN", f"未登记的数据文件：{name}", {"file": name})
    path = DATA_DIR / name
    if not path.exists():
        raise DomainError(
            "DATA_FILE_MISSING",
            f"工程数据文件缺失：{path}。请恢复 core/data 目录后重启程序。",
            {"file": name},
        )
    with _lock:
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                header = reader.fieldnames or []
                missing = [c for c in (_REQUIRED[name] or []) if c not in header]
                if missing:
                    raise DomainError(
                        "DATA_FILE_INVALID",
                        f"工程数据文件 {name} 缺少列：{', '.join(missing)}",
                        {"file": name, "missing": missing},
                    )
                rows = tuple(dict(r) for r in reader if any((v or "").strip() for v in r.values()))
        except DomainError:
            raise
        except Exception as exc:  # 编码/IO 错误
            raise DomainError(
                "DATA_FILE_INVALID",
                f"工程数据文件读取失败：{path}（{exc}）",
                {"file": name},
            ) from exc
    if not rows:
        raise DomainError("DATA_FILE_EMPTY", f"工程数据文件为空：{name}", {"file": name})
    return rows


def _f(row: dict[str, str], key: str) -> float:
    try:
        return float(row[key])
    except (KeyError, TypeError, ValueError) as exc:
        raise DomainError(
            "DATA_FILE_INVALID",
            f"工程数据数值无法解析：{key}={row.get(key)!r}",
            {"row": row},
        ) from exc


# ---- 常用数据集合 ----

@lru_cache(maxsize=1)
def round_diameters_m() -> tuple[float, ...]:
    return tuple(sorted(_f(r, "diameter_mm") / 1000.0 for r in load_csv("duct_round_diameters.csv")))


@lru_cache(maxsize=1)
def rect_sides_m() -> tuple[float, ...]:
    return tuple(sorted(_f(r, "side_mm") / 1000.0 for r in load_csv("duct_rect_sides.csv")))


@lru_cache(maxsize=1)
def wall_thickness() -> tuple[dict, ...]:
    rows = []
    for r in load_csv("duct_wall_thickness.csv"):
        rows.append(
            {
                "shape": r["shape"].strip(),
                "pressure_class": r["pressure_class"].strip(),
                "max_long_side_mm": _f(r, "max_long_side_mm"),
                "thickness_mm": _f(r, "thickness_mm"),
            }
        )
    return tuple(rows)


@lru_cache(maxsize=1)
def duct_materials() -> tuple[dict, ...]:
    return tuple(
        {"material": r["material"].strip(), "roughness_mm": _f(r, "roughness_mm")}
        for r in load_csv("duct_materials.csv")
    )


@lru_cache(maxsize=1)
def pipe_specs() -> tuple[dict, ...]:
    out = []
    for r in load_csv("pipe_specs.csv"):
        out.append(
            {
                "material": r["material"].strip(),
                "label": r["label"].strip(),
                "dn": r.get("dn", "").strip(),
                "id_mm": _f(r, "id_mm"),
                "od_mm": _f(r, "od_mm"),
                "wall_mm": _f(r, "wall_mm"),
                "roughness_mm": _f(r, "roughness_mm"),
            }
        )
    return tuple(out)


@lru_cache(maxsize=1)
def recommended_velocity() -> tuple[dict, ...]:
    return tuple(
        {
            "category": r["category"].strip(),
            "label": r["label"].strip(),
            "min_mps": _f(r, "min_mps"),
            "max_mps": _f(r, "max_mps"),
        }
        for r in load_csv("recommended_velocity.csv")
    )


@lru_cache(maxsize=1)
def exhaust_hoods() -> tuple[dict, ...]:
    """08K106《工业通风排气罩》：ζ / 推荐风速范围 / 页码；原文未给 ζ 的行 zeta 为 None。"""
    out = []
    for r in load_csv("exhaust_hoods.csv"):
        zeta_raw = (r.get("zeta") or "").strip()
        vmin_raw = (r.get("v_basis_min_mps") or "").strip()
        vmax_raw = (r.get("v_basis_max_mps") or "").strip()
        out.append(
            {
                "hood_id": r["hood_id"].strip(),
                "category": r["category"].strip(),
                "name": r["name"].strip(),
                "spec": r["spec"].strip(),
                "zeta": _f(r, "zeta") if zeta_raw else None,
                "basis": r["basis"].strip(),
                "v_basis_min_mps": _f(r, "v_basis_min_mps") if vmin_raw else None,
                "v_basis_max_mps": _f(r, "v_basis_max_mps") if vmax_raw else None,
                "page": r["page"].strip(),
                "note": (r.get("note") or "").strip(),
            }
        )
    return tuple(out)


# ---- 《通风工程》（王汉青）附录5 风道管件 ----

# 67 个管件编号（与本方案 idTable 一一对应；缺失/多出/拼写不符在 validate() 报错并带行号）
_DUCT_FITTING_IDS = (
    "cap_umbrella_plain", "cap_umbrella_diffuser", "cap_umbrella_inverted_cone", "canopy_hood",
    "gradual_expansion_transition", "gradual_expansion_round", "gradual_expansion_rect",
    "sudden_expansion_area_ratio", "sudden_contraction_area_ratio", "gradual_contraction_le45deg",
    "elbow_round_square_curve", "elbow_rect_bend",
    "elbow_rect_right_angle_small_vane", "elbow_rect_right_angle_airfoil_vane",
    "elbow_rect_right_angle_large_vane",
    "z_bend_rect", "z_bend_round_30deg", "z_bend_rect_alt", "fan_outlet_taper",
    "converging_tee_30deg_equal_z2", "converging_tee_30deg_equal_z1",
    "converging_tee_30deg_gt_z2", "converging_tee_30deg_gt_z1",
    "converging_tee_45deg_equal_z2", "converging_tee_45deg_equal_z1",
    "converging_tee_45deg_gt_z2", "converging_tee_45deg_gt_z1",
    "converging_tee_60deg_equal_z2", "converging_tee_60deg_equal_z1",
    "converging_tee_60deg_gt_z2", "converging_tee_60deg_gt_z1",
    "right_angle_tee_z12", "right_angle_tee_z21",
    "diverging_tee_branch_area_eq", "diverging_tee_branch_area_gt", "diverging_tee_straight",
    "rect_tee", "round_tee",
    "rect_tee_90_suction_z2", "rect_tee_90_suction_z3", "rect_tee_90_supply_z2", "rect_tee_90_supply_z3",
    "cross_blowing_z1", "cross_blowing_z2", "cross_suction_z1", "cross_suction_z2",
    "side_outlet_supply_z0", "side_outlet_supply_z1", "side_outlet_suction_z0", "side_outlet_suction_z1",
    "side_grille_supply", "perforated_plate_supply",
    "duct_inlet_round_hood", "duct_inlet_rect_hood", "duct_inlet_orifice_plate",
    "slotted_supply_baffled", "air_distributor_single", "air_distributor_double",
    "diffuser_pan", "diffuser",
    "rect_damper_opposed_blade", "round_butterfly_damper", "rect_damper_parallel_4", "slide_damper",
    "fixed_louvre_straight", "fixed_louvre_inclined", "adjustable_louvre",
)
# spec 全串照录原文（进风/排风 1~3、进风/出风 52~54、圆形/矩形 4、圆管/矩形管 51、
# 分流/合流 30/31、No1/No2 变体 29、一般/防火 45）
_DUCT_FITTING_SPECS = {"进风", "排风", "出风", "圆形", "矩形", "圆管", "矩形管", "分流", "合流",
                       "No1（α=15°~90°）", "No2（α=15°~60°）", "No2（α=90°）", "一般", "防火"}
_DUCT_FITTING_PAGE_RANGE = (363, 377)  # 印刷书页（PDF 页 = 书页 + 14）
_DUCT_FITTING_CURVE_IDS = {"elbow_round_square_curve"}  # 曲线图条目（条目11）：仅此条目允许 ζ 为空


def _duct_fitting_param(raw: str) -> float | str | None:
    """param 值逐行独立解析：空→None；有限小数→float（可精确查询）；∞（记 inf）与范围标签→原样字符串（仅入目录）。"""
    s = raw.strip()
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        return s
    return v if math.isfinite(v) else s


@lru_cache(maxsize=1)
def duct_fittings() -> tuple[dict, ...]:
    """《通风工程》附录5 风道管件：ζ 表列值一行 = 一个参数组合，照录原文小数位，不插值。

    params 为 (参数名, 值) 序列（param1→param3，缺轴略去）；值为 float 可精确查询，
    为字符串是原文标签列（∞ / 0~1.0 等，仅入 /meta 目录展示）；zeta 为 None 表示原文未给（曲线图条目 11）。
    """
    out = []
    for r in load_csv("duct_fittings.csv"):
        params = []
        for i in (1, 2, 3):
            pname = r[f"param{i}_name"].strip()
            if pname:
                params.append((pname, _duct_fitting_param(r[f"param{i}_value"])))
        zeta_raw = (r.get("zeta") or "").strip()
        out.append(
            {
                "fitting_id": r["fitting_id"].strip(),
                "category": r["category"].strip(),
                "name": r["name"].strip(),
                "spec": r["spec"].strip(),
                "params": tuple(params),
                "zeta": _f(r, "zeta") if zeta_raw else None,
                "basis": r["basis"].strip(),
                "page": r["page"].strip(),
                "note": (r.get("note") or "").strip(),
            }
        )
    return tuple(out)


def _validate_duct_fittings(rows: tuple[dict, ...]) -> None:
    """附录5 跨行结构断言：idTable 一致、spec 枚举、页码范围、组内轴一致、无重行、ζ 空仅曲线图条目。"""
    name = "duct_fittings.csv"
    page_lo, page_hi = _DUCT_FITTING_PAGE_RANGE

    def bad(row_no: int, message: str) -> DomainError:
        return DomainError("DATA_FILE_INVALID", f"工程数据文件 {name} 第 {row_no} 行：{message}",
                           {"file": name, "row": row_no})

    seen_ids: set[str] = set()
    axes_by_group: dict[tuple[str, str], tuple[str, ...]] = {}
    combos: set[tuple] = set()
    for idx, r in enumerate(rows):
        # 行号按物理行计（表头第 1 行）；load_csv 已滤除空行，本文件经核对无空行
        row_no = idx + 2
        fid, spec = r["fitting_id"], r["spec"]
        if fid not in _DUCT_FITTING_IDS:
            raise bad(row_no, f"未知管件编号 fitting_id={fid!r}（应属附录5 idTable 67 项之一）")
        seen_ids.add(fid)
        if spec and spec not in _DUCT_FITTING_SPECS:
            raise bad(row_no, f"spec={spec!r} 不在附录5 规格枚举内")
        try:
            page = int(r["page"])
        except ValueError as exc:
            raise bad(row_no, f"page={r['page']!r} 不是整数页码") from exc
        if not page_lo <= page <= page_hi:
            raise bad(row_no, f"page={page} 超出附录5 书页范围 {page_lo}~{page_hi}")
        if r["zeta"] is None and fid not in _DUCT_FITTING_CURVE_IDS:
            raise bad(row_no, f"fitting_id={fid} 的 ζ 为空（附录5 中仅曲线图条目 elbow_round_square_curve 允许）")
        axes = tuple(n for n, _ in r["params"])
        group = (fid, spec)
        if group in axes_by_group:
            if axes_by_group[group] != axes:
                raise bad(row_no, f"参数轴不一致：{fid} / {spec or '（无规格）'} 组内出现 {axes}，"
                                  f"此前为 {axes_by_group[group]}")
        else:
            axes_by_group[group] = axes
        combo = (fid, spec, r["params"])
        if combo in combos:
            raise bad(row_no, f"参数组合重复：{fid} / {spec or '（无规格）'} {r['params']}")
        combos.add(combo)
    missing = [fid for fid in _DUCT_FITTING_IDS if fid not in seen_ids]
    if missing:
        raise DomainError("DATA_FILE_INVALID",
                          f"工程数据文件 {name} 缺少管件编号：{', '.join(missing)}",
                          {"file": name, "missing": missing})


def validate() -> None:
    """启动时校验全部工程数据文件（BE-03）。"""
    data_version()
    round_diameters_m()
    rect_sides_m()
    wall_thickness()
    duct_materials()
    pipe_specs()
    recommended_velocity()
    refrigerants()
    unit_conversions()
    exhaust_hoods()
    duct_fittings()
    _validate_duct_fittings(duct_fittings())


@lru_cache(maxsize=1)
def refrigerants() -> tuple[dict, ...]:
    return tuple(
        {
            "fluid": r["fluid"].strip(),
            "name": r["name"].strip(),
            "family": r["family"].strip(),
        }
        for r in load_csv("refrigerants.csv")
    )


@lru_cache(maxsize=1)
def unit_conversions() -> tuple[dict, ...]:
    out = []
    for r in load_csv("unit_conversions.csv"):
        out.append(
            {
                "quantity": r["quantity"].strip(),
                "unit": r["unit"].strip(),
                "symbol": r["symbol"].strip(),
                "scale": _f(r, "scale"),
                "offset": _f(r, "offset"),
                "note": (r.get("note") or "").strip(),
            }
        )
    return tuple(out)