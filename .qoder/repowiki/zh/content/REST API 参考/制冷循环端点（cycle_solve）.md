# 制冷循环端点（cycle/solve）

<cite>
**本文引用的文件 **
- [backend/app/api/v1/routes.py](file://backend/app/api/v1/routes.py)
- [backend/app/api/v1/schemas.py](file://backend/app/api/v1/schemas.py)
- [backend/app/core/cycle.py](file://backend/app/core/cycle.py)
- [backend/app/core/refrigerant.py](file://backend/app/core/refrigerant.py)
- [backend/tests/test_cycle.py](file://backend/tests/test_cycle.py)
</cite>

## 目录
1. [简介](#简介)
2. [端点在项目中的位置](#端点在项目中的位置)
3. [CycleSolveRequest 请求模型与六类循环模板](#cyclesolverequest-请求模型与六类循环模板)
4. [核心参数语义](#核心参数语义)
5. [返回值结构](#返回值结构)
6. [状态点编号与各模板含义](#状态点编号与各模板含义)
7. [完整调用示例：R410A 单级带过冷/过热](#完整调用示例r410a-单级带过冷过热)
8. [边界条件、异常与告警](#边界条件异常与告警)
9. [与饱和物性、过热物性接口的组合关系](#与饱和物性过热物性接口的组合关系)
10. [性能特征与优化建议](#性能特征与优化建议)
11. [常见问题排查](#常见问题排查)
12. [结论](#结论)

## 简介

`POST /cycle/solve` 是本系统「制冷循环分析」模块的主入口，接收一个 `CycleSolveRequest`，返回所选制冷循环在各状态点的压力、温度、比焓、比熵、相态、压缩机功率、单位制冷量与实际/理论 COP，并可由用户指定蒸发量反求质量流量。

该接口的实现采用三层分工：

1. FastAPI 路由只做校验、转发和添加版本元信息；
2. `CycleSolveRequest` 用 Pydantic 模型定义输入范围与默认值；
3. `backend/app/core/cycle.py` 承担真实热力学推导与警告生成。

内部计算统一使用 CoolProp 8.1.0 的 IIR 原始焓熵值，仅在最终输出时对 h、s 做基准平移。因此 COP、单位压缩功和单位制冷量等指标均为焓差，与所选参考基准无关；这一点在回归测试中被显式验证。

**章节来源**
- [backend/app/api/v1/routes.py:176-199](file://backend/app/api/v1/routes.py#L176-L199)
- [backend/app/api/v1/schemas.py:200-224](file://backend/app/api/v1/schemas.py#L200-L224)
- [backend/app/core/cycle.py:1-22](file://backend/app/core/cycle.py#L1-L22)

## 端点在项目中的位置

```mermaid
graph TB
    Client["前端或第三方客户端"]
    Router["FastAPI 路由<br/>routes.cycle_solve"]
    Schema["请求模型<br/>schemas.CycleSolveRequest"]
    Kernel["循环求解内核<br/>core.cycle.solve"]
    Refrigerant["制冷剂物性与基准平移<br/>core.refrigerant"]
    CoolProp["CoolProp 实时物性<br/>coolprop_rt.CP"]

    Client --> Router
    Router --> Schema
    Schema --> Kernel
    Kernel --> Refrigerant
    Refrigerant --> CoolProp
    Kernel --> CoolProp
```

**图表来源**
- [backend/app/api/v1/routes.py:176-199](file://backend/app/api/v1/routes.py#L176-L199)
- [backend/app/api/v1/schemas.py:200-224](file://backend/app/api/v1/schemas.py#L200-L224)
- [backend/app/core/cycle.py:180-240](file://backend/app/core/cycle.py#L180-L240)
- [backend/app/core/refrigerant.py:1-80](file://backend/app/core/refrigerant.py#L1-L80)

**章节来源**
- [backend/app/api/v1/routes.py:1-10](file://backend/app/api/v1/routes.py#L1-L10)
- [backend/app/api/v1/routes.py:176-199](file://backend/app/api/v1/routes.py#L176-L199)

## CycleSolveRequest 请求模型与六类循环模板

### 循环模板枚举

`CycleSolveRequest.cycle` 是严格类型字面量，取值限制为以下六种：

| cycle | 标签 | 物理意义 | 典型适用工况 |
|---|---|---|---|
| `basic` | 单级基本理论循环 | 仅含蒸发器出口饱和汽、冷凝器出口饱和液、等熵或实际压缩、等焓节流 | 教材演示、快速估算、作为其他模板的基础阶段 |
| `superheat_subcool` | 过冷 / 过热循环 | 吸气过热与液体过冷均由输入决定 | 家用空调、商用冷机中常见 |
| `regenerator` | 回热循环（气-液热交换器） | 排气与吸热气侧换热，液侧过冷度由能量平衡自动确定 | R134a 等氟机常用 |
| `two_stage_complete` | 双级压缩·一次节流·中间完全冷却 | 低压级排气全部进入中间冷却器，被冷却至中间压力饱和汽后再进高压级 | 氨系统、低温空气分离 |
| `two_stage_incomplete` | 双级压缩·一次节流·中间不完全冷却 | 主流体经盘管过冷放热，闪蒸出补气蒸气与低压排气混合，高压级吸气仍为过热 | 现代氟系统带经济器的螺杆或涡旋压缩机 |
| `cascade` | 复叠式 | 低温级 + 高温级，通过冷凝蒸发器耦合，两级的循环各自独立 | 深冷、-40 ℃ 以下低温工程 |

模板注册信息同时提供 `kind`，单级三类使用 `_solve_single_stage`，双级两类分别走完成与不完全冷却分支，复叠式单独处理双工质耦合。

**章节来源**
- [backend/app/api/v1/schemas.py:200-210](file://backend/app/api/v1/schemas.py#L200-L210)
- [backend/app/core/cycle.py:17-26](file://backend/app/core/cycle.py#L17-L26)

### 蒸发温度与冷凝温度的取值约定

`t_evap_k` 按露点取蒸发压力；`t_cond_k` 按泡点取冷凝压力。对纯工质两者一致，混配物存在滑移时按各自定义取压并输出警告。

在单级求解器中：

1. 先用 `t_evap_k`、干度 1 查饱和压力得到 `p_evap`；
2. 用 `t_cond_k`、干度 0 查饱和压力得到 `p_cond`；
3. 点 1 从 `t_evap_k`、干度 1 取值；
4. 点 3 从 `t_cond_k`、干度 0 取值。

若混合物温度滑移超过 0.5 K，响应会提示「混合物存在温度滑移，循环按露点/泡点简化处理，结果供估算」。

**章节来源**
- [backend/app/core/cycle.py:246-252](file://backend/app/core/cycle.py#L246-L252)
- [backend/app/core/cycle.py:254-271](file://backend/app/core/cycle.py#L254-L271)
- [backend/app/core/cycle.py:444-452](file://backend/app/core/cycle.py#L444-L452)

### 请求参数总览

| 字段 | 类型 | 默认值 | 说明 |
|---|---|---:|---|
| `fluid` | 字符串 | 必填 | 制冷剂标识，需存在于内置清单 |
| `cycle` | 字面量 | 必填 | 六类循环之一 |
| `t_evap_k` | 浮点数 | 必填 | 蒸发温度，K，按露点取蒸发压力 |
| `t_cond_k` | 浮点数 | 必填 | 冷凝温度，K，按泡点取冷凝压力 |
| `superheat_k` | 浮点数 | `5.0` | 吸气过热度，K；`basic` 强制为 0 |
| `subcool_k` | 浮点数 | `3.0` | 液体过冷度，K；`basic` 强制 0，`regenerator` 由回热器能量平衡确定 |
| `eta_isen` | 浮点数 | `0.80` | 低压级/低温级等熵效率，属于 `(0, 1]` |
| `eta_isen_hp` | 可空浮点数 | 无 | 高压级/高温级等熵效率，缺省与 `eta_isen` 相同 |
| `q_evap_kw` | 可空浮点数 | 无 | 制冷量，kW；给出后附质量流量、压缩机功率与排热量 |
| `overrides` | 可空字典 | 无 | 状态点覆盖，仅单级三类支持 |
| `reference` | 字符串 | `"IIR"` | 基准名 |
| `t_middle_k` | 可空浮点数 | 无 | 中间温度；双级为中间冷却器温度，复叠为低温级冷凝温度 |
| `subcool_coil_k` | 可空浮点数 | 无 | 双级不完全冷却盘管出口过冷度 |
| `approach_k` | 可空浮点数 | 无 | 复叠式冷凝蒸发器换热温差 |
| `fluid_ht` | 可空字符串 | 无 | 复叠式高温级工质 |

**章节来源**
- [backend/app/api/v1/schemas.py:200-224](file://backend/app/api/v1/schemas.py#L200-L224)

## 核心参数语义

### superheat_k：吸气过热度

默认 `5.0 K`。`basic` 模板中若无 `t_suction_k` 覆盖，则强制为 0；否则要求处于 `0 ~ MAX_DT_K`，即 `0 ~ 80 K`。当指定 `t_suction_k` 时，实际吸气温度取覆盖值，且必须高于蒸发温度露点。

### subcool_k：液体过冷度

默认 `3.0 K`。`basic` 模板在模板标记为固定零过冷且未覆盖 `t_liquid_k` 时变为 0。对于 `superheat_subcool` 子类型为输入的模式，要求处于 `[0, 80] K`。回热循环中若以能量平衡确定过冷度，则会忽略显式输入的 `subcool_k`，但保留告警说明。

### t_middle_k：双级中间温度

双级模式下由 `_middle_state` 处理：

- 不指定时，中间压力取 `√(Pe · Pc)`，再通过泡点反算中间温度；
- 指定时必须满足 `t_evap_k < t_middle_k < t_cond_k`；
- 中间压力按中间温度下的泡点（干度 0）求取。

双级完全冷却时中间冷却器把低压级排气冷却到中间压力下的饱和汽；不完全冷却时由盘管过冷度决定补气比。

### eta_isen / eta_isen_hp：等熵效率

`eta_isen` 默认为 0.80，取值范围为 `(0, 1]`；超出范围抛出 `CYCLE_ETA_RANGE`。`eta_isen_hp` 用于高压级或高温级，缺省复用 `eta_isen`。若传入 `t_discharge_k`，实际等熵效率会改为按焓差反算，但仍受 `(0, 1]` 约束。

### q_evap_kw：制冷量

可选单位制冷量的放大因子。当不为空时：

1. 质量流量 = `q_evap_kw × 1000 / q0_evap_jkg`；
2. 压缩机轴功率 = 质量流量 × `w_jkg` ÷ 1000；
3. 冷凝器排热量 = 质量流量 × `qk_jkg` ÷ 1000；
4. 体积流量 = 质量流量 × 吸气比容。

测试用例验证了这些派生字段之间的一致性：质量流量与单位制冷量的乘积等于制冷量换算后的瓦数。

### overrides：状态点覆盖

仅支持 `t_suction_k`、`t_liquid_k`、`t_discharge_k` 三项。其他键会被拒绝，错误码为 `CYCLE_OVERRIDE_UNKNOWN`。具体约束包括：

- `t_suction_k` 必须大于 `t_evap_k`；
- `t_liquid_k` 必须小于 `t_cond_k`；
- `t_discharge_k` 必须大于 `t_cond_k`；
- 由 `t_discharge_k` 求出的实际终点焓不得小于等熵终点焓，否则会报 `CYCLE_OVERRIDE_DISCHARGE_UNPHYSICAL`。

### reference：基准选择

默认为 `IIR`。允许值为 `IIR`、`ASHRAE`、`NBP`、`DEFAULT`。切换基准只对输出中的 h、s 做常数平移，COP 与单位功保持不变。测试覆盖了 IIR 与 ASHRAE 基准下 COP 与 `q0_evap_jkg` 完全一致的事实。

### fluid_ht：换热器侧流体标识

仅在复叠式中使用，默认与低温级相同。高温级工质不同会返回 `fluid_ht` 字段，并分别对低、高温级执行临界区检查。

### subcool_coil_k：盘管过冷

仅用于 `two_stage_incomplete`。默认 `5.0 K`，必须在 `[0, 80] K`；它决定盘管放热量及相应的补气比 z。当 z 等于 0 时会提示「盘管过冷度为 0，无补气蒸气，中间冷却器不起作用」。

**章节来源**
- [backend/app/core/cycle.py:240-256](file://backend/app/core/cycle.py#L240-L256)
- [backend/app/core/cycle.py:273-289](file://backend/app/core/cycle.py#L273-L289)
- [backend/app/core/cycle.py:334-350](file://backend/app/core/cycle.py#L334-L350)
- [backend/app/core/cycle.py:554-568](file://backend/app/core/cycle.py#L554-L568)
- [backend/app/core/cycle.py:720-744](file://backend/app/core/cycle.py#L720-L744)
- [backend/tests/test_cycle.py:104-136](file://backend/tests/test_cycle.py#L104-L136)

## 返回值结构

所有有效路径返回同一外层容器，并由路由追加 `versions` 元数据。

| 顶层字段 | 含义 |
|---|---|
| `fluid` | 制冷剂代码 |
| `fluid_name` | 工质名称 |
| `cycle` | 请求的模板名 |
| `cycle_label` | 中文模板标签 |
| `points` | 状态点数组 |
| `performance` | 性能指标对象 |
| `warnings` | 非致命提醒数组 |
| `lgph` | 仅 `basic` 与 `superheat_subcool`、`regenerator` 返回，含饱和包络采样 |
| `lgph.saturation` | lgP-h 简图用的饱和线与气泡/泡点线数据 |
| `reference` | 当前使用的焓基准名称与描述 |
| `source` | 计算公式与物性库来源说明 |

### performance：关键性能字段

| 字段 | 含义 |
|---|---|
| `p_evap_pa` | 蒸发压力，Pa |
| `p_cond_pa` | 冷凝压力，Pa |
| `pressure_ratio` | 总压比 `p_cond_pa / p_evap_pa` |
| `q0_evap_jkg` | 蒸发段有效单位制冷量 |
| `q_superheat_jkg` | 吸气过热段额外单位热 |
| `q0_total_jkg` | 含过热的单位制冷量 |
| `w_jkg` | 实际单位压缩功 |
| `w_isentropic_jkg` | 等熵单位压缩功 |
| `qk_jkg` | 单位冷凝放热量 |
| `cop_theoretical` | 理论 COP |
| `cop_actual` | 实际 COP |
| `qv_jm3` | 容积制冷量 |
| `eta_isen_actual` | 实际反算等熵效率 |
| `t_discharge_k` | 实际排气温度 |
| `superheat_suction_k` | 实际吸气过热度 |
| `subcool_liquid_k` | 实际液体过冷度 |
| `t_liquid_before_valve_k` | 节流前液体温度 |

### 质量流量派生字段

仅当 `q_evap_kw` 提供时出现：

| 字段 | 含义 |
|---|---|
| `mass_flow_kgs` | 主回路质量流量，kg/s |
| `power_compressor_kw` | 压缩机功率 |
| `q_condenser_kw` | 冷凝器排热量 |
| `volume_flow_m3s` | 吸气体积流量 |

双级与复叠模式的性能对象还包含级间指标，如 `p_middle_pa`、`middle_pressure_auto`、`pressure_ratio_low`、`pressure_ratio_high`、`w_low_jkg`、`w_high_jkg`、`mass_ratio`、`t_discharge_low_k`、`t_discharge_high_k` 等。复叠模式另含 `app