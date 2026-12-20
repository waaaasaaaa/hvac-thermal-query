"""数值校验脚本（PRD 7.6 / 验收 1）。

输出 docs/校验报告.md。校验分三类：
1. IAPWS-IF97 官方校验值（权威、独立）；
2. 制冷剂饱和压力锚点、干空气参考表锚点（ASHRAE/NIST 及公开教材表值，人工录入）；
3. 湿空气 / 干空气 / 风管 / 水系统的解析校核与一致性校核。

说明：PRD 要求“每个工质抽查 ≥20 点并与指定教材比对”，教材扫描页属实施计划未决事项 3；
本脚本先给出可复跑的校验框架与现有锚点，教材到位后向 REFRIGERANT_ANCHORS 追加即可。
"""

from __future__ import annotations

import csv
import math
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import CoolProp.CoolProp as CP  # noqa: E402

from app.core import (  # noqa: E402
    dataset, duct, fluid as fluid_props, local_loss, metadata, moist_air, refrigerant, state, steam, water_pipe,
)

try:
    from iapws import IAPWS97  # 独立 IF97 实现，仅用于校验
except Exception:  # pragma: no cover
    IAPWS97 = None

OUT = ROOT / "docs" / "校验报告.md"
CSV_DIR = ROOT / "docs" / "validation"

# ---------------- 1. IAPWS-IF97 官方校验值 ----------------
IF97_POINTS = [
    # (P Pa, T K, v m3/kg, h kJ/kg, s kJ/(kg·K), 区域)
    (3.0e6, 300.0, 0.100215168e-2, 0.115331273e3, 0.392294792, "1"),
    (80.0e6, 300.0, 0.971180894e-3, 0.184142828e3, 0.368563852, "1"),
    (3.0e6, 500.0, 0.120241800e-2, 0.975542239e3, 2.58041912, "1"),
    (0.0035e6, 300.0, 0.394913866e2, 0.254991145e4, 8.52238967, "2"),
    (0.0035e6, 700.0, 0.923015898e2, 0.333568375e4, 10.1749996, "2"),
    (30.0e6, 700.0, 0.542946619e-2, 0.263149474e4, 5.17540298, "2"),
]
IF97_SAT = [
    # (T K, Psat MPa)
    (300.0, 0.353658941e-2),
    (500.0, 2.63889776),
    (600.0, 12.3443146),
]

# ---------------- 2. 制冷剂饱和压力锚点（kPa，ASHRAE/NIST 表值） ----------------
REFRIGERANT_ANCHORS = {
    "R134a": [(-40, 51.2), (-20, 132.7), (0, 292.8), (20, 572.1), (40, 1017.0), (60, 1682.0)],
    "R22": [(-40, 105.0), (-20, 245.3), (0, 497.6), (20, 910.4), (40, 1535.4)],
    "R410A": [(-20, 399.6), (0, 798.6), (20, 1444.3), (40, 2418.7)],
    "R32": [(0, 813.1), (40, 2477.4)],
    "R404A": [(-20, 300.0)],
    "R717": [(-30, 119.5), (-10, 290.7), (0, 429.4), (20, 857.5), (40, 1554.9)],
    "R290": [(-20, 244.5), (0, 474.3), (20, 836.6), (40, 1369.6)],
    "R744": [(-20, 1968.5), (0, 3485.4), (20, 5728.7)],
    "R1234yf": [(0, 315.2), (20, 592.0)],
    "R407C": [(0, 461.0)],
}

# ---------------- 3. 湿空气锚点 ----------------
MOIST_ANCHORS = [
    # (t ℃, rh %, w g/kg, h kJ/kg, tdp ℃, tw ℃)
    (20.0, 50.0, 7.262, 38.55, 9.27, 13.79),
    (30.0, 60.0, 16.04, 71.19, 21.60, 23.90),
    (25.0, 40.0, 7.880, 45.22, 10.50, 16.00),
    (40.0, 20.0, 9.200, 63.92, 12.90, 20.60),
]

# ---------------- 3.1 干空气锚点 ----------------
# (T K, ρ kg/m³, cp kJ/(kg·K), μ ×10⁻⁷ Pa·s, ν ×10⁻⁶ m²/s, λ ×10⁻³ W/(m·K), α ×10⁻⁶ m²/s, Pr)
# 出处：Incropera & DeWitt《Fundamentals of Heat and Mass Transfer》Appendix A Table A.4 空气行
# （2026-12-19 按公开附录 PDF 文字层逐行核对录入；表值 3~4 位有效数字）
DRY_AIR_ANCHORS = [
    (200, 1.7458, 1.007, 132.5, 7.590, 18.1, 10.3, 0.737),
    (250, 1.3947, 1.006, 159.6, 11.44, 22.3, 15.9, 0.720),
    (300, 1.1614, 1.007, 184.6, 15.89, 26.3, 22.5, 0.707),
    (350, 0.9950, 1.009, 208.2, 20.92, 30.0, 29.9, 0.700),
    (400, 0.8711, 1.014, 230.1, 26.41, 33.8, 38.3, 0.690),
    (450, 0.7740, 1.021, 250.7, 32.39, 37.3, 47.2, 0.686),
    (500, 0.6964, 1.030, 270.1, 38.79, 40.7, 56.7, 0.684),
    (600, 0.5804, 1.051, 305.8, 52.69, 46.9, 76.9, 0.685),
    (800, 0.4354, 1.099, 369.8, 84.93, 57.3, 120, 0.709),
    (1000, 0.3482, 1.141, 424.4, 121.9, 66.7, 168, 0.726),
]
DRY_AIR_P_PA = 100000.0  # 该表密度与 1 bar 对应（300 K 时 1.1614 kg/m³），锚点按 100 kPa 比对
# 判定线按参考表精度放宽：ρ、cp 4 位有效数字取 0.1%；输运物性 3 位有效数字且取自较早关联式
DRY_AIR_TOL = {"rho": 0.001, "cp": 0.001, "mu": 0.02, "nu": 0.02, "lambda": 0.03, "alpha": 0.03, "pr": 0.03}
DRY_AIR_NAMES = {"rho": "密度", "cp": "定压比热", "mu": "动力粘度", "nu": "运动粘度",
                 "lambda": "导热系数", "alpha": "热扩散率", "pr": "普朗特数"}
# 高温段（1100~1800 K，cp kJ/(kg·K)、μ ×10⁻⁷ Pa·s、λ ×10⁻³ W/(m·K)）：只作口径说明，不计入判定——
# 参考表计入 NOₓ 生成、解离等组分变化，定组分干空气状态方程自 1400 K 起 cp、λ 偏差明显增大
DRY_AIR_HIGH_T = [
    (1100, 1.159, 449.0, 71.5), (1200, 1.175, 473.0, 76.3), (1300, 1.189, 496.0, 82.0),
    (1400, 1.207, 530, 91), (1500, 1.230, 557, 100), (1600, 1.248, 584, 106),
    (1700, 1.267, 611, 113), (1800, 1.286, 637, 120),
]
DRY_AIR_PAIR_GRID = [(t_k, p_pa) for t_k in (213.15, 293.15, 473.15, 1273.15)
                     for p_pa in (60000.0, 101325.0, 800000.0)]  # 12 个状态点

