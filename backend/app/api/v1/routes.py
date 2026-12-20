"""v1 路由：只做校验、调用内核、序列化与错误映射（不写公式）。"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse

from ...core import coolprop_rt, cycle, duct, local_loss, metadata, moist_air, refrigerant, state, steam, water_pipe
from ...lifecycle import STREAM_PING_S, get_lifecycle
from . import schemas

router = APIRouter()


def _with_meta(payload: dict) -> dict:
    return {**payload, "versions": metadata.versions()}


@router.get("/health", summary="健康检查：程序版本、数据版本、物性库版本")
def health() -> dict:
    return metadata.health()


@router.get("/meta", summary="单位换算表、工质清单、规格系列与默认参数")
def meta() -> dict:
    return metadata.meta()


@router.post("/units/convert", summary="单位换算（前端唯一换算来源）")
def convert(req: schemas.UnitConvertRequest) -> dict:
    value = metadata.convert(req.value, req.quantity, req.from_unit, req.to_unit)
    return _with_meta({"value": value, "quantity": req.quantity,
                       "from_unit": req.from_unit, "to_unit": req.to_unit})


@router.post("/state/point", summary="通用状态点计算（湿空气 / 干空气 / 制冷剂 / 水 / 蒸汽）")
def state_point(req: schemas.StatePointRequest) -> dict:
    result = state.state_point(
        req.medium, req.pair, req.values,
        p_atm_pa=req.p_atm_pa, fluid=req.fluid, reference=req.reference,
    )
    return _with_meta(result)


@router.post("/moistair/state", summary="湿空气状态点（任意两个独立参数）")
def moistair_state(req: schemas.MoistAirStateRequest) -> dict:
    a = req.values[req.pair[0]] - 273.15 if req.pair[0] in ("t", "tw", "tdp") else req.values[req.pair[0]]
    b = req.values[req.pair[1]] - 273.15 if req.pair[1] in ("t", "tw", "tdp") else req.values[req.pair[1]]
    return _with_meta(moist_air.state_point(req.pair, a, b, p_pa=req.p_pa))


@router.post("/moistair/reverse", summary="状态点反查（FR-302）：由 h 与另一参数求全部温度解")
def moistair_reverse(req: schemas.MoistAirReverseRequest) -> dict:
    value = req.value
    if req.other == "tdp":
        value = value - 273.15
    solutions = moist_air.reverse_temperature(req.h_jkg, req.other, value, p_pa=req.p_pa)
    return _with_meta({"solutions": solutions, "count": len(solutions),
                       "source": moist_air.SOURCE})


@router.post("/refrigerant/saturation", summary="制冷剂饱和性质（FR-201）")
def refrigerant_saturation(req: schemas.RefrigerantSaturationRequest) -> dict:
    if req.by == "temperature":
        result = refrigerant.saturation_at_temperature(req.fluid, req.value, req.reference)
    else:
        result = refrigerant.saturation_at_pressure(req.fluid, req.value, req.reference)
    return _with_meta(result)


@router.post("/refrigerant/superheated", summary="制冷剂过热蒸汽（FR-202）")
def refrigerant_superheated(req: schemas.RefrigerantSuperheatedRequest) -> dict:
    return _with_meta(refrigerant.superheated(req.fluid, req.p_pa, req.t_k, req.reference))


@router.post("/refrigerant/two_phase", summary="制冷剂两相区（FR-203）")
def refrigerant_two_phase(req: schemas.RefrigerantTwoPhaseRequest) -> dict:
    return _with_meta(refrigerant.two_phase(
        req.fluid, p_pa=req.p_pa, t_k=req.t_k, h_jkg=req.h_jkg, x=req.x, reference=req.reference,
    ))


@router.post("/refrigerant/pt_table", summary="制冷剂饱和 P-T 对照表（FR-204）")
def refrigerant_pt_table(req: schemas.RefrigerantTableRequest) -> dict:
    return _with_meta(refrigerant.pt_table(
        req.fluid, req.by, req.start, req.end, req.step, req.reference,
    ))


@router.post("/duct/size", summary="风管规格选型（FR-401）")
def duct_size(req: schemas.DuctSizeRequest) -> dict:
    return _with_meta(duct.size_duct(
        req.q_m3s, req.shape, req.v_mps, req.rm_pam, req.snap,
        req.material, req.pressure_class, req.t_k - 273.15, req.p_pa, req.roughness_mm,
    ))


@router.post("/duct/friction", summary="风管比摩阻与三量反查（FR-402、FR-403）")
def duct_friction(req: schemas.DuctFrictionRequest) -> dict:
    return _with_meta(duct.duct_friction(
        req.q_m3s, req.v_mps, req.d_m, req.rm_pam, req.shape, req.a_m, req.b_m,
        req.material, req.t_k - 273.15, req.p_pa, req.roughness_mm,
    ))


@router.post("/duct/segment", summary="风管沿程阻力 ΔPy = Rm·L（FR-406）")
def duct_segment(req: schemas.DuctSegmentRequest) -> dict:
    return _with_meta(duct.duct_segment(
        req.q_m3s, req.v_mps, req.d_m, req.shape, req.a_m, req.b_m, req.length_m,
        req.material, req.t_k - 273.15, req.p_pa, req.roughness_mm, req.rho_kgm3,
    ))


@router.post("/water/flow", summary="冷热量—水流量—温差换算（FR-502）")
def water_flow(req: schemas.WaterFlowRequest) -> dict:
    return _with_meta(water_pipe.heat_flow_conversion(
        req.q_kw, req.g_m3h, req.dt_k,
        None if req.t_mean_k is None else req.t_mean_k - 273.15, req.usage,
    ))


@router.post("/water/pipe", summary="水管比摩阻与管径选型（FR-503）")
def water_pipe_size(req: schemas.WaterPipeRequest) -> dict:
    return _with_meta(water_pipe.size_pipe(
        req.q_m3s, req.material, req.v_mps, req.rm_pam, req.usage, req.snap,
        None if req.t_k is None else req.t_k - 273.15,
    ))


@router.post("/water/properties", summary="水物性（FR-501，P1）")
def water_properties(req: schemas.WaterPropertiesRequest) -> dict:
    return _with_meta(water_pipe.water_properties(req.t_c, req.p_pa))


@router.get("/water/properties", summary="水物性查询（GET 便捷入口）")
def water_properties_get(t_c: float = Query(..., description="℃"), p_pa: float = 101325.0) -> dict:
    return _with_meta(water_pipe.water_properties(t_c, p_pa))


@router.post("/localresistance/solve", summary="局部阻力计算（公式推导构件 + 08K106 排气罩 + 附录5 风道管件）")
def local_resistance_solve(req: schemas.LocalResistanceRequest) -> dict:
    return _with_meta(local_loss.solve(
        req.fitting, req.medium,
        q_m3s=req.q_m3s, v_mps=req.v_mps,
        hood_id=req.hood_id, shape=req.shape, d_m=req.d_m, a_m=req.a_m, b_m=req.b_m,
        fitting_id=req.fitting_id, fitting_spec=req.fitting_spec, fitting_params=req.fitting_params,
        shape1=req.shape1, d1_m=req.d1_m, a1_m=req.a1_m, b1_m=req.b1_m,
        shape2=req.shape2, d2_m=req.d2_m, a2_m=req.a2_m, b2_m=req.b2_m,
        sigma=req.sigma, k=req.k, zeta=req.zeta,
        ref_section=req.ref_section, source_note=req.source_note,
        rho_kgm3=req.rho_kgm3, t_c=req.t_k - 273.15, p_pa=req.p_pa,
    ))


@router.post("/steam/saturation", summary="饱和水蒸气表（FR-601，P1）")
def steam_saturation(req: schemas.SteamSaturationRequest) -> dict:
    if req.by == "temperature":
        result = steam.saturation_at_temperature(req.value)
    else:
        result = steam.saturation_at_pressure(req.value)
    return _with_meta(result)


@router.post("/steam/saturation_table", summary="饱和水蒸气整表（FR-601）")
def steam_saturation_table(req: schemas.SteamSaturationTableRequest) -> dict:
    result = steam.saturation_table(req.by, req.start, req.end, req.step)
    return _with_meta(result)


@router.post("/steam/state", summary="水/水蒸气状态点")
def steam_state(req: schemas.SteamStateRequest) -> dict:
    result = state.state_point("steam", req.pair, req.values)
    return _with_meta(result)


@router.post("/cycle/solve", summary="制冷循环求解（M8）：单级 / 双级 / 复叠模板 + 状态点指定")
def cycle_solve(req: schemas.CycleSolveRequest) -> dict:
    result = cycle.solve(
        req.fluid, req.cycle, req.t_evap_k, req.t_cond_k,
        superheat_k=req.superheat_k, subcool_k=req.subcool_k,
        eta_isen=req.eta_isen, q_evap_kw=req.q_evap_kw,
        overrides=req.overrides, reference=req.reference,
        t_middle_k=req.t_middle_k, eta_isen_hp=req.eta_isen_hp,
        subcool_coil_k=req.subcool_coil_k, approach_k=req.approach_k,
        fluid_ht=req.fluid_ht,
    )
    return _with_meta(result)


# ---- 页面生命周期：关闭最后一个页面后停止本地服务 ----

@router.get("/lifecycle", summary="关页停服设置与当前页面数")
def lifecycle_status() -> dict:
    return get_lifecycle().status()


@router.post("/lifecycle", summary="设置关闭页面后是否停止本地服务")
def lifecycle_set(req: schemas.LifecyclePolicyRequest) -> dict:
    return get_lifecycle().set_close_on_leave(req.close_on_leave)


@router.post("/lifecycle/leave", summary="页面关闭通知（sendBeacon）")
def lifecycle_leave(conn: str = Query(..., min_length=1, max_length=64)) -> dict:
    get_lifecycle().leave(conn)
    return {"ok": True}


@router.get("/lifecycle/stream", summary="页面存活连接（SSE）")
async def lifecycle_stream(request: Request, conn: str = Query(..., min_length=1, max_length=64)):
    lc = get_lifecycle()
    lc.connect(conn)

    async def events():
        try:
            yield "retry: 2000\n\n: connected\n\n"
            while not lc.stopping:
                await asyncio.sleep(STREAM_PING_S)
                if await request.is_disconnected():
                    break
                # 首屏已加载完，此时预热物性库不会与页面请求抢 GIL
                coolprop_rt.start()
                yield ": ping\n\n"
        finally:
            lc.disconnect(conn)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
