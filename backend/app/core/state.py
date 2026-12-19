"""通用状态点计算器（FR-101）：湿空气 / 干空气 / 制冷剂 / 水 / 蒸汽统一入口。"""

from __future__ import annotations

from . import dry_air, moist_air, refrigerant, steam
from .coolprop_rt import CP
from .errors import DomainError, require

MEDIA = {
    "moist_air": {"label": "湿空气", "pairs": [["t", "tw"], ["t", "tdp"], ["t", "rh"], ["t", "w"], ["t", "h"], ["t", "pv"],
                                                 ["tw", "tdp"], ["tw", "rh"], ["tw", "w"], ["tw", "h"], ["tw", "pv"],
                                                 ["tdp", "rh"], ["tdp", "h"], ["rh", "w"], ["rh", "h"], ["rh", "pv"],
                                                 ["w", "h"], ["h", "pv"]]},
    # 干空气近理想气体，h、s 几乎只随温度变化，t+h / t+s 反解压力病态，故不提供（见 _air_state）
    "air": {"label": "干空气", "pairs": [["p", "t"], ["p", "h"], ["p", "s"]]},
    "refrigerant": {"label": "制冷剂", "pairs": [["p", "t"], ["p", "h"], ["p", "s"], ["p", "x"], ["t", "x"], ["t", "h"], ["t", "s"]]},
    "water": {"label": "水", "pairs": [["p", "t"], ["p", "h"]]},
    "steam": {"label": "水蒸气", "pairs": [["p", "t"], ["p", "h"], ["p", "x"], ["t", "x"]]},
}

PARAM_LABELS = {"p": "压力 P", "t": "温度 T", "h": "比焓 h", "s": "比熵 s", "x": "干度 x"}


def media_catalog() -> list[dict]:
    return [
        {"medium": key, "label": val["label"], "pairs": val["pairs"]}
        for key, val in MEDIA.items()
    ]


def _ref_phase_name(phase: str) -> str:
    return {
        "liquid": "过冷液",
        "gas": "过热汽",
        "supercritical_gas": "超临界气体",
        "supercritical_liquid": "超临界液体",
        "twophase": "两相",
        "critical_point": "临界点",
    }.get(phase, "未知")


