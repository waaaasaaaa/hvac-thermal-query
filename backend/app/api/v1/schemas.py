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
    medium: Literal["moist_air", "refrigerant", "water", "steam"]
    pair: tuple[str, str]
    values: dict[str, float] = Field(
        ...,
        description="短键参数值，SI：温度 K、压力 Pa、比焓 J/kg、比熵 J/(kg·K)、含湿量 kg/kg、相对湿度 %、干度 -",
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
    cycle: Literal["basic", "superheat_subcool", "regenerator"]
    t_evap_k: float = Field(..., description="蒸发温度 K（按露点取蒸发压力）")
    t_cond_k: float = Field(..., description="冷凝温度 K（按泡点取冷凝压力）")
    superheat_k: float = Field(5.0, description="吸气过热度 K；basic 模板强制为 0")
    subcool_k: float = Field(3.0, description="液体过冷度 K；basic 强制 0，regenerator 由回热器能量平衡确定")
    eta_isen: float = Field(0.80, gt=0, le=1, description="压缩机等熵效率；指定排气温度时仅用于反算实际效率")
    q_evap_kw: float | None = Field(None, gt=0, description="制冷量 kW（可选），给出后附质量流量与压缩机功率")
    overrides: dict[str, float] | None = Field(
        None,
        description="状态点指定：t_suction_k / t_liquid_k / t_discharge_k（K），覆盖默认绑定",
    )
    reference: str = "IIR"


class LifecyclePolicyRequest(BaseModel):
    close_on_leave: bool