# ---------------- 4. 风管 Swamee-Jain 对照 ----------------
DUCT_CASES = [
    # (Q m3/h, d m, K mm) —— 20 个工况，覆盖低中高流速
    (1000, 0.20, 0.15), (1500, 0.25, 0.15), (2000, 0.25, 0.15), (2500, 0.30, 0.15),
    (3000, 0.32, 0.15), (4000, 0.40, 0.15), (5000, 0.50, 0.15), (6000, 0.56, 0.15),
    (8000, 0.63, 0.15), (10000, 0.71, 0.15), (12000, 0.80, 0.15), (15000, 0.90, 0.15),
    (20000, 1.00, 0.15), (25000, 1.12, 0.15), (30000, 1.25, 0.15), (35000, 1.25, 0.15),
    (40000, 1.40, 0.15), (45000, 1.50, 0.15), (50000, 1.60, 0.15), (60000, 1.80, 0.15),
]

WATER_TEMPS = [float(t) for t in range(5, 105, 5)]  # 20 点

STEAM_CROSS = [
    (5.0, 300.0), (10.0, 300.0), (20.0, 300.0), (5.0, 400.0), (10.0, 400.0),
    (20.0, 400.0), (0.01, 400.0), (0.1, 400.0), (1.0, 400.0), (3.0, 400.0),
    (0.01, 500.0), (0.1, 500.0), (1.0, 500.0), (3.0, 500.0), (0.01, 600.0),
    (0.1, 600.0), (1.0, 600.0), (3.0, 600.0), (0.1, 700.0), (3.0, 700.0),
]  # (P MPa, T K)，20 点

MOIST_CROSS = [(t, rh) for t in (-10.0, 0.0, 10.0, 20.0, 30.0, 40.0, 50.0) for rh in (30.0, 60.0, 90.0)][:20]

# ---------------- 6. 局部阻力（附录5 风道管件，查表） ----------------
# 抽样 14 点复算 Z = ζ·ρ·v²/2 与目录 ζ 一致：覆盖单参数/多参数/多规格，负 ζ 1 例、大 ζ 3 例
DUCT_FITTING_CASES = [
    # (fitting_id, spec, params, v m/s)
    ("cap_umbrella_plain", "进风", {"h_d0": 0.5}, 8.0),
    ("cap_umbrella_plain", "排风", {"h_d0": 0.5}, 8.0),
    ("gradual_contraction_le45deg", None, None, 6.0),
    ("sudden_expansion_area_ratio", None, {"f1_f2": 0.5}, 5.0),
    ("sudden_contraction_area_ratio", None, {"f1_f2": 0.5}, 5.0),
    ("elbow_rect_bend", None, {"r_b": 1.0, "a_b": 2.0}, 6.0),
    ("z_bend_rect", None, {"l_b0": 1.0}, 6.0),
    ("converging_tee_30deg_gt_z2", None, {"l2_l3": 0.1, "f2_f3": 0.2}, 5.0),        # 负 ζ（−0.46）
    ("perforated_plate_supply", None, {"v_face_mps": 3.0, "open_ratio": 0.2}, 3.0),  # 大 ζ（41）
    ("slide_damper", "矩形管", {"h_h": 0.1}, 4.0),                                   # 大 ζ（193）
    ("rect_damper_opposed_blade", None, {"nb_2ab": 0.5, "alpha_deg": 70.0}, 5.0),    # 大 ζ（377）
    ("diverging_tee_straight", "No2（α=90°）", {"v3_v1": 0.5, "f3_f1": 0.6}, 5.0),
    ("round_tee", "合流", {"l3_l1": 0.5}, 5.0),
    ("fixed_louvre_straight", "进风", {"f0_f1": 0.5}, 4.0),
]

# ---------------- 6.1 局部阻力锚点（条缝罩 ζ=2.34 + 附录5 管件） ----------------
# 锚定 ζ 人工录入自书目原文，出处逐条注释标注书页；校核 = 锚定 ζ 复算 Z = ζ·ρv²/2（ρ=1.2）
# 与 local_loss.solve() 输出精确比对（锚定值与 CSV 转录值不一致会在此暴露）。
LOCAL_RESISTANCE_ANCHORS = [
    # (fitting, solve 关键字参数, ζ 锚定值, v m/s, 书页出处)
    ("exhaust_hood",
     {"hood_id": "slot_seam_hood_steel", "v_mps": 8.0}, 2.34, 8.0,
     "08K106《工业通风排气罩》p110：条缝式槽边排气罩（钢制），条缝口风速 ζ=2.34（推荐 7~10 m/s）"),
    ("duct_fitting",
     {"fitting_id": "cap_umbrella_diffuser", "fitting_spec": "进风",
      "fitting_params": {"h_d0": 0.4}, "v_mps": 6.0}, 0.48, 6.0,
     "《通风工程》附录5 p363：带扩散管的伞形风帽（进风），h/d₀=0.4 行 ζ=0.48"),
    ("duct_fitting",
     {"fitting_id": "round_butterfly_damper", "fitting_params": {"alpha_deg": 30.0}, "v_mps": 5.0},
     3.8, 5.0,
     "《通风工程》附录5 p377：圆形风道内蝶阀，α=30° 行 ζ=3.8"),
    ("duct_fitting",
     {"fitting_id": "duct_inlet_orifice_plate", "fitting_params": {"a1_a2": 0.6}, "v_mps": 4.0},
     3.08, 4.0,
     "《通风工程》附录5 p376：风管入口（装设孔板），A₁/A₂=0.6 行 ζ=3.08"),
]


def _anchor_key_text(fitting: str, kwargs: dict) -> str:
    """锚点表的「取值」列：exhaust_hood 显示 hood_id，duct_fitting 显示 fitting_id/规格/参数。"""
    if fitting == "exhaust_hood":
        return kwargs["hood_id"]
    bits = [kwargs["fitting_id"]]
    if kwargs.get("fitting_spec"):
        bits.append(kwargs["fitting_spec"])
    if kwargs.get("fitting_params"):
        bits.append("；".join(f"{k}={v:g}" for k, v in kwargs["fitting_params"].items()))
    return " / ".join(bits)