def _refrigerant_state(fluid: str, pair: tuple[str, str], values: dict, reference: str) -> dict:
    require(fluid, "FLUID_REQUIRED", "请选择制冷剂工质")
    ref = refrigerant._check_fluid(fluid)
    k1, k2 = pair
    require(k1 != k2, "PARAM_DUPLICATE", "请选择两个不同的状态参数")
    require(any({k1, k2} == set(p) for p in MEDIA["refrigerant"]["pairs"]),
            "PARAM_COMBINATION_UNSUPPORTED",
            f"制冷剂不支持参数对 {k1}+{k2}", {"allowed": MEDIA["refrigerant"]["pairs"]})

    dh, ds = refrigerant._shift(fluid, reference)
    a, b = values[k1], values[k2]

    if {k1, k2} <= {"p", "x"} or {k1, k2} <= {"t", "x"}:
        kw = {}
        if "p" in (k1, k2):
            kw["p_pa"] = values["p"]
        if "t" in (k1, k2):
            kw["t_k"] = values["t"]
        two = refrigerant.two_phase(fluid, x=values["x"], reference=reference, **kw)
        two["medium"] = "refrigerant"
        two["phase"] = "两相"
        two["fluid_name"] = ref["name"]
        return two

    if k1 == "p" and k2 == "t":
        p_pa, t_k = a, b
        # 混合物在泡、露点之间时，P、T 不能唯一确定状态；纯工质落在饱和线上同理
        try:
            pb = float(CP.PropsSI("P", "T", t_k, "Q", 0, fluid))
            pd = float(CP.PropsSI("P", "T", t_k, "Q", 1, fluid))
            if min(pb, pd) * (1 - 1e-6) <= p_pa <= max(pb, pd) * (1 + 1e-6):
                raise DomainError(
                    "TWO_PHASE_AMBIGUOUS",
                    "该压力与温度落在两相区（或饱和线上），状态不唯一："
                    "请改用“压力 + 干度”或“压力 + 比焓”组合",
                    {"p_pa": p_pa, "t_k": t_k, "p_bubble_pa": pb, "p_dew_pa": pd},
                )
        except DomainError:
            raise
        except Exception:
            pass
        ph = refrigerant._phase_name(fluid, "P", p_pa, "T", t_k)
        if ph == "两相":
            raise DomainError(
                "TWO_PHASE_AMBIGUOUS",
                "该压力与温度落在两相区，状态不唯一：请改用“压力 + 干度”或“压力 + 比焓”组合",
                {"p_pa": p_pa, "t_k": t_k},
            )
        v = 1.0 / refrigerant._call(fluid, "D", "P", p_pa, "T", t_k)
        return {
            "medium": "refrigerant",
            "fluid": fluid,
            "fluid_name": ref["name"],
            "p_pa": p_pa,
            "t_k": t_k,
            "v_m3kg": v,
            "rho_kgm3": 1.0 / v,
            "h_jkg": refrigerant._call(fluid, "H", "P", p_pa, "T", t_k) + dh,
            "s_jkgk": refrigerant._call(fluid, "S", "P", p_pa, "T", t_k) + ds,
            "cp_jkgk": refrigerant._call(fluid, "CPMASS", "P", p_pa, "T", t_k),
            "phase": ph,
            "reference": {"name": reference, "description": refrigerant.REFERENCES[reference]},
            "warnings": refrigerant._near_critical(fluid, t_k),
            "source": refrigerant.SOURCE,
        }

    # 通用 (key1,key2) 对，CoolProp 直接求解
    key_map = {"p": "P", "t": "T", "h": "H", "s": "S"}
    ck1, ck2 = key_map[k1], key_map[k2]
    try:
        t_k = float(CP.PropsSI("T", ck1, a, ck2, b, fluid))
        p_pa = float(CP.PropsSI("P", ck1, a, ck2, b, fluid))
        v = 1.0 / float(CP.PropsSI("D", ck1, a, ck2, b, fluid))
        h = float(CP.PropsSI("H", ck1, a, ck2, b, fluid)) + dh
        s = float(CP.PropsSI("S", ck1, a, ck2, b, fluid)) + ds
        cp = float(CP.PropsSI("CPMASS", ck1, a, ck2, b, fluid))
        phase = CP.PhaseSI(ck1, a, ck2, b, fluid)
    except Exception as exc:
        raise DomainError("STATE_UNSOLVABLE", "该参数组合在工质适用域内无解", {"error": str(exc)}) from exc
    out = {
        "medium": "refrigerant",
        "fluid": fluid,
        "fluid_name": ref["name"],
        "p_pa": p_pa,
        "t_k": t_k,
        "v_m3kg": v,
        "rho_kgm3": 1.0 / v,
        "h_jkg": h,
        "s_jkgk": s,
        "cp_jkgk": cp,
        "phase": _ref_phase_name(phase),
        "reference": {"name": reference, "description": refrigerant.REFERENCES[reference]},
        "source": refrigerant.SOURCE,
    }
    if phase == "twophase":
        ts = float(CP.PropsSI("T", "P", p_pa, "Q", 0, fluid))
        out["t_k"] = ts
        out["x"] = (h - dh - float(CP.PropsSI("H", "P", p_pa, "Q", 0, fluid))) / (
            float(CP.PropsSI("H", "P", p_pa, "Q", 1, fluid)) - float(CP.PropsSI("H", "P", p_pa, "Q", 0, fluid)))
    return out


