"""工程数据加载器。

NFR-04：规范类数据以 CSV/JSON 存放在 core/data/，启动时加载并校验。
BE-03：数据文件缺失、列不全或为空时启动报错且信息可读。
"""

from __future__ import annotations

import csv
import json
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