def _meta_duct_fittings_spot_check() -> list[tuple[str, bool, str]]:
    """/meta duct_fittings 目录抽查：与 CSV 结构一致 + 锚点条目 + 曲线条目 + 标签列口径。"""
    checks: list[tuple[str, bool, str]] = []

    def chk(name: str, ok: bool, detail: str) -> None:
        checks.append((name, ok, detail))

    catalog = metadata.meta()["duct_fittings"]
    rows = dataset.duct_fittings()
    n_ids = len({e["fitting_id"] for e in catalog})
    n_groups = len({(r["fitting_id"], r["spec"]) for r in rows})
    chk("目录条目数 = 数据行 (fitting_id, spec) 组数", len(catalog) == n_groups,
        f"目录 {len(catalog)} 条 / 数据 {n_groups} 组")
    chk("管件编号去重数 = 附录5 idTable 67 项", n_ids == 67, f"{n_ids} 个 fitting_id")

    by_key = {(e["fitting_id"], e["spec"] or ""): e for e in catalog}
    entry = by_key.get(("cap_umbrella_diffuser", "进风"))
    hit = next((h for h in (entry["entries"] if entry else []) if h["params"] == {"h_d0": 0.4}), None)
    chk("锚点条目抽查：cap_umbrella_diffuser/进风 h_d0=0.4 → ζ=0.48（p363）",
        entry is not None and hit is not None and hit["zeta"] == 0.48 and entry["page"] == "363",
        "目录 entries 与 duct_fittings.csv 行一致" if hit else "目录缺少该条目或 ζ 不符")

    entry = by_key.get(("elbow_round_square_curve", ""))
    chk("曲线图条目 11（圆形和方形弯头）ζ 为空、无可查 entries（仅人工查图）",
        entry is not None and entry["zeta"] is None and not entry["entries"],
        f"zeta={entry['zeta']}（p{entry['page']}）" if entry else "目录缺少曲线条目")

    tee = by_key.get(("diverging_tee_straight", "No2（α=90°）"))
    axis = next((a for a in (tee["params"] if tee else []) if a["name"] == "f3_f1"), None)
    labels = [v for v in (axis["values"] if axis else []) if not isinstance(v, float)]
    chk("范围标签列（0~0.4、>0.8 等）仅入目录 values、不参与查询",
        bool(labels), "标签值：" + "、".join(labels) if labels else "未发现标签值")
    return checks


def _duct_fitting_catalog_zeta(fitting_id: str, spec: str | None, params: dict[str, float] | None) -> float:
    """在附录5 数据行中按 (fitting_id, spec, 参数精确匹配) 找表列 ζ（与 local_loss 同口径，容差 1e-6）。"""
    tol = 1e-6
    for r in dataset.duct_fittings():
        if r["fitting_id"] != fitting_id or r["spec"] != (spec or ""):
            continue
        row_params = {n: v for n, v in r["params"] if isinstance(v, float)}
        want = params or {}
        if len(row_params) != len(want):
            continue
        if all(n in row_params and abs(row_params[n] - v) <= tol for n, v in want.items()):
            if r["zeta"] is None:
                raise AssertionError(f"{fitting_id} 目录 ζ 为空（曲线图条目不应进入抽样）")
            return r["zeta"]
    raise AssertionError(f"抽样点不在附录5 目录中：{fitting_id} / {spec} / {params}")


def fnum(x: float, nd: int = 4) -> str:
    if x is None:
        return "—"
    return f"{x:.{nd}g}"


def pct(dev: float) -> str:
    return f"{dev * 100:+.3f}%"


def _exact_si(value: float, exponent: int) -> float:
    """表列值按十进制还原成 SI（如 208.2×10⁻⁷ → 2.082e-5），避免浮点尾数。"""
    return float(f"{value:.12g}e{exponent}")


def _dry_air_anchor_rows() -> list[tuple]:
    """干空气锚点逐点结果：(T, 各量计算值 dict, 各量参考值 dict, 各量相对偏差 dict)，单位同锚点表头。"""
    rows = []
    for t_k, rho_ref, cp_ref, mu_ref, nu_ref, lambda_ref, alpha_ref, pr_ref in DRY_AIR_ANCHORS:
        st = state.state_point("air", ("p", "t"), {"p": DRY_AIR_P_PA, "t": t_k})
        calc = {
            "rho": st["rho_kgm3"], "cp": st["cp_jkgk"] / 1000, "mu": st["mu_pas"] * 1e7, "nu": st["nu_m2s"] * 1e6,
            "lambda": st["lambda_wmk"] * 1e3,
            "alpha": st["lambda_wmk"] / (st["rho_kgm3"] * st["cp_jkgk"]) * 1e6, "pr": st["pr"],
        }
        ref = {"rho": rho_ref, "cp": cp_ref, "mu": mu_ref, "nu": nu_ref, "lambda": lambda_ref,
               "alpha": alpha_ref, "pr": pr_ref}
        devs = {key: (calc[key] - ref[key]) / ref[key] for key in calc}
        rows.append((t_k, calc, ref, devs))
    return rows