def _water_state(medium: str, pair: tuple[str, str], values: dict) -> dict:
    k1, k2 = pair
    require(k1 != k2, "PARAM_DUPLICATE", "请选择两个不同的状态参数")
    if medium == "steam":
        allowed = MEDIA["steam"]["pairs"]
        require([k1, k2] in allowed or [k2, k1] in allowed, "PARAM_COMBINATION_UNSUPPORTED",
                f"水蒸气不支持参数对 {k1}+{k2}", {"allowed": allowed})
    else:
        allowed = MEDIA["water"]["pairs"]
        require([k1, k2] in allowed or [k2, k1] in allowed, "PARAM_COMBINATION_UNSUPPORTED",
                f"水不支持参数对 {k1}+{k2}", {"allowed": allowed})
    if {k1, k2} == {"p", "t"}:
        result = steam.state_pt(values["p"], values["t"])
        result["medium"] = medium
        return result
    if {k1, k2} == {"p", "h"}:
        return steam.state_ph(values["p"], values["h"])
    if {k1, k2} == {"t", "x"}:
        require(medium == "steam", "STEAM_ONLY", "水的状态点不支持干度 x")
        return steam.state_tx(values["t"], values["x"])
    if {k1, k2} == {"p", "x"}:
        p = values["p"]
        t = steam.tsat(p)
        return steam.state_tx(t, values["x"])
    raise DomainError("PARAM_COMBINATION_UNSUPPORTED", f"不支持的参数对：{k1}+{k2}")


def _air_state(pair: tuple[str, str], values: dict) -> dict:
    k1, k2 = pair
    require(k1 != k2, "PARAM_DUPLICATE", "请选择两个不同的状态参数")
    keys = {k1, k2}
    if keys == {"p", "t"}:
        return dry_air.state_pt(values["p"], values["t"])
    if keys == {"p", "h"}:
        return dry_air.state_ph(values["p"], values["h"])
    if keys == {"p", "s"}:
        return dry_air.state_ps(values["p"], values["s"])
    if keys in ({"t", "h"}, {"t", "s"}):
        raise DomainError(
            "PARAM_REDUNDANT",
            f"{PARAM_LABELS[k1]} 与 {PARAM_LABELS[k2]} 组合不能确定干空气压力：干空气近理想气体，"
            "比焓、比熵几乎只随温度变化（比焓差 1 kJ/kg 仅对应约 0.4 MPa 的压力差），"
            "请改用“压力 + 温度”“压力 + 比焓”或“压力 + 比熵”",
            {"pair": [k1, k2], "allowed": MEDIA["air"]["pairs"]},
        )
    raise DomainError("PARAM_COMBINATION_UNSUPPORTED", f"干空气不支持参数对 {k1}+{k2}",
                      {"allowed": MEDIA["air"]["pairs"]})


def state_point(medium: str, pair: tuple[str, str], values: dict,
                p_atm_pa: float = 101325.0, fluid: str | None = None,
                reference: str = refrigerant.DEFAULT_REFERENCE) -> dict:
    """统一状态点入口。

    values 使用短键（t/tw/tdp/rh/w/h/pv/p/x），单位为 SI：
    温度 K、压力 Pa、比焓 J/kg、比熵 J/(kg·K)、含湿量 kg/kg、相对湿度 %、干度 -。
    """
    require(medium in MEDIA, "MEDIUM_UNKNOWN", f"未知介质：{medium}", {"allowed": list(MEDIA)})
    if medium == "moist_air":
        a = values[pair[0]]
        b = values[pair[1]]
        # 温度类参数由 K 转 ℃
        if pair[0] in ("t", "tw", "tdp"):
            a = a - 273.15
        if pair[1] in ("t", "tw", "tdp"):
            b = b - 273.15
        return moist_air.state_point(pair, a, b, p_pa=p_atm_pa)
    if medium == "air":
        return _air_state(pair, values)
    if medium == "refrigerant":
        return _refrigerant_state(fluid or "", pair, values, reference)
    return _water_state(medium, pair, values)