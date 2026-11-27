"""局部阻力计算器：只做公式层，不录表（突然扩大/缩小、渐扩/渐缩管、自定义构件）。

不新建 ζ 数据文件：数值只来自内置推导公式与用户手填（后者标注"用户数据，未核对"）。
全部 SI 单位：m, m/s, m3/s, Pa, kg/m3。连续性 A₁·v₁ = A₂·v₂ = Q，
局部阻力 Z = ζ·ρ·v²/2，v 为动压基准断面风速。
"""

from __future__ import annotations

import math

from .errors import require
from .fluid import air_properties
from .water_pipe import water_properties

FITTINGS = {
    "sudden_expansion": "突然扩大",
    "sudden_contraction": "突然缩小",
    "gradual_expansion": "渐扩管",
    "gradual_contraction": "渐缩管",
    "custom": "自定义构件",
}
SHAPES = {"round", "rect"}
SECTION_KEYS = {"section1", "section2"}
DEFAULT_SIGMA = 0.62  # 锐缘缩脉收缩系数经典经验常数

SOURCE_LOCAL = "公式推导，无查表数据；σ/K/ζ 为用户输入"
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
) -> dict:
    """局部阻力：ζ 按内置公式或用户手填，Z = ζ·ρ·v²/2（v 为动压基准断面风速）。

    输入模式参考 duct_friction：给 q_m3s 由基准断面算 v，或直接给基准断面风速
    v_mps 反推 Q。基准断面：扩类为断面1（上游小断面），缩类为断面2（下游小断面），
    custom 由用户经 ref_section 选择。
    """
    require(fitting in FITTINGS, "FITTING_INVALID", f"构件类型应为 {' / '.join(FITTINGS)}", {"fitting": fitting})
    require(medium in {"air", "water"}, "MEDIUM_INVALID", "介质应为 air 或 water", {"medium": medium})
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
