"""局部阻力计算器：公式构件（突然扩大/缩小、渐扩/渐缩管、自定义构件）+ 08K106 排气罩 + 附录5 风道管件。

公式构件不录表：数值只来自内置推导公式与用户手填（后者标注"用户数据，未核对"）。
排气罩（fitting="exhaust_hood"）的 ζ、基准与推荐风速范围取自 core/data/exhaust_hoods.csv（图集 08K106），
密度按周围空气 air_properties(t_c, p_pa)。
风道管件（fitting="duct_fitting"）的 ζ 逐行取自 core/data/duct_fittings.csv（《通风工程》附录5 表列值，
参数轴精确匹配、不插值；medium 固定 air，动压基准以 basis 所指断面为准）。
全部 SI 单位：m, m/s, m3/s, Pa, kg/m3。连续性 A₁·v₁ = A₂·v₂ = Q，
局部阻力 Z = ζ·ρ·v²/2，v 为动压基准断面风速。
"""

from __future__ import annotations

import math

from . import dataset
from .errors import DomainError, require
from .fluid import air_properties
from .water_pipe import water_properties

FITTINGS = {
    "sudden_expansion": "突然扩大",
    "sudden_contraction": "突然缩小",
    "gradual_expansion": "渐扩管",
    "gradual_contraction": "渐缩管",
    "custom": "自定义构件",
    "exhaust_hood": "排气罩（08K106）",
    "duct_fitting": "风道管件（附录5 查表）",
}
SHAPES = {"round", "rect"}
SECTION_KEYS = {"section1", "section2"}
DEFAULT_SIGMA = 0.62  # 锐缘缩脉收缩系数经典经验常数
_PARAM_TOL = 1e-6  # 附录5 参数轴精确匹配容差（不插值）

SOURCE_LOCAL = "公式推导，无查表数据；σ/K/ζ 为用户输入"
ZETA_SOURCE_DUCT_FITTING = "《通风工程》附录5 表列值"
NOTE_SIGMA = "缩脉收缩系数 σ：锐缘经典经验常数（默认 0.62），用户可改"
NOTE_K = "公式形式 = 突扩式 × K，K 按手册按扩张角取值"
NOTE_USER = "用户数据，未核对"

_EXPANSIONS = ("sudden_expansion", "gradual_expansion")
_CONTRACTIONS = ("sudden_contraction", "gradual_contraction")


def _section(name: str, shape: str, d_m: float | None, a_m: float | None, b_m: float | None) -> dict:
    """单断面几何：round(d_m) 或 rect(a_m, b_m)，返回面积与尺寸回显。"""
    require(shape in SHAPES, "SECTION_SHAPE_INVALID", f"{name} 形状应为 round（圆形）或 rect（矩形）",
            {"section": name, "shape": shape})
    if shape == "round":
        require(d_m is not None, "SECTION_DIMENSIONS_REQUIRED", f"{name}（圆形）需给定 d_m", {"section": name})
        require(d_m > 0, "DIMENSION_NONPOSITIVE", f"{name} 管径 d_m 必须大于 0", {"section": name, "d_m": d_m})
        return {
            "shape": "round",
            "label": f"Φ{round(d_m * 1000)}",
            "d_m": d_m,
            "a_m": None,
            "b_m": None,
            "area_m2": math.pi * d_m * d_m / 4.0,
        }
    require(a_m is not None and b_m is not None, "SECTION_DIMENSIONS_REQUIRED", f"{name}（矩形）需给定 a_m 与 b_m",
            {"section": name})
    require(a_m > 0 and b_m > 0, "DIMENSION_NONPOSITIVE", f"{name} 边长 a_m、b_m 必须大于 0",
            {"section": name, "a_m": a_m, "b_m": b_m})
    return {
        "shape": "rect",
        "label": f"{round(a_m * 1000)}×{round(b_m * 1000)}",
        "d_m": None,
        "a_m": a_m,
        "b_m": b_m,
        "area_m2": a_m * b_m,
    }


