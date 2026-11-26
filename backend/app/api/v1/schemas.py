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


class SteamStateRequest(BaseModel):
    pair: tuple[str, str]
    values: dict[str, float]


class LifecyclePolicyRequest(BaseModel):
    close_on_leave: bool