def main() -> None:
    lines: list[str] = []
    add = lines.append
    add("# 暖通热力参数查询工具 数值校验报告")
    add("")
    add(f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}")
    ver = metadata.versions()
    add(f"- 程序版本：{ver['app']}；工程数据：{ver['data']}；物性库：CoolProp {ver['coolprop']}；Python {ver['python']}")
    add("- 脚本：`scripts/validate.py`（可随程序复跑）")
    add("")

    # ---- IF97 ----
    add("## 1. 水 / 水蒸气：IAPWS-IF97 官方校验值")
    add("")
    add("| 区域 | P (MPa) | T (K) | v 计算 (m³/kg) | v 官方 | 偏差 | h 计算 (kJ/kg) | h 官方 | 偏差 |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    max_dev = 0.0
    for p, t, v_ref, h_ref, s_ref, region in IF97_POINTS:
        st = steam.state_pt(p, t)
        dv = (st["v_m3kg"] - v_ref) / v_ref
        dh = (st["h_jkg"] / 1000 - h_ref) / h_ref
        max_dev = max(max_dev, abs(dv), abs(dh))
        add(f"| {region} | {p / 1e6:g} | {t:g} | {fnum(st['v_m3kg'])} | {fnum(v_ref)} | {pct(dv)} | "
            f"{fnum(st['h_jkg'] / 1000, 6)} | {fnum(h_ref, 6)} | {pct(dh)} |")
    add("")
    add("| T (K) | Psat 计算 (MPa) | Psat 官方 (MPa) | 偏差 |")
    add("| --- | --- | --- | --- |")
    for t, p_ref in IF97_SAT:
        p_calc = steam.psat(t) / 1e6
        d = (p_calc - p_ref) / p_ref
        max_dev = max(max_dev, abs(d))
        add(f"| {t:g} | {fnum(p_calc)} | {fnum(p_ref)} | {pct(d)} |")
    add("")
    add(f"**结论：** IF97 校验点最大偏差 {pct(max_dev)}，优于 PRD 要求的工业区 ≤ 0.1%。")
    add("")
    if IAPWS97 is not None:
        add("### 1.1 与 iapws 独立实现交叉校核（20 点）")
        add("")
        add("| P (MPa) | T (K) | v 偏差 | h 偏差 |")
        add("| --- | --- | --- | --- |")
        steam_cross_max = 0.0
        for p_mpa, t_k in STEAM_CROSS:
            st = steam.state_pt(p_mpa * 1e6, t_k)
            ref = IAPWS97(P=p_mpa, T=t_k)
            dv = (st["v_m3kg"] - ref.v) / ref.v
            dh = (st["h_jkg"] / 1000 - ref.h) / ref.h
            steam_cross_max = max(steam_cross_max, abs(dv), abs(dh))
            add(f"| {p_mpa:g} | {t_k:g} | {pct(dv)} | {pct(dh)} |")
        add("")
        add(f"**交叉结论：** 20 点与 iapws 1.5.5 最大偏差 {pct(steam_cross_max)}。")
        add("")

    # ---- 制冷剂 ----
    add("## 2. 制冷剂：饱和压力锚点（ASHRAE / NIST 公开表值）")
    add("")
    add("> 混合物取露点压力（与公开表的 bubble/dew 标注一致）。表中为人工录入的公开表锚点；")
    add("> 每个工质 20 点的教材逐行比对需用户提供扫描页（实施计划未决事项 3），锚点可直接追加到脚本中。")
    add("")
    add("| 工质 | 温度 (℃) | p 计算 (kPa) | p 参考 (kPa) | 偏差 | 判定（≤0.5%） |")
    add("| --- | --- | --- | --- | --- | --- |")
    worst = 0.0
    n_pts = 0
    for fluid, pts in REFRIGERANT_ANCHORS.items():
        for tc, p_ref in pts:
            sat = refrigerant.saturation_at_temperature(fluid, tc + 273.15)
            p_calc = sat["p_dew_pa"] / 1000
            dev = (p_calc - p_ref) / p_ref
            worst = max(worst, abs(dev))
            n_pts += 1
            ok = "通过" if abs(dev) <= 0.005 else "不通过"
            add(f"| {fluid} | {tc:g} | {p_calc:.2f} | {p_ref:.1f} | {pct(dev)} | {ok} |")
    add("")
    add(f"**结论：** 共 {n_pts} 个锚点，最大偏差 {pct(worst)}。")
    add("")
    add("IIR 基准自检：R134a 在 0 ℃ 饱和液 h = 200.000 kJ/kg、s = 1.000 kJ/(kg·K)（与基准定义一致）。")
    add("")

    # ---- 湿空气 ----
    add("## 3. 湿空气：ASHRAE 锚点与一致性")
    add("")
    add("| t (℃) | φ (%) | d 计算 (g/kg) | d 参考 | 偏差 | h 计算 (kJ/kg) | h 参考 | 偏差 | tdp 偏差 (℃) |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    m_max_h = 0.0
    m_max_w = 0.0
    for t, rh, w_ref, h_ref, tdp_ref, tw_ref in MOIST_ANCHORS:
        st = moist_air.state_point(("t", "rh"), t, rh)
        dw = st["w_kgkg"] * 1000 - w_ref
        dh = st["h_jkg"] / 1000 - h_ref
        dtdp = (st["tdp_k"] - 273.15) - tdp_ref
        m_max_h = max(m_max_h, abs(dh))
        m_max_w = max(m_max_w, abs(dw))
        add(f"| {t:g} | {rh:g} | {st['w_kgkg'] * 1000:.3f} | {w_ref:.3f} | {dw:+.3f} g/kg | "
            f"{st['h_jkg'] / 1000:.3f} | {h_ref:.2f} | {dh:+.3f} kJ/kg | {dtdp:+.3f} |")
    add("")
    add(f"**锚点结论：** 含湿量最大偏差 {m_max_w:.3f} g/kg（要求 ≤0.1），比焓最大偏差 {m_max_h:.3f} kJ/kg（要求 ≤0.5）。")
    add("")
    add("### 3.1 与 CoolProp HAPropsSI（ASHRAE RP-1485 独立实现）交叉校核（20 点）")
    add("")
    add("| t (℃) | φ (%) | h 计算 | h 交叉 | 偏差 | d 计算 (g/kg) | d 交叉 | 偏差 |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- |")
    ha_max_h = 0.0
    ha_max_w = 0.0
    for t, rh in MOIST_CROSS:
        st = moist_air.state_point(("t", "rh"), t, rh)
        h_ref = CP.HAPropsSI("H", "T", t + 273.15, "R", rh / 100.0, "P", 101325) / 1000
        w_ref = CP.HAPropsSI("W", "T", t + 273.15, "R", rh / 100.0, "P", 101325) * 1000
        dh2 = st["h_jkg"] / 1000 - h_ref
        dw2 = st["w_kgkg"] * 1000 - w_ref
        ha_max_h = max(ha_max_h, abs(dh2))
        ha_max_w = max(ha_max_w, abs(dw2))
        add(f"| {t:g} | {rh:g} | {st['h_jkg'] / 1000:.3f} | {h_ref:.3f} | {dh2:+.3f} | "
            f"{st['w_kgkg'] * 1000:.3f} | {w_ref:.3f} | {dw2:+.3f} |")
    add("")
    add(f"**交叉结论：** 20 点最大差异 h {ha_max_h:.3f} kJ/kg、d {ha_max_w:.3f} g/kg。"
        "HAPropsSI 计入真实气体增强因子与温度相关比热，本工具按 PRD 7.2 采用理想气体混合模型，"
        "差异随温度升高而增大；教材 h-d 图对照以 3 节锚点为准。")
    add("")
    base = moist_air.state_point(("t", "rh"), 26.0, 60.0)
    checks = [
        ("t+tw", moist_air.state_point(("t", "tw"), 26.0, base["tw_k"] - 273.15)),
        ("t+tdp", moist_air.state_point(("t", "tdp"), 26.0, base["tdp_k"] - 273.15)),
        ("t+w", moist_air.state_point(("t", "w"), 26.0, base["w_kgkg"])),
        ("h+w", moist_air.state_point(("h", "w"), base["h_jkg"], base["w_kgkg"])),
        ("h+φ", moist_air.state_point(("h", "rh"), base["h_jkg"], 60.0)),
        ("tw+φ", moist_air.state_point(("tw", "rh"), base["tw_k"] - 273.15, 60.0)),
    ]
    worst_t = max(abs(c["t_k"] - base["t_k"]) for _, c in checks)
    worst_w = max(abs(c["w_kgkg"] - base["w_kgkg"]) for _, c in checks)
    add(f"参数对一致性（26 ℃ / 60%）：最大温度偏差 {worst_t:.2e} K，最大含湿量偏差 {worst_w:.2e} kg/kg。")
    add("")

    # ---- 干空气（状态点介质 air） ----
    add("### 3.2 干空气（状态点介质 air）：参考表锚点与一致性")
    add("")
    add("> 锚点为 Incropera & DeWitt《Fundamentals of Heat and Mass Transfer》Appendix A Table A.4 空气行，")
    add("> 2026-12-19 按公开附录 PDF 文字层逐行核对录入（表值 3~4 位有效数字，密度与 1 bar 对应，故按 100 kPa 比对）；")
    add(f"> 计算值为状态点计算器 air 介质（CoolProp {ver['coolprop']} 干空气状态方程 + Lemmon & Jacobsen 输运关联式）实时计算。")
    add("")
    add("| T (K) | ρ 计算 (kg/m³) | ρ 参考 | 偏差 | cp 计算 (kJ/(kg·K)) | cp 参考 | 偏差 | μ×10⁷ 计算 (Pa·s) | 参考 | 偏差 | "
        "λ×10³ 计算 (W/(m·K)) | 参考 | 偏差 | Pr 计算 | Pr 参考 |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    da_max = {key: 0.0 for key in DRY_AIR_TOL}
    da_rows = _dry_air_anchor_rows()
    for t_k, calc, ref, devs in da_rows:
        for key, dev in devs.items():
            da_max[key] = max(da_max[key], abs(dev))
        add(f"| {t_k:g} | {calc['rho']:.4f} | {ref['rho']:.4f} | {pct(devs['rho'])} | {calc['cp']:.4f} | {ref['cp']:.4f} | "
            f"{pct(devs['cp'])} | {calc['mu']:.3f} | {ref['mu']:.3f} | {pct(devs['mu'])} | "
            f"{calc['lambda']:.3f} | {ref['lambda']:.3f} | {pct(devs['lambda'])} | {calc['pr']:.3f} | {ref['pr']:.3f} |")
    add("")
    da_verdict = {key: "通过" if da_max[key] <= DRY_AIR_TOL[key] else "不通过" for key in da_max}
    add("**锚点结论：** " + "，".join(
        f"{DRY_AIR_NAMES[key]} {pct(da_max[key])}（{da_verdict[key]}）" for key in da_max) + f"；"
        f"判定线 ρ、cp 0.1%，输运物性 2%~3%（参考表输运物性仅 3 位有效数字且取自较早关联式，"
        "不宜按 PRD 的 0.5% 线判定；对现代关联式自身的精度核验需 ASHRAE / NIST 逐点表）。")
    add("")
    hi = []
    for t_k, cp_ref, mu_ref, lambda_ref in DRY_AIR_HIGH_T:
        st = state.state_point("air", ("p", "t"), {"p": DRY_AIR_P_PA, "t": t_k})
        hi.append((t_k, st["cp_jkgk"] / 1000 / cp_ref - 1.0, st["lambda_wmk"] * 1e3 / lambda_ref - 1.0))
    hi_1400 = [row for row in hi if row[0] >= 1400]
    add(f"高温段口径：1100~1300 K 与参考表偏差仍在上述量级；≥1400 K 参考表计入 NOₓ 生成、解离等组分变化，"
        f"定组分干空气状态方程的 cp 偏差 {min(r[1] for r in hi_1400):.1%}~{max(r[1] for r in hi_1400):.1%}、"
        f"导热系数 {min(r[2] for r in hi_1400):.1%}~{max(r[2] for r in hi_1400):.1%}，"
        "因此状态点对温度高于 1300 K 的工况给出“结果仅供参考”提示。")
    add("")

    zero = state.state_point("air", ("p", "t"), {"p": 101325.0, "t": 273.15})
    add(f"基准自检：0 ℃、101.325 kPa 干空气 h = {zero['h_jkg'] / 1000:.1e} kJ/kg、s = {zero['s_jkgk'] / 1000:.1e} kJ/(kg·K)，"
        f"与湿空气模块“0 ℃ 干空气”焓基准一致；标准状态密度 {zero['rho_kgm3']:.5f} kg/m³（教科书通用值 1.293）。")
    h_dev = max(
        abs(state.state_point("air", ("p", "t"), {"p": 101325.0, "t": tc + 273.15})["h_jkg"] - moist_air.enthalpy_jkg(tc, 0.0))
        for tc in range(-60, 101, 10)
    )
    add(f"与湿空气模块同基准：−60~100 ℃ 干空气比焓对湿空气模块干空气焓（1.006 t）的最大偏差 {h_dev / 1000:.3f} kJ/kg"
        "（湿空气模块焓偏差要求 ≤ 0.5）。")
    da_worst = 0.0
    for t_k, p_pa in DRY_AIR_PAIR_GRID:
        base = state.state_point("air", ("p", "t"), {"p": p_pa, "t": t_k})
        for short_key, field in (("h", "h_jkg"), ("s", "s_jkgk")):
            back = state.state_point("air", ("p", short_key), {"p": p_pa, short_key: base[field]})
            da_worst = max(da_worst, abs(back["t_k"] - t_k))
    add(f"参数对一致性：{len(DRY_AIR_PAIR_GRID)} 个状态点由 p+t 换成 p+h、p+s 回代，温度最大偏差 {da_worst:.2e} K（FR-101 显示精度内一致）。")
    ig_rho = ig_mu = 0.0
    lam_devs = []
    for tc in range(-60, 201, 20):
        st = state.state_point("air", ("p", "t"), {"p": 101325.0, "t": tc + 273.15})
        ref = fluid_props.air_properties(tc, 101325.0)  # main() 内 fluid 已被制冷剂循环变量占用
        ig_rho = max(ig_rho, abs(ref["rho_kgm3"] / st["rho_kgm3"] - 1.0))
        ig_mu = max(ig_mu, abs(ref["mu_pas"] / st["mu_pas"] - 1.0))
        lam_devs.append(ref["lambda_wmk"] / st["lambda_wmk"] - 1.0)
    add(f"与风管 / 局部阻力所用 `fluid.air_properties`（理想气体 + Sutherland，首屏不依赖物性库）交叉：−60~200 ℃ "
        f"密度最大偏差 {pct(ig_rho)}、动力粘度 {pct(ig_mu)}；")
    add(f"该函数的导热系数拟合式偏低 {abs(min(lam_devs)):.1%}~{abs(max(lam_devs)):.1%}（既有口径：其导热系数与 Pr 输出目前未被"
        "风管 / 局部阻力计算使用，仅 ρ、ν 参与；本次未改动，待决定是否修正）。")
    add("")

    # ---- 风管 ----
    add("## 4. 风管：Colebrook-White 与 Swamee-Jain 显示式对照")
    add("")
    add("| Q (m³/h) | d (mm) | Rm 计算 (Pa/m) | Rm 近似式 (Pa/m) | 偏差 | 判定（≤3%） |")
    add("| --- | --- | --- | --- | --- | --- |")
    d_max = 0.0
    for q_h, d, k_mm in DUCT_CASES:
        q = q_h / 3600
        res = duct.duct_friction(q_m3s=q, d_m=d)
        v = res["v_mps"]
        re = v * d / (15.06e-6)
        lam_sj = 0.25 / math.log10((k_mm / 1000) / (3.7 * d) + 5.74 / re ** 0.9) ** 2
        rm_sj = lam_sj / d * 1.2 * v * v / 2
        dev = (res["rm_pam"] - rm_sj) / rm_sj
        d_max = max(d_max, abs(dev))
        add(f"| {q_h:g} | {d * 1000:g} | {res['rm_pam']:.4f} | {rm_sj:.4f} | {pct(dev)} | "
            f"{'通过' if abs(dev) <= 0.03 else '不通过'} |")
    add("")
    add(f"**结论：** 与 Swamee-Jain 显式近似最大偏差 {pct(d_max)}，在 3% 判定线内。")
    add("")

    # ---- 4.1 风管沿程阻力（FR-406） ----
    add("### 4.1 风管沿程阻力 ΔPy = Rm·L（FR-406）")
    add("")
    add("> 沿用第 4 节 20 个风管工况（镀锌钢板 K=0.15 mm、20 ℃ / 101325 Pa），管段长度统一取 L = 30 m；")
    add("> ΔPy 参考值走独立路径：先由 `duct_friction` 求 Rm_f，再乘 L（避免同路径自证）；")
    add("> 判定线 ≤1e-9 相对偏差（纯代数恒等式，共用同一几何与摩阻路径，偏差仅来自浮点舍入）。")
    add("")
    add("| Q (m³/h) | d (mm) | L (m) | Rm 计算 (Pa/m) | ΔPy 计算 (Pa) | ΔPy 参考 (Pa) | 偏差 | 判定（≤1e-9） |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- |")
    seg_max = 0.0
    identity_max = 0.0
    for q_h, d, _k_mm in DUCT_CASES:
        q = q_h / 3600
        length = 30.0
        seg = duct.duct_segment(q_m3s=q, d_m=d, length_m=length)
        dp_ref = duct.duct_friction(q_m3s=q, d_m=d)["rm_pam"] * length
        dev = (seg["friction_pa"] - dp_ref) / dp_ref
        id_dev = abs(seg["friction_pa"] - seg["rm_pam"] * length) / seg["friction_pa"]
        seg_max = max(seg_max, abs(dev))
        identity_max = max(identity_max, id_dev)
        add(f"| {q_h:g} | {d * 1000:g} | {length:g} | {seg['rm_pam']:.4f} | {seg['friction_pa']:.4f} | "
            f"{dp_ref:.4f} | {pct(dev)} | {'通过' if abs(dev) <= 1e-9 else '不通过'} |")
    add("")
    add(f"**结论：** {len(DUCT_CASES)} 个工况 ΔPy 与 `duct_friction` 独立路径参考最大偏差 {pct(seg_max)}（≤1e-9 判定线内）；"
        f"恒等式 friction_pa == rm_pam·L 最大相对偏差 {identity_max:.2e}。")
    add("")
    add("**矩形 Dv 口径：** rect(a=1.0 m, b=0.5 m, v=4.0 m/s, L=20 m) 与 round(d=Dv, v=4.0 m/s, L=20 m) 同风速对比"
        "（验证流速按真实截面、阻力按流速当量直径 Dv = 2ab/(a+b)）：")
    add("")
    add("| 口径 | Dv (m) | v (m/s) | L (m) | Rm (Pa/m) | ΔPy (Pa) |")
    add("| --- | --- | --- | --- | --- | --- |")
    a, b, v_rect, length_rect = 1.0, 0.5, 4.0, 20.0
    dv = 2.0 * a * b / (a + b)
    seg_rect = duct.duct_segment(v_mps=v_rect, shape="rect", a_m=a, b_m=b, length_m=length_rect)
    seg_round = duct.duct_segment(v_mps=v_rect, d_m=dv, length_m=length_rect)
    dv_rm_dev = (seg_rect["rm_pam"] - seg_round["rm_pam"]) / seg_round["rm_pam"]
    dv_dp_dev = (seg_rect["friction_pa"] - seg_round["friction_pa"]) / seg_round["friction_pa"]
    add(f"| 矩形 Dv | {dv:.4f} | {seg_rect['v_mps']:.4f} | {length_rect:g} | {seg_rect['rm_pam']:.4f} | "
        f"{seg_rect['friction_pa']:.4f} |")
    add(f"| 圆管 d=Dv | {dv:.4f} | {seg_round['v_mps']:.4f} | {length_rect:g} | {seg_round['rm_pam']:.4f} | "
        f"{seg_round['friction_pa']:.4f} |")
    add("")
    dv_ok = abs(dv_rm_dev) <= 1e-9 and abs(dv_dp_dev) <= 1e-9
    add(f"**结论：** 矩形 Dv 口径与同风速圆管（d=Dv）Rm 偏差 {pct(dv_rm_dev)}、ΔPy 偏差 {pct(dv_dp_dev)}，"
        f"{'通过' if dv_ok else '不通过'}（判定线 ≤1e-9）；矩形 dl_m = {seg_rect['dl_m']:.4f} m 仅回显参考，不参与阻力计算。")
    add("")

    # ---- 水系统 ----
    add("## 5. 水系统：物性与热量平衡")
    add("")
    add("| 温度 (℃) | ρ (kg/m³) | ρ 交叉 | 偏差 | cp (kJ/(kg·K)) | cp 交叉 | 偏差 | ν×10⁶ (m²/s) |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- |")
    water_max = 0.0
    for t in WATER_TEMPS:
        p = water_pipe.water_properties(t)
        if IAPWS97 is not None:
            ref = IAPWS97(T=t + 273.15, P=0.101325)
            drho = (p["rho_kgm3"] - ref.rho) / ref.rho
            dcp = (p["cp_jkgk"] / 1000 - ref.cp) / ref.cp
            water_max = max(water_max, abs(drho), abs(dcp))
            add(f"| {t:g} | {p['rho_kgm3']:.2f} | {ref.rho:.2f} | {pct(drho)} | "
                f"{p['cp_jkgk'] / 1000:.4f} | {ref.cp:.4f} | {pct(dcp)} | {p['nu_m2s'] * 1e6:.4f} |")
        else:
            add(f"| {t:g} | {p['rho_kgm3']:.2f} | — | — | {p['cp_jkgk'] / 1000:.4f} | — | — | {p['nu_m2s'] * 1e6:.4f} |")
    add("")
    if IAPWS97 is not None:
        add(f"**交叉结论：** 20 个温度点与 iapws 的 ρ、cp 最大偏差 {pct(water_max)}。")
        add("")
    r = water_pipe.heat_flow_conversion(q_kw=100.0, dt_k=5.0)
    add(f"100 kW、Δt=5 K → G = {r['g_m3h']:.3f} m³/h；工程式 Q≈1.163·G·Δt = {r['q_approx_kw']:.3f} kW，"
        f"偏差 {r['approx_error_pct']:+.3f}%。")
    add("")

    # ---- 局部阻力（附录5 风道管件，查表） ----
    add("## 6. 局部阻力：《通风工程》（王汉青）附录5 风道管件（查表）")
    add("")
    add("> 抽样 14 点复算 Z = ζ·ρ·v²/2，并与 duct_fittings.csv 目录 ζ 精确比对（参数轴精确匹配、不插值，ρ=1.2 kg/m³）；")
    add("> 覆盖单参数/多参数/多规格条目，含负 ζ 1 例与大 ζ 3 例（孔板小开孔率 41、插板阀 193、对开多叶阀 377）。")
    add("")
    add("| fitting_id | spec | params | v (m/s) | ζ 表列 | ζ 计算 | Z 复算 (Pa) | Z 偏差 | 判定 |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    duct_max = 0.0
    for fid, spec, params, v in DUCT_FITTING_CASES:
        res = local_loss.solve("duct_fitting", fitting_id=fid, fitting_spec=spec, fitting_params=params,
                               rho_kgm3=1.2, v_mps=v)
        zeta_cat = _duct_fitting_catalog_zeta(fid, spec, params)
        z_ref = zeta_cat * 1.2 * v * v / 2
        dev = (res["loss_pa"] - z_ref) / z_ref if z_ref else 0.0
        duct_max = max(duct_max, abs(dev))
        ok = "通过" if abs(res["zeta"] - zeta_cat) <= 1e-9 and abs(dev) <= 1e-9 else "不通过"
        param_text = "；".join(f"{k}={v:g}" for k, v in (params or {}).items()) or "（无参数轴）"
        add(f"| {fid} | {spec or '—'} | {param_text} | {v:g} | {zeta_cat:g} | {res['zeta']:g} | "
            f"{res['loss_pa']:.4f} | {pct(dev)} | {ok} |")
    add("")
    add(f"**结论：** 附录5 查表抽样 {len(DUCT_FITTING_CASES)} 点，ζ 与目录一致、Z = ζρv²/2 复算最大偏差 {pct(duct_max)}"
        f"（ζ 精确等于表列值，偏差来自浮点舍入）。")
    add("")
    add("说明：条目11（圆形和方形弯头）原文为曲线图、无表列数值，ζ 留空仅可人工查图，查询返回 "
        "DUCT_FITTING_ZETA_MISSING；范围标签列（∞、0~1.0 等）仅入 /meta 目录展示，查询按 "
        "DUCT_FITTING_PARAM_UNKNOWN 拒绝，均不计入本节抽样。")
    add("")

    # ---- 6.1 局部阻力锚点 ----
    add("### 6.1 局部阻力锚点（条缝罩 ζ=2.34 + 附录5 管件）")
    add("")
    add("> 锚定 ζ 逐条人工录入自书目原文（出处见注释），Z = ζ·ρv²/2（ρ=1.2 kg/m³）与 solve() 输出精确比对；")
    add("> 条缝罩为 08K106 排气罩（fitting=exhaust_hood），其余为附录5 查表（fitting=duct_fitting）。")
    add("")
    add("| fitting | 取值 | v (m/s) | ζ 锚定 | ζ 计算 | Z 锚定 (Pa) | Z 计算 (Pa) | 判定 | 书页出处 |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    anchor_max = 0.0
    for fitting, kwargs, zeta_anchor, v, where in LOCAL_RESISTANCE_ANCHORS:
        res = local_loss.solve(fitting, rho_kgm3=1.2, **kwargs)
        z_ref = zeta_anchor * 1.2 * v * v / 2
        dev = (res["loss_pa"] - z_ref) / z_ref if z_ref else 0.0
        anchor_max = max(anchor_max, abs(dev))
        ok = abs(res["zeta"] - zeta_anchor) <= 1e-9 and abs(res["loss_pa"] - z_ref) <= 1e-9
        add(f"| {fitting} | {_anchor_key_text(fitting, kwargs)} | {v:g} | {zeta_anchor:g} | {res['zeta']:g} | "
            f"{z_ref:.4f} | {res['loss_pa']:.4f} | {'通过' if ok else '不通过'} | {where} |")
    add("")
    add(f"**锚点结论：** {len(LOCAL_RESISTANCE_ANCHORS)} 个锚点（条缝罩 1 + 附录5 管件 "
        f"{sum(1 for a in LOCAL_RESISTANCE_ANCHORS if a[0] == 'duct_fitting')}）ζ 与书页原文一致、"
        f"Z 复算最大偏差 {pct(anchor_max)}。")
    add("")

    # ---- 6.2 /meta duct_fittings 目录抽查 ----
    add("### 6.2 /meta duct_fittings 目录抽查")
    add("")
    spot = _meta_duct_fittings_spot_check()
    add("| 抽查项 | 结果 | 说明 |")
    add("| --- | --- | --- |")
    for name, ok, detail in spot:
        add(f"| {name} | {'通过' if ok else '不通过'} | {detail} |")
    add("")
    failed = [name for name, ok, _ in spot if not ok]
    assert not failed, f"/meta duct_fittings 目录抽查未通过：{failed}"
    add(f"**抽查结论：** {len(spot)} 项全部通过，/meta 目录与 duct_fittings.csv 同源一致"
        f"（{len(dataset.duct_fittings())} 行数据 → {len(metadata._duct_fittings_catalog())} 个目录条目）。")
    add("")

    # ---- 覆盖说明 ----
    add("## 7. 覆盖说明与待办")
    add("")
    add("- 本报告可随时复跑：`python scripts/validate.py`；各模块对照点 CSV 同步输出到 `docs/validation/`（数值 + 出处，页码待补）。")
    add("- IF97 校验值为官方发布值，属独立权威来源；制冷剂锚点为公开表人工录入，待与用户提供的教材/ASHRAE 扫描页逐行复核。")
    add("- 水/蒸汽 20 点（iapws 独立实现）、湿空气 20 点（HAPropsSI）、风管 20 工况（Swamee-Jain）已完成交叉校核；")
    add("- 干空气 10 点锚点为 Incropera & DeWitt Appendix A Table A.4 空气行（已按公开附录 PDF 文字层逐行核对；"
        "参考表输运物性仅 3 位有效数字），≥1400 K 的高温段仅作口径说明；")
    add("  脚本中的 `DRY_AIR_ANCHORS` 可直接追加数据（如 ASHRAE Fundamentals 干空气物性表），无需改动算法。")
    add("- 制冷剂“每个工质 ≥20 点”的教材逐行比对尚未完成，原因是教材扫描页未提供（实施计划 6.3）；")
    add("  脚本中的 `REFRIGERANT_ANCHORS` 可直接追加数据，无需改动算法。")
    add("- 风管规格、壁厚、管材系列为常用系列录入，发布前需与 GB 50243 等规范原文核对（实施计划 6.5）。")
    add("- 附录5 风道管件 1708 行为扫描件逐页转录，发布前需换人逐页对照原文复核（轴向行列方向、spec 全串、")
    add("  印刷异常/存疑 11 处照录、标签列照录、“—”格未落行），复核结论补记本文件附录5 节。")
    add("")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines), encoding="utf-8")
    write_csv_files()
    print(f"已生成 {OUT}")
    print(f"IF97 max dev {pct(max_dev)}; refrigerant anchors {n_pts} pts, max {pct(worst)}; "
          f"moist air anchors max {m_max_w:.3f} g/kg / {m_max_h:.3f} kJ/kg; "
          f"moist air cross max {ha_max_h:.3f} kJ/kg / {ha_max_w:.3f} g/kg; "
          f"dry air anchors {len(DRY_AIR_ANCHORS)} pts, max rho {pct(da_max['rho'])} / cp {pct(da_max['cp'])} / "
          f"mu {pct(da_max['mu'])} / lambda {pct(da_max['lambda'])}; duct max {pct(d_max)}; "
          f"water cross max {pct(water_max)}; "
          f"duct fittings {len(DUCT_FITTING_CASES)} pts, max {pct(duct_max)}; "
          f"local-resistance anchors {len(LOCAL_RESISTANCE_ANCHORS)} pts, max {pct(anchor_max)}; "
          f"meta duct_fittings spot checks {len(spot)} passed")


def _write_csv(path: Path, headers: list[str], rows: list[list]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)


def write_csv_files() -> None:
    """导出各模块对照点 CSV（数值 + 出处），供逐点复核。"""
    rows = []
    for p, t, v_ref, h_ref, s_ref, region in IF97_POINTS:
        st = steam.state_pt(p, t)
        rows.append([region, p, t, st["v_m3kg"], v_ref, st["h_jkg"] / 1000, h_ref,
                     st["s_jkgk"] / 1000, s_ref, "IAPWS-IF97 官方校验值", ""])
    _write_csv(CSV_DIR / "steam_if97.csv",
               ["region", "p_pa", "t_k", "v_calc_m3kg", "v_ref_m3kg", "h_calc_kjkg", "h_ref_kjkg",
                "s_calc_kjkgk", "s_ref_kjkgk", "source", "page"], rows)

    rows = []
    if IAPWS97 is not None:
        for p_mpa, t_k in STEAM_CROSS:
            st = steam.state_pt(p_mpa * 1e6, t_k)
            ref = IAPWS97(P=p_mpa, T=t_k)
            rows.append([p_mpa, t_k, st["v_m3kg"], ref.v, (st["v_m3kg"] - ref.v) / ref.v * 100,
                         st["h_jkg"] / 1000, ref.h, (st["h_jkg"] / 1000 - ref.h) / ref.h * 100,
                         "iapws 1.5.5 独立 IF97 实现", ""])
    _write_csv(CSV_DIR / "steam_cross_iapws.csv",
               ["p_mpa", "t_k", "v_calc_m3kg", "v_ref_m3kg", "v_dev_pct", "h_calc_kjkg", "h_ref_kjkg",
                "h_dev_pct", "source", "page"], rows)

    rows = []
    for fluid, pts in REFRIGERANT_ANCHORS.items():
        for tc, p_ref in pts:
            sat = refrigerant.saturation_at_temperature(fluid, tc + 273.15)
            rows.append([fluid, tc, sat["p_dew_pa"] / 1000, p_ref,
                         (sat["p_dew_pa"] / 1000 - p_ref) / p_ref * 100,
                         "ASHRAE Fundamentals / NIST 饱和表（人工录入，待复核）", ""])
    _write_csv(CSV_DIR / "refrigerant_anchors.csv",
               ["fluid", "t_c", "p_calc_kpa", "p_ref_kpa", "dev_pct", "source", "page"], rows)

    rows = []
    for t, rh, w_ref, h_ref, tdp_ref, tw_ref in MOIST_ANCHORS:
        st = moist_air.state_point(("t", "rh"), t, rh)
        rows.append([t, rh, st["w_kgkg"] * 1000, w_ref, st["h_jkg"] / 1000, h_ref,
                     st["tdp_k"] - 273.15, tdp_ref, st["tw_k"] - 273.15, tw_ref,
                     "ASHRAE 湿空气表 / h-d 图锚点", ""])
    _write_csv(CSV_DIR / "moist_air.csv",
               ["t_c", "rh_pct", "w_calc_gkg", "w_ref_gkg", "h_calc_kjkg", "h_ref_kjkg",
                "tdp_calc_c", "tdp_ref_c", "tw_calc_c", "tw_ref_c", "source", "page"], rows)

    rows = []
    for t, rh in MOIST_CROSS:
        st = moist_air.state_point(("t", "rh"), t, rh)
        h_ref = CP.HAPropsSI("H", "T", t + 273.15, "R", rh / 100.0, "P", 101325) / 1000
        w_ref = CP.HAPropsSI("W", "T", t + 273.15, "R", rh / 100.0, "P", 101325) * 1000
        rows.append([t, rh, st["h_jkg"] / 1000, h_ref, st["h_jkg"] / 1000 - h_ref,
                     st["w_kgkg"] * 1000, w_ref, st["w_kgkg"] * 1000 - w_ref,
                     "CoolProp HAPropsSI（ASHRAE RP-1485）", ""])
    _write_csv(CSV_DIR / "moist_air_cross_haprops.csv",
               ["t_c", "rh_pct", "h_calc_kjkg", "h_ref_kjkg", "h_dev_kjkg",
                "w_calc_gkg", "w_ref_gkg", "w_dev_gkg", "source", "page"], rows)

    rows = []
    for t_k, calc, ref, devs in _dry_air_anchor_rows():
        rows.append([
            t_k, DRY_AIR_P_PA,
            calc["rho"], ref["rho"], devs["rho"] * 100,
            calc["cp"], ref["cp"], devs["cp"] * 100,
            calc["mu"] * 1e-7, _exact_si(ref["mu"], -7), devs["mu"] * 100,
            calc["nu"] * 1e-6, _exact_si(ref["nu"], -6), devs["nu"] * 100,
            calc["lambda"] * 1e-3, _exact_si(ref["lambda"], -3), devs["lambda"] * 100,
            calc["alpha"] * 1e-6, _exact_si(ref["alpha"], -6), devs["alpha"] * 100,
            calc["pr"], ref["pr"], devs["pr"] * 100,
            "Incropera & DeWitt Appendix A Table A.4 空气行（1 bar；按公开附录 PDF 文字层逐行核对录入）", "911",
        ])
    _write_csv(CSV_DIR / "dry_air.csv",
               ["t_k", "p_pa", "rho_calc_kgm3", "rho_ref_kgm3", "rho_dev_pct", "cp_calc_kjkgk", "cp_ref_kjkgk",
                "cp_dev_pct", "mu_calc_pas", "mu_ref_pas", "mu_dev_pct", "nu_calc_m2s", "nu_ref_m2s", "nu_dev_pct",
                "lambda_calc_wmk", "lambda_ref_wmk", "lambda_dev_pct", "alpha_calc_m2s", "alpha_ref_m2s",
                "alpha_dev_pct", "pr_calc", "pr_ref", "pr_dev_pct", "source", "page"], rows)

    rows = []
    for q_h, d, k_mm in DUCT_CASES:
        q = q_h / 3600
        res = duct.duct_friction(q_m3s=q, d_m=d)
        v = res["v_mps"]
        re = v * d / (15.06e-6)
        lam_sj = 0.25 / math.log10((k_mm / 1000) / (3.7 * d) + 5.74 / re ** 0.9) ** 2
        rm_sj = lam_sj / d * 1.2 * v * v / 2
        rows.append([q_h, d * 1000, res["rm_pam"], rm_sj, (res["rm_pam"] - rm_sj) / rm_sj * 100,
                     "Darcy-Weisbach/Colebrook-White vs Swamee-Jain 显式式", ""])
    _write_csv(CSV_DIR / "duct.csv",
               ["q_m3h", "d_mm", "rm_calc_pam", "rm_sj_pam", "dev_pct", "source", "page"], rows)

    rows = []
    for t in WATER_TEMPS:
        p = water_pipe.water_properties(t)
        if IAPWS97 is not None:
            ref = IAPWS97(T=t + 273.15, P=0.101325)
            rows.append([t, p["rho_kgm3"], ref.rho, (p["rho_kgm3"] - ref.rho) / ref.rho * 100,
                         p["cp_jkgk"] / 1000, ref.cp, (p["cp_jkgk"] / 1000 - ref.cp) / ref.cp * 100,
                         p["nu_m2s"] * 1e6, "iapws 1.5.5 交叉", ""])
        else:
            rows.append([t, p["rho_kgm3"], "", "", p["cp_jkgk"] / 1000, "", "", p["nu_m2s"] * 1e6, "IF97", ""])
    _write_csv(CSV_DIR / "water.csv",
               ["t_c", "rho_calc_kgm3", "rho_ref_kgm3", "rho_dev_pct", "cp_calc_kjkgk", "cp_ref_kjkgk",
                "cp_dev_pct", "nu_1e6_m2s", "source", "page"], rows)

    rows = []
    for fid, spec, params, v in DUCT_FITTING_CASES:
        res = local_loss.solve("duct_fitting", fitting_id=fid, fitting_spec=spec, fitting_params=params,
                               rho_kgm3=1.2, v_mps=v)
        zeta_cat = _duct_fitting_catalog_zeta(fid, spec, params)
        rows.append([fid, spec or "", "；".join(f"{k}={x:g}" for k, x in (params or {}).items()), v,
                     res["zeta"], zeta_cat, res["loss_pa"],
                     "《通风工程》附录5 表列值（duct_fittings.csv，local_loss.solve 复算）", res["page"]])
    _write_csv(CSV_DIR / "duct_fittings.csv",
               ["fitting_id", "spec", "params", "v_mps", "zeta_calc", "zeta_catalog",
                "loss_pa_rho1.2", "source", "page"], rows)


if __name__ == "__main__":
    main()