def _solve_hood(
    hood_id: str | None,
    medium: str,
    q_m3s: float | None,
    v_mps: float | None,
    shape: str,
    d_m: float | None,
    a_m: float | None,
    b_m: float | None,
    rho_kgm3: float | None,
    t_c: float,
    p_pa: float,
) -> dict:
    """排气罩（08K106）：ζ、基准与推荐风速范围取自 exhaust_hoods.csv，Z = ζ·ρ·v²/2。

    v 直接给基准断面风速，或给 q_m3s 由基准断面（round d_m / rect a_m,b_m）换算；
    ρ 用周围空气 air_properties(t_c, p_pa)，用户指定优先（同 custom 惯例，标注未使用物性模型）。
    """
    require(hood_id is not None and str(hood_id).strip() != "", "HOOD_ID_REQUIRED",
            "exhaust_hood 需给定 hood_id（08K106 排气罩编号，见 GET /api/v1/meta 的 exhaust_hoods）",
            {"fitting": "exhaust_hood"})
    require(medium == "air", "MEDIUM_INVALID",
            "排气罩阻力按周围空气密度计算，medium 应为 air", {"medium": medium, "fitting": "exhaust_hood"})
    hood_id = str(hood_id).strip()
    rows = dataset.exhaust_hoods()
    row = next((r for r in rows if r["hood_id"] == hood_id), None)
    require(row is not None, "HOOD_UNKNOWN", f"未知排气罩 hood_id：{hood_id}",
            {"allowed": [r["hood_id"] for r in rows]})
    require(row["zeta"] is not None, "HOOD_ZETA_MISSING",
            f"排气罩 {hood_id}（{row['name']}）在 08K106 第 {row['page']} 页未录入局部阻力系数 ζ，"
            f"无法按 Z = ζ·ρ·v²/2 计算（{row['basis']}）；如已知压损可改用 custom 构件手填",
            {"hood_id": hood_id, "page": row["page"], "basis": row["basis"], "note": row["note"]})

    # 风量 / 基准断面风速：恰好一个（同现有公式构件口径）
    require((q_m3s is None) != (v_mps is None), "INPUT_PAIR_REQUIRED",
            "请给定风量 q_m3s 或基准断面风速 v_mps 中的恰好一个")
    warnings: list[str] = []
    sec = None
    if q_m3s is not None:
        require(q_m3s > 0, "FLOW_NONPOSITIVE", "流量必须大于 0", {"q_m3s": q_m3s})
        sec = _section("基准断面", shape, d_m, a_m, b_m)
        v = q_m3s / sec["area_m2"]
        sec = {**sec, "v_mps": v}
        q = q_m3s
    else:
        require(v_mps > 0, "VELOCITY_NONPOSITIVE", "基准断面风速必须大于 0", {"v_mps": v_mps})
        v = v_mps
        q = None

    vmin, vmax = row["v_basis_min_mps"], row["v_basis_max_mps"]
    if vmin is not None and v < vmin:
        warnings.append(f"基准断面风速 v = {v:g} m/s 低于 08K106 推荐下限 {vmin:g} m/s（{row['basis']}），仅提示")
    if vmax is not None and v > vmax:
        warnings.append(f"基准断面风速 v = {v:g} m/s 超出 08K106 推荐上限 {vmax:g} m/s（{row['basis']}），仅提示")

    if rho_kgm3 is not None:
        require(rho_kgm3 > 0, "RHO_NONPOSITIVE", "密度必须大于 0", {"rho_kgm3": rho_kgm3})
        rho, rho_source = rho_kgm3, "用户指定"
        warnings.append("密度为用户指定值，未使用介质物性模型")
    else:
        rho, rho_source = air_properties(t_c, p_pa)["rho_kgm3"], "core.fluid.air_properties（理想气体）"

    zeta = row["zeta"]
    dynamic = rho * v * v / 2.0
    return {
        "fitting": "exhaust_hood",
        "fitting_label": FITTINGS["exhaust_hood"],
        "medium": "air",
        "hood_id": hood_id,
        "category": row["category"],
        "name": row["name"],
        "spec": row["spec"],
        "basis": row["basis"],
        "page": row["page"],
        "q_m3s": q,
        "section": sec,
        "v_mps": v,
        "v_basis_min_mps": vmin,
        "v_basis_max_mps": vmax,
        "fluid": {"medium": "air", "rho_kgm3": rho, "rho_source": rho_source, "t_c": t_c, "p_pa": p_pa},
        "dynamic_pressure_pa": dynamic,
        "zeta": zeta,
        "loss_pa": zeta * dynamic,
        "formula": f"ζ = {zeta:g}（{row['basis']}，08K106 数据）；Z = ζ·ρ·v²/2，v 为基准断面风速",
        "warnings": warnings,
        "source": f"08K106《工业通风排气罩》第 {row['page']} 页",
    }


def _duct_axis_text(allowed: list[float], labels: list[str]) -> str:
    """参数轴允许值文案：数值轴列出允许值；纯标签列（∞ / 范围值）说明仅可人工查表。"""
    parts = []
    if allowed:
        parts.append("允许值 " + "、".join(f"{a:g}" for a in allowed))
    if labels:
        parts.append("标签列 " + "、".join(labels) + " 仅可人工查表")
    return "；".join(parts) if parts else "该轴无表列值"


def _solve_duct_fitting(
    fitting_id: str | None,
    fitting_spec: str | None,
    fitting_params: dict[str, float] | None,
    medium: str,
    q_m3s: float | None,
    v_mps: float | None,
    shape: str,
    d_m: float | None,
    a_m: float | None,
    b_m: float | None,
    rho_kgm3: float | None,
    t_c: float,
    p_pa: float,
) -> dict:
    """风道管件（《通风工程》附录5 查表）：ζ 取表列值，参数轴精确匹配不插值，Z = ζ·ρ·v²/2。

    v 直接给基准断面风速，或给 q_m3s 由基准断面（round d_m / rect a_m,b_m）换算；
    ζ 的动压基准断面以 basis 为准（图中标注 / 按下标推断 / 原文未注明三档，见 CSV basis 列）；
    ρ 用周围空气 air_properties(t_c, p_pa)，用户指定优先（同 exhaust_hood 惯例）。
    """
    require(fitting_id is not None and str(fitting_id).strip() != "", "DUCT_FITTING_ID_REQUIRED",
            "duct_fitting 需给定 fitting_id（附录5 风道管件编号，见 GET /api/v1/meta 的 duct_fittings）",
            {"fitting": "duct_fitting"})
    require(medium == "air", "MEDIUM_INVALID",
            "风道管件 ζ 按周围空气密度查表计算，medium 应为 air", {"medium": medium, "fitting": "duct_fitting"})
    fitting_id = str(fitting_id).strip()
    rows = dataset.duct_fittings()
    row = next((r for r in rows if r["fitting_id"] == fitting_id), None)
    require(row is not None, "DUCT_FITTING_UNKNOWN", f"未知风道管件 fitting_id：{fitting_id}",
            {"allowed": list(dict.fromkeys(r["fitting_id"] for r in rows))})

    # 规格轴：多规格条目（进风/排风、圆形/矩形、No1/No2 等）必须显式给 fitting_spec，null 仅匹配无规格行
    id_rows = [r for r in rows if r["fitting_id"] == fitting_id]
    specs = list(dict.fromkeys(r["spec"] for r in id_rows))
    spec_options = [s for s in specs if s]
    if fitting_spec is None:
        require(not spec_options, "DUCT_FITTING_PARAM_MISSING",
                f"管件 {fitting_id} 有多个规格，需给定 fitting_spec（可选值：{' / '.join(spec_options)}）",
                {"fitting_id": fitting_id, "spec_allowed": spec_options})
        spec = ""
    else:
        spec = str(fitting_spec).strip()
        require(spec in specs, "DUCT_FITTING_PARAM_UNKNOWN",
                f"管件 {fitting_id} 无规格 {spec}（可选值：{' / '.join(spec_options)}）",
                {"fitting_id": fitting_id, "spec": spec, "spec_allowed": spec_options})
    group = [r for r in id_rows if r["spec"] == spec]

    # 参数轴：组内轴名/轴序一致（dataset.validate() 断言）；允许值 = 该轴的有限 float 表列值
    axes: list[str] = []
    for r in group:
        for pname, _ in r["params"]:
            if pname not in axes:
                axes.append(pname)
    allowed_by_axis: dict[str, list[float]] = {}
    labels_by_axis: dict[str, list[str]] = {}
    for r in group:
        for pname, v in r["params"]:
            if isinstance(v, float):
                bucket = allowed_by_axis.setdefault(pname, [])
                if v not in bucket:
                    bucket.append(v)
            elif isinstance(v, str):
                bucket = labels_by_axis.setdefault(pname, [])
                if v not in bucket:
                    bucket.append(v)
    for bucket in allowed_by_axis.values():
        bucket.sort()
    user_values: dict[str, float] = dict(fitting_params or {})
    extra_params = [k for k in user_values if k not in axes]

    # 参数逐一精确匹配（容差 1e-6）：缺轴 / 轴外值 / 组合不存在（原文"—"格）分别报错，不插值
    for name in axes:
        if name not in user_values:
            raise DomainError(
                "DUCT_FITTING_PARAM_MISSING",
                f"管件 {fitting_id}（{row['name']}）需给定参数 {name}（{_duct_axis_text(allowed_by_axis.get(name, []), labels_by_axis.get(name, []))}）",
                {"fitting_id": fitting_id, "required": {a: allowed_by_axis.get(a, []) for a in axes}},
            )
    for name in axes:
        value = user_values[name]
        allowed = allowed_by_axis.get(name, [])
        if not any(abs(value - a) <= _PARAM_TOL for a in allowed):
            detail = {"fitting_id": fitting_id, "param": name, "value": value, "allowed": allowed}
            if name in labels_by_axis:
                detail["labels"] = labels_by_axis[name]
            raise DomainError(
                "DUCT_FITTING_PARAM_UNKNOWN",
                f"参数 {name}={value:g} 不在《通风工程》附录5 表列值中"
                f"（{_duct_axis_text(allowed, labels_by_axis.get(name, []))}）",
                detail,
            )
    hit = next(
        (r for r in group if all(
            isinstance(v, float) and abs(user_values[name] - v) <= _PARAM_TOL
            for name, v in r["params"]
        )),
        None,
    )
    require(hit is not None, "DUCT_FITTING_PARAM_UNKNOWN",
            f"管件 {fitting_id} 附录5 表中无该参数组合（原文对应格为“—”或未印数值），不插值",
            {"fitting_id": fitting_id,
             "params": {a: user_values[a] for a in axes},
             "allowed": {a: allowed_by_axis.get(a, []) for a in axes}})
    zeta = hit["zeta"]
    require(zeta is not None, "DUCT_FITTING_ZETA_MISSING",
            f"管件 {fitting_id}（{hit['name']}）在《通风工程》附录5 第 {hit['page']} 页未给局部阻力系数 ζ"
            f"（{hit['basis']}）；原文未给 ζ 仅可人工查图，如已知 ζ 可改用 custom 构件手填",
            {"fitting_id": fitting_id, "page": hit["page"], "basis": hit["basis"], "note": hit["note"]})

    # 风量 / 基准断面风速：恰好一个（同 exhaust_hood 口径）
    require((q_m3s is None) != (v_mps is None), "INPUT_PAIR_REQUIRED",
            "请给定风量 q_m3s 或基准断面风速 v_mps 中的恰好一个")
    warnings: list[str] = []
    if extra_params:
        warnings.append(f"参数 {', '.join(extra_params)} 不属于该管件参数轴，本次输入已忽略")
    sec = None
    if q_m3s is not None:
        require(q_m3s > 0, "FLOW_NONPOSITIVE", "流量必须大于 0", {"q_m3s": q_m3s})
        sec = _section("基准断面", shape, d_m, a_m, b_m)
        v = q_m3s / sec["area_m2"]
        sec = {**sec, "v_mps": v}
        q = q_m3s
    else:
        require(v_mps > 0, "VELOCITY_NONPOSITIVE", "基准断面风速必须大于 0", {"v_mps": v_mps})
        v = v_mps
        q = None

    if rho_kgm3 is not None:
        require(rho_kgm3 > 0, "RHO_NONPOSITIVE", "密度必须大于 0", {"rho_kgm3": rho_kgm3})
        rho, rho_source = rho_kgm3, "用户指定"
        warnings.append("密度为用户指定值，未使用介质物性模型")
    else:
        rho, rho_source = air_properties(t_c, p_pa)["rho_kgm3"], "core.fluid.air_properties（理想气体）"

    dynamic = rho * v * v / 2.0
    return {
        "fitting": "duct_fitting",
        "fitting_label": FITTINGS["duct_fitting"],
        "medium": "air",
        "fitting_id": fitting_id,
        "category": hit["category"],
        "name": hit["name"],
        "spec": hit["spec"] or None,
        "basis": hit["basis"],
        "page": hit["page"],
        "params": {name: {"user": user_values[name], "table": table_v} for name, table_v in hit["params"]},
        "q_m3s": q,
        "section": sec,
        "v_mps": v,
        "fluid": {"medium": "air", "rho_kgm3": rho, "rho_source": rho_source, "t_c": t_c, "p_pa": p_pa},
        "dynamic_pressure_pa": dynamic,
        "zeta": zeta,
        "zeta_source": ZETA_SOURCE_DUCT_FITTING,
        "loss_pa": zeta * dynamic,
        "formula": f"ζ = {zeta:g}（{hit['basis']}）；Z = ζ·ρ·v²/2，v 即 basis 所指断面的基准速度（附录5 表列值，不插值）",
        "warnings": warnings,
        "source": f"《通风工程》（王汉青）附录5 第 {hit['page']} 页",
    }


def solve(
    fitting: str,
    medium: str = "air",
    q_m3s: float | None = None,
    v_mps: float | None = None,
    shape1: str = "round",
    d1_m: float | None = None,
    a1_m: float | None = None,
    b1_m: float | None = None,
    shape2: str = "round",
    d2_m: float | None = None,
    a2_m: float | None = None,
    b2_m: float | None = None,
    sigma: float | None = None,
    k: float | None = None,
    zeta: float | None = None,
    ref_section: str = "section1",
    source_note: str | None = None,
    rho_kgm3: float | None = None,
    t_c: float = 20.0,
    p_pa: float = 101325.0,
    hood_id: str | None = None,
    shape: str = "round",
    d_m: float | None = None,
    a_m: float | None = None,
    b_m: float | None = None,
    fitting_id: str | None = None,
    fitting_spec: str | None = None,
    fitting_params: dict[str, float] | None = None,
) -> dict:
    """局部阻力：ζ 按内置公式或用户手填，Z = ζ·ρ·v²/2（v 为动压基准断面风速）。

    输入模式参考 duct_friction：给 q_m3s 由基准断面算 v，或直接给基准断面风速
    v_mps 反推 Q。基准断面：扩类为断面1（上游小断面），缩类为断面2（下游小断面），
    custom 由用户经 ref_section 选择。
    exhaust_hood：ζ 等取自 08K106 排气罩数据（hood_id 必填），断面几何用 shape/d_m/a_m/b_m。
    duct_fitting：ζ 取自《通风工程》附录5 表列值（fitting_id 必填；多规格条目需 fitting_spec；
    参数经 fitting_params 精确匹配，不插值），断面几何同 exhaust_hood。
    """
    require(fitting in FITTINGS, "FITTING_INVALID", f"构件类型应为 {' / '.join(FITTINGS)}", {"fitting": fitting})
    require(medium in {"air", "water"}, "MEDIUM_INVALID", "介质应为 air 或 water", {"medium": medium})
    if fitting == "exhaust_hood":
        return _solve_hood(hood_id, medium, q_m3s, v_mps, shape, d_m, a_m, b_m, rho_kgm3, t_c, p_pa)
    if fitting == "duct_fitting":
        return _solve_duct_fitting(fitting_id, fitting_spec, fitting_params, medium, q_m3s, v_mps,
                                   shape, d_m, a_m, b_m, rho_kgm3, t_c, p_pa)
    s1 = _section("断面1", shape1, d1_m, a1_m, b1_m)
    s2 = _section("断面2", shape2, d2_m, a2_m, b2_m)
    a1, a2 = s1["area_m2"], s2["area_m2"]

    warnings: list[str] = []
    if sigma is not None and fitting != "sudden_contraction":
        warnings.append("σ 仅对突然缩小有效，本次输入已忽略")
    if k is not None and fitting not in _EXPANSIONS and fitting not in _CONTRACTIONS:
        warnings.append("K 仅对渐扩管/渐缩管有效，本次输入已忽略")
    if zeta is not None and fitting != "custom":
        warnings.append("ζ 仅对自定义构件有效，本次输入已忽略")

    # 断面方向：扩类 A₁ < A₂，缩类 A₂ < A₁；custom 不限方向
    if fitting in _EXPANSIONS:
        require(a1 < a2, "AREA_ORDER_INVALID", "突然扩大/渐扩管要求 A₁ < A₂（断面1 为上游小断面）",
                {"area1_m2": a1, "area2_m2": a2})
    elif fitting in _CONTRACTIONS:
        require(a2 < a1, "AREA_ORDER_INVALID", "突然缩小/渐缩管要求 A₂ < A₁（断面2 为下游小断面）",
                {"area1_m2": a1, "area2_m2": a2})

    # 动压基准断面
    if fitting == "custom":
        require(ref_section in SECTION_KEYS, "REF_SECTION_INVALID",
                "自定义构件动压基准断面应为 section1 或 section2", {"ref_section": ref_section})
    elif fitting in _EXPANSIONS:
        ref_section = "section1"
    else:
        ref_section = "section2"
    ref_area = a1 if ref_section == "section1" else a2

    # 风量 / 基准断面风速：恰好一个
    require((q_m3s is None) != (v_mps is None), "INPUT_PAIR_REQUIRED",
            "请给定风量 q_m3s 或基准断面风速 v_mps 中的恰好一个")
    if q_m3s is not None:
        require(q_m3s > 0, "FLOW_NONPOSITIVE", "流量必须大于 0", {"q_m3s": q_m3s})
        v_ref = q_m3s / ref_area
    else:
        require(v_mps > 0, "VELOCITY_NONPOSITIVE", "基准断面风速必须大于 0", {"v_mps": v_mps})
        v_ref = v_mps
    q = v_ref * ref_area
    v1 = q / a1
    v2 = q / a2

    # ζ：内置推导公式或用户手填
    sigma_out: float | None = None
    sigma_note: str | None = None
    k_out: float | None = None
    k_note: str | None = None
    note_out: str | None = None
    if fitting == "sudden_expansion":
        zeta = (1.0 - a1 / a2) ** 2
        zeta_text = "ζ = (1 − A₁/A₂)²"
        zeta_source = "公式推导"
    elif fitting == "sudden_contraction":
        if sigma is None:
            sigma_out = DEFAULT_SIGMA
            sigma_note = NOTE_SIGMA
        else:
            require(0.0 < sigma <= 1.0, "SIGMA_OUT_OF_RANGE", "缩脉收缩系数 σ 应在 (0, 1] 区间", {"sigma": sigma})
            sigma_out = sigma
            sigma_note = NOTE_SIGMA + "；当前值为用户输入，未核对"
            warnings.append("σ 为用户输入的经验常数，未核对")
        zeta = (1.0 / sigma_out - 1.0) ** 2
        zeta_text = "ζ = (1/σ − 1)²，σ 为缩脉收缩系数（经验常数）"
        zeta_source = "公式推导（σ 为经验常数）"
    elif fitting == "gradual_expansion":
        require(k is not None, "K_REQUIRED", "渐扩管 K 必填、无默认值，请按手册按扩张角取值", {"fitting": fitting})
        require(k > 0.0, "K_INVALID", "K 必须大于 0", {"k": k})
        k_out, k_note = k, NOTE_K
        zeta = k * (1.0 - a1 / a2) ** 2
        zeta_text = "ζ = K·(1 − A₁/A₂)²（公式形式 = 突扩式 × K，K 按手册按扩张角取值）"
        zeta_source = "公式推导（K 为用户输入）"
    elif fitting == "gradual_contraction":
        require(k is not None, "K_REQUIRED", "渐缩管 K 必填、无默认值，请按手册按扩张角取值", {"fitting": fitting})
        require(k > 0.0, "K_INVALID", "K 必须大于 0", {"k": k})
        k_out, k_note = k, NOTE_K
        zeta = k * (1.0 - a2 / a1) ** 2
        zeta_text = "ζ = K·(1 − A₂/A₁)²（公式形式 = 突扩式 × K，K 按手册按扩张角取值）"
        zeta_source = "公式推导（K 为用户输入）"
    else:  # custom
        require(zeta is not None, "CUSTOM_ZETA_REQUIRED", "自定义构件需给定局部阻力系数 ζ", {"fitting": fitting})
        require(zeta >= 0.0, "CUSTOM_ZETA_INVALID", "局部阻力系数 ζ 不能为负", {"zeta": zeta})
        require(source_note is not None and source_note.strip() != "", "CUSTOM_SOURCE_REQUIRED",
                "自定义构件需填写出处备注 source_note")
        note_out = source_note.strip()
        zeta_text = f"ζ 为用户直接给定（出处：{note_out}）"
        zeta_source = NOTE_USER
        warnings.append(f"ζ 与动压基准断面为用户数据，未核对（{note_out}）")

    # ρ：用户指定优先，否则按介质物性
    if rho_kgm3 is not None:
        require(rho_kgm3 > 0, "RHO_NONPOSITIVE", "密度必须大于 0", {"rho_kgm3": rho_kgm3})
        rho, rho_source = rho_kgm3, "用户指定"
        warnings.append("密度为用户指定值，未使用介质物性模型")
    elif medium == "air":
        rho, rho_source = air_properties(t_c, p_pa)["rho_kgm3"], "core.fluid.air_properties（理想气体）"
    else:
        rho, rho_source = water_properties(t_c, p_pa)["rho_kgm3"], "core.water_pipe.water_properties（IAPWS-IF97）"
    fluid = {"medium": medium, "rho_kgm3": rho, "rho_source": rho_source, "t_c": t_c, "p_pa": p_pa}

    # 动压与局部阻力（基准断面）
    dynamic = rho * v_ref * v_ref / 2.0
    loss = zeta * dynamic

    if fitting == "custom":
        ref_desc = f"{'断面1' if ref_section == 'section1' else '断面2'}（用户指定基准断面）"
    elif fitting in _EXPANSIONS:
        ref_desc = "断面1（上游小断面）"
    else:
        ref_desc = "断面2（下游小断面）"

    return {
        "fitting": fitting,
        "fitting_label": FITTINGS[fitting],
        "medium": medium,
        "q_m3s": q,
        "section1": {**s1, "v_mps": v1},
        "section2": {**s2, "v_mps": v2},
        "fluid": fluid,
        "ref_section": ref_section,
        "ref_description": ref_desc,
        "v_ref_mps": v_ref,
        "dynamic_pressure_pa": dynamic,
        "zeta": zeta,
        "zeta_source": zeta_source,
        "sigma": sigma_out,
        "sigma_note": sigma_note,
        "k": k_out,
        "k_note": k_note,
        "source_note": note_out,
        "loss_pa": loss,
        "formula": f"{zeta_text}；Z = ζ·ρ·v²/2，v 为{ref_desc}风速；A₁·v₁ = A₂·v₂ = Q",
        "warnings": warnings,
        "source": SOURCE_LOCAL,
    }
