"""API 请求模型。入参一律 SI 基本单位（API-02）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class UnitConvertRequest(BaseModel):
    value: float
    quantity: str
    from_unit: str
    to_unit: str


class StatePointRequest(BaseModel):
    medium: Literal["moist_air", "air", "refrigerant", "water", "steam"]
    pair: tuple[str, str]
    values: dict[str, float] = Field(
        ...,
        description="短键参数值，SI：温度 K、压力 Pa、比焓 J/kg、比熵 J/(kg·K)、含湿量 kg/kg、相对湿度 %、干度 -"
                    "；介质 air 的比焓、比熵以 0 ℃、101325 Pa 干空气为零点",
    )
    fluid: str | None = None
    reference: str = "IIR"
    p_atm_pa: float = 101325.0


class MoistAirStateRequest(BaseModel):
    pair: tuple[str, str]
    values: dict[str, float]
    p_pa: float = 101325.0


class MoistAirReverseRequest(BaseModel):
    h_jkg: float
    other: Literal["w", "rh", "tdp", "pv"]
    value: float
    p_pa: float = 101325.0


class RefrigerantSaturationRequest(BaseModel):
    fluid: str
    by: Literal["temperature", "pressure"]
    value: float = Field(..., description="by=temperature 时为 K；by=pressure 时为 Pa")
    reference: str = "IIR"


class RefrigerantSuperheatedRequest(BaseModel):
    fluid: str
    p_pa: float
    t_k: float
    reference: str = "IIR"


class RefrigerantTwoPhaseRequest(BaseModel):
    fluid: str
    p_pa: float | None = None
    t_k: float | None = None
    h_jkg: float | None = None
    x: float | None = None
    reference: str = "IIR"


class RefrigerantTableRequest(BaseModel):
    fluid: str
    by: Literal["temperature", "pressure"]
    start: float
    end: float
    step: float
    reference: str = "IIR"


class DuctSizeRequest(BaseModel):
    q_m3s: float
    shape: Literal["round", "rect"] = "round"
    v_mps: float | None = None
    rm_pam: float | None = None
    snap: Literal["up", "down", "nearest"] = "up"
    material: str = "镀锌钢板"
    pressure_class: Literal["low", "medium", "high"] = "medium"
    t_k: float = 293.15
    p_pa: float = 101325.0
    roughness_mm: float | None = None


class DuctFrictionRequest(BaseModel):
    q_m3s: float | None = None
    v_mps: float | None = None
    d_m: float | None = None
    rm_pam: float | None = None
    shape: Literal["round", "rect"] = "round"
    a_m: float | None = None
    b_m: float | None = None
    material: str = "镀锌钢板"
    t_k: float = 293.15
    p_pa: float = 101325.0
    roughness_mm: float | None = None


class DuctSegmentRequest(BaseModel):
    q_m3s: float | None = Field(None, description="风量 m3/s；与 v_mps 给定恰好一个")
    v_mps: float | None = Field(None, description="风速 m/s；与 q_m3s 给定恰好一个")
    shape: Literal["round", "rect"] = "round"
    d_m: float | None = Field(None, description="圆管管径 m（round 必填）")
    a_m: float | None = Field(None, description="矩形截面边长 a m（rect 必填）")
    b_m: float | None = Field(None, description="矩形截面边长 b m（rect 必填）")
    length_m: float | None = Field(None, description="管段长度 m，必填且 > 0")
    material: str = "镀锌钢板"
    t_k: float = 293.15
    p_pa: float = 101325.0
    roughness_mm: float | None = None
    rho_kgm3: float | None = Field(None, description="直接指定密度 kg/m3；缺省按空气物性计算")


class WaterFlowRequest(BaseModel):
    q_kw: float | None = None
    g_m3h: float | None = None
    dt_k: float | None = None
    t_mean_k: float | None = None
    usage: Literal["chilled", "cooled", "hot"] = "chilled"


class WaterPipeRequest(BaseModel):
    q_m3s: float
    material: str = "焊接钢管"
    v_mps: float | None = None
    rm_pam: float | None = None
    usage: Literal["chilled", "cooled", "hot"] = "chilled"
    snap: Literal["up", "down", "nearest"] = "up"
    t_k: float | None = None


class WaterPropertiesRequest(BaseModel):
    t_c: float
    p_pa: float = 101325.0


class LocalResistanceRequest(BaseModel):
    fitting: Literal[
        "sudden_expansion", "sudden_contraction", "gradual_expansion", "gradual_contraction", "custom",
        "exhaust_hood", "duct_fitting",
    ]
    medium: Literal["air", "water"] = "air"
    hood_id: str | None = Field(
        None, description="exhaust_hood：08K106 排气罩编号，取值见 GET /meta 的 exhaust_hoods 目录",
    )
    fitting_id: str | None = Field(
        None, description="duct_fitting：《通风工程》附录5 风道管件编号，取值见 GET /meta 的 duct_fittings 目录",
    )
    fitting_spec: str | None = Field(
        None,
        description="duct_fitting：规格全串（进风/排风/圆形/矩形/No2（α=90°）等），精确匹配；"
                    "多规格条目必填（可选值见目录），缺省仅匹配无规格行",
    )
    fitting_params: dict[str, float] | None = Field(
        None,
        description='duct_fitting：参数轴取值，如 {"h_d0": 0.5}，精确匹配不插值；'
                    "参数名与允许值见目录 params（∞、范围等标签列仅可人工查表）",
    )
    shape: Literal["round", "rect"] = Field(
        "round", description="exhaust_hood 基准断面形状（q_m3s 输入时必填，v_mps 输入可省）",
    )
    d_m: float | None = Field(None, description="exhaust_hood 基准断面直径 m（round）")
    a_m: float | None = Field(None, description="exhaust_hood 基准断面边长 a m（rect）")
    b_m: float | None = Field(None, description="exhaust_hood 基准断面边长 b m（rect）")
    q_m3s: float | None = Field(None, description="体积流量 m3/s；与 v_mps 给定恰好一个")
    v_mps: float | None = Field(None, description="动压基准断面风速 m/s；给出后反推 Q")
    shape1: Literal["round", "rect"] = "round"
    d1_m: float | None = None
    a1_m: float | None = None
    b1_m: float | None = None
    shape2: Literal["round", "rect"] = "round"
    d2_m: float | None = None
    a2_m: float | None = None
    b2_m: float | None = None
    sigma: float | None = Field(None, description="突然缩小缩脉收缩系数，(0, 1]，缺省 0.62（锐缘经验常数）")
    k: float | None = Field(None, description="渐扩/渐缩管系数 K，必填、无默认值，按手册按扩张角取值")
    zeta: float | None = Field(None, description="custom 直接给定的局部阻力系数，必填")
    ref_section: Literal["section1", "section2"] = Field(
        "section1", description="custom 动压基准断面；内置构件按公式自动确定",
    )
    source_note: str | None = Field(None, description="custom 出处备注，必填")
    rho_kgm3: float | None = Field(None, description="直接指定密度 kg/m3；缺省按 medium 物性计算")
    t_k: float = 293.15
    p_pa: float = 101325.0


class SteamSaturationRequest(BaseModel):
    by: Literal["temperature", "pressure"]
    value: float = Field(..., description="by=temperature 时为 K；by=pressure 时为 Pa")


class SteamSaturationTableRequest(BaseModel):
    by: Literal["temperature", "pressure"]
    start: float = Field(..., description="by=temperature 时为 K；by=pressure 时为 Pa")
    end: float
    step: float = Field(..., gt=0)


class SteamStateRequest(BaseModel):
    pair: tuple[str, str]
    values: dict[str, float]


class CycleSolveRequest(BaseModel):
    fluid: str
    cycle: Literal[
        "basic", "superheat_subcool", "regenerator",
        "two_stage_complete", "two_stage_incomplete", "cascade",
    ]
    t_evap_k: float = Field(..., description="蒸发温度 K（按露点取蒸发压力）；复叠式为低温级蒸发温度")
    t_cond_k: float = Field(..., description="冷凝温度 K（按泡点取冷凝压力）；复叠式为高温级冷凝温度")
    superheat_k: float = Field(5.0, description="吸气过热度 K；basic 模板强制为 0；双级/复叠不适用")
    subcool_k: float = Field(3.0, description="液体过冷度 K；basic 强制 0，regenerator 由回热器能量平衡确定")
    eta_isen: float = Field(0.80, gt=0, le=1, description="等熵效率（低压级/低温级）；指定排气温度时仅用于反算实际效率")
    eta_isen_hp: float | None = Field(None, gt=0, le=1, description="高压级/高温级等熵效率；缺省同 eta_isen")
    q_evap_kw: float | None = Field(None, gt=0, description="制冷量 kW（可选），给出后附各级质量流量与压缩机功率")
    overrides: dict[str, float] | None = Field(
        None,
        description="状态点指定：t_suction_k / t_liquid_k / t_discharge_k（K），覆盖默认绑定；仅单级三类支持",
    )
    reference: str = "IIR"
    t_middle_k: float | None = Field(
        None, description="中间温度 K：双级为中间冷却器温度（缺省按 Pa=√(Pe·Pc)），复叠为低温级冷凝温度（缺省按 √(Te·Tc)）",
    )
    subcool_coil_k: float | None = Field(
        None, description="中间不完全冷却：盘管出口过冷度 K（缺省 5），决定补气比",
    )
    approach_k: float | None = Field(
        None, description="复叠式：冷凝蒸发器换热温差 K（缺省 5），高温级蒸发温度 = 中间温度 − 温差",
    )
    fluid_ht: str | None = Field(
        None, description="复叠式高温级工质（缺省同低温级）",
    )


class LifecyclePolicyRequest(BaseModel):
    close_on_leave: bool
