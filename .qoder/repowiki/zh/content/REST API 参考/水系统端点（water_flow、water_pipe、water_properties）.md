# 水系统端点（water/flow、water/pipe、water/properties）

<cite>
**本文引用的文件**
- [routes.py](file://backend/app/api/v1/routes.py)
- [schemas.py](file://backend/app/api/v1/schemas.py)
- [water_pipe.py](file://backend/app/core/water_pipe.py)
- [fluid.py](file://backend/app/core/fluid.py)
- [dataset.py](file://backend/app/core/dataset.py)
- [errors.py](file://backend/app/core/errors.py)
- [test_water_pipe.py](file://backend/tests/test_water_pipe.py)
- [openapi-v1.json](file://docs/contracts/openapi-v1.json)
</cite>

## 目录

1. [章节目标与适用场景](#章节目标与适用场景)
2. [路由总览与控制流](#路由总览与控制流)
3. [WaterFlowRequest：冷热量—流量—温差换算](#waterflowrequest冷热量流量温差换算)
4. [WaterPipeRequest：水管比摩阻与管径选型](#waterpiperequest水管比摩阻与管径选型)
5. [WaterPropertiesRequest：水的密度、比热容、黏度与导热系数](#waterpropertiesrequest水的密度比热容黏度与导热系数)
6. [GET 便捷入口与 POST 的等价性](#get-便捷入口与-post-的等价性)
7. [请求体与响应样例](#请求体与响应样例)
8. [数据模型关系](#数据模型关系)
9. [依赖关系分析](#依赖关系分析)
10. [性能与计算特性](#性能与计算特性)
11. [边界条件与异常处理](#边界条件与异常处理)
12. [常见问题排查](#常见问题排查)
13. [总结与建议](#总结与建议)

## 章节目标与适用场景

本章覆盖后端 API 中与水热力计算直接相关的三个端点：

| 端点 | 方法 | 业务含义 | 典型用户 |
|---|---|---|---|
| `/api/v1/water/flow` | `POST` | 已知冷热量 Q、水流量 G、供水回水温差 Δt 中的任意两个，求解第三个，并回写实际使用温度下的 ρ 与 c_p | 设计负荷→流量的初步估算 |
| `/api/v1/water/pipe` | `POST` | 按给定流速或比摩阻，对标准钢管系列吸附选管径；反向支持由管径算比摩阻 | 水系统水力初选 |
| `/api/v1/water/properties` | `GET / POST` | 查询水在指定摄氏度与压力下的密度、比热容、运动黏度、动力黏度、导热系数与普朗特数 | 物性反查、其他计算的中间输入 |

这些接口统一遵循以下约定：

1. 入参采用 SI 基本单位，例如温度以 K 传入，流量为 m³/h 或 m³/s，压力为 Pa。
2. 错误走统一的领域错误机制，不随意抛出裸异常。
3. 所有成功响应通过 `_with_meta` 附加 `versions` 字段，便于前端判断数据版本一致性。
4. 水温上限受 IAPWS-IF97 水表限制，默认范围为 0 ℃ ~ 150 ℃。

本节属于概念说明，不对具体源文件行级展开，因此不附“章节来源”。

## 路由总览与控制流

三个水系统端点都位于 FastAPI 的 v1 路由器中。路由层只负责三件事：校验请求结构、调用 `water_pipe` 内核函数、把结果包装成带版本的响应。公式本身不在路由层实现。

```mermaid
flowchart LR
    Client["客户端"] --> Router["FastAPI 路由<br/>backend/app/api/v1/routes.py"]
    Router --> Schema["Pydantic 模型<br/>backend/app/api/v1/schemas.py"]
    Router --> Core["水系统内核<br/>backend/app/core/water_pipe.py"]
    Core --> Dataset["管材与推荐风速表<br/>backend/app/core/dataset.py"]
    Core --> Fluid["Darcy-Weisbach 与摩擦系数<br/>backend/app/core/fluid.py"]
    Core --> Props["CoolProp IF97 物性表"]
    Router --> Meta["_with_meta 附加版本号"]
    Meta --> Client
```

**图示来源**
- [routes.py:88-128](file://backend/app/api/v1/routes.py#L88-L128)
- [water_pipe.py:19-179](file://backend/app/core/water_pipe.py#L19-L179)
- [dataset.py:159-187](file://backend/app/core/dataset.py#L159-L187)
- [fluid.py:66-119](file://backend/app/core/fluid.py#L66-L119)

路由中的处理顺序可以概括为：

1. FastAPI 依据 Pydantic 模型解析请求体或查询参数。
2. 不符合类型或取值范围的值会先被框架校验拒绝。
3. 进入业务前，`require` 检查必填组合、正负号与枚举值。
4. 调用 `heat_flow_conversion`、`size_pipe` 或 `water_properties`。
5. 返回值统一加上 `metadata.versions()`，再返回给客户端。

```mermaid
sequenceDiagram
    participant C as "客户端"
    participant R as "v1 路由"
    participant S as "Pydantic 模型"
    participant W as "水系统内核"
    participant D as "工程数据"
    participant F as "流体计算"
    participant P as "CoolProp 物性"

    C->>R: "POST /api/v1/water/flow"
    R->>S: "解析 WaterFlowRequest"
    S-->>R: "q_kw / g_m3h / dt_k / t_mean_k / usage"
    R->>W: "heat_flow_conversion(...)"
    W->>P: "water_properties(t_mean_c, p_pa)"
    P-->>W: "rho / cp / mu / k / pr"
    W->>F: "必要时计算质量流量与近似负荷"
    W-->>R: "Q / G / Δt / water"
    R-->>C: "业务结果 + versions"
```

**图示来源**
- [routes.py:88-128](file://backend/app/api/v1/routes.py#L88-L128)
- [water_pipe.py:21-67](file://backend/app/core/water_pipe.py#L21-L67)
- [fluid.py:1-15](file://backend/app/core/fluid.py#L1-L15)

**章节来源**
- [routes.py:88-128](file://backend/app/api/v1/routes.py#L88-L128)
- [schemas.py:113-137](file://backend/app/api/v1/schemas.py#L113-L137)

## WaterFlowRequest：冷热量—流量—温差换算

### 请求字段

`WaterFlowRequest` 允许用户在 Q、G、Δt 中给出任意两个，第三项作为待求量。

| 字段 | 类型 | 默认值 | 是否必填 | 说明 |
|---|---|---:|---:|---|
| `q_kw` | float \| None | None | 二选一 | 热负荷，单位 kW |
| `g_m3h` | float \| None | None | 二选一 | 体积流量，单位 m³/h |
| `dt_k` | float \| None | None | 二选一 | 供水与回水温差，单位 K |
| `t_mean_k` | float \| None | None | 可选 | 平均水温，单位 K；为空时按用途自动选择默认平均温度 |
| `usage` | string | `"chilled"` | 否 | 冷冻水、冷却水或热水，决定默认平均温度与推荐流速类别 |

用途与默认平均温度的映射关系为：

- `chilled`：冷冻水，默认平均温度 9.5 ℃。
- `cooled`：冷却水，默认平均温度 34.5 ℃。
- `hot`：热水，默认平均温度 55.0 ℃。

### 核心逻辑

```mermaid
flowchart TD
    Start(["收到 WaterFlowRequest"]) --> UsageCheck{"usage 合法？"}
    UsageCheck -->|"否"| UsageError[" USAGE_INVALID"]
    UsageCheck -->|"是"| CountGiven["统计 q_kw / g_m3h / dt_k 的非空数量"]
    CountGiven --> NeedTwo{"恰好两个非空？"}
    NeedTwo -->|"否"| PairError["INPUT_PAIR_REQUIRED"]
    NeedTwo -->|"是"| PosCheck["逐个检查已填数值大于 0"]
    PosCheck --> NonPos{"全部大于 0？"}
    NonPos -->|"否"| NonPosError[" NONPOSITIVE_INPUT"]
    NonPos -->|"是"| MeanTemp["确定 t_mean：显式 t_mean_k 或用途默认温度"]
    MeanTemp --> Prop["查询 t_mean 对应的水密度 rho 和比热容 cp"]
    Prop --> Branch{"哪两个已知？"}
    Branch -->|"Q 与 G"| CalcDT["由 Q 反推 Δt"]
    Branch -->|"Q 与 Δt"| CalcG["由 Q 反推 G"]
    Branch -->|"G 与 Δt"| CalcQ["由 G 与 Δt 计算 Q"]
    CalcDT --> RoundTrip["同时给出 g_m3s、质量流量、t_mean_k"]
    CalcG --> RoundTrip
    CalcQ --> RoundTrip
    RoundTrip --> Return(["返回 Q、G、Δt 与 water 子对象"])
    UsageError --> End(["终止"])
    PairError --> End
    NonPosError --> End
```

**图示来源**
- [water_pipe.py:21-67](file://backend/app/core/water_pipe.py#L21-L67)
- [errors.py:8-28](file://backend/app/core/errors.py#L8-L28)

关键规则包括：

1. 必须恰好提供 Q、G、Δt 中的两个；一个或三个都会触发 `INPUT_PAIR_REQUIRED`。
2. 所有显式提供的值都必须严格大于 0，不允许传入负值或零。
3. 当 `t_mean_k` 为 `null` 时，使用用途对应的默认平均温度；否则使用该温度进行密度与比热容修正。
4. 精确公式使用 `Q = ρ · c_p · G · Δt / 3600`。
5. 返回中还包含工程近似值 `q_approx_kw ≈ 1.163 × G × Δt`，以及二者相对误差，用于快速核对精度。
6. 温度修正只对 `ρ` 与 `c_p` 生效，Δt 的单位仍为开尔文；由于它是差值，摄氏与开尔文的数值相等。

**章节来源**
- [routes.py:88-96](file://backend/app/api/v1/routes.py#L88-L96)
- [schemas.py:113-118](file://backend/app/api/v1/schemas.py#L113-L118)
- [water_pipe.py:21-67](file://backend/app/core/water_pipe.py#L21-L67)

## WaterPipeRequest：水管比摩阻与管径选型

### 请求字段

| 字段 | 类型 | 默认值 | 是否必填 | 说明 |
|---|---|---:|---:|---|
| `q_m3s` | float | 无 | 是 | 体积流量，单位 m³/s |
| `material` | string | `"焊接钢管"` | 否 | 必须存在于管材规格表，缺省为焊接钢管 |
| `v_mps` | float \| None | None | 二选一 | 设计流速，单位 m/s |
| `rm_pam` | float \| None | None | 二选一 | 目标比摩阻，单位 Pa/m |
| `usage` | string | `"chilled"` | 否 | 决定默认平均水温与推荐流速上下限 |
| `snap` | string | `"up"` | 否 | 选管吸附方式：`up`、`down`、`nearest` |
| `t_k` | float \| None | None | 可选 | 设计水温，单位 K；为空时取用途默认平均温度 |

### 管径选型流程

```mermaid
flowchart TD
    Entry(["收到 WaterPipeRequest"]) --> FlowCheck{"q_m3s > 0？"}
    FlowCheck -->|"否"| FlowErr["FLOW_NONPOSITIVE"]
    FlowCheck -->|"是"| TargetMode{"是否恰好给定 v_mps 或 rm_pam 之一？"}
    TargetMode -->|"否"| ModeErr["INPUT_PAIR_REQUIRED"]
    TargetMode -->|"是"| UsageOK{"usage 合法？"}
    UsageOK -->|"否"| UsageErr["USAGE_INVALID"]
    UsageOK -->|"是"| SnapOK{"snap 是 up / down / nearest？"}
    SnapOK -->|"否"| SnapErr["SNAP_INVALID"]
    SnapOK -->|"是"| Material["从管材表校验 material"]
    Material --> Temp["确定设计温度：t_k 或用途默认温度"]
    Temp --> Properties["查询该温度下的 rho 与 ν"]
    Properties --> FindSpecs["过滤出该材料的标准规格"]
    FindSpecs --> ChooseTarget{"v_mps 还是 rm_pam？"}
    ChooseTarget -->|"v_mps"| DFromV["由 q_m3s 与 v_mps 计算目标内径"]
    ChooseTarget -->|"rm_pam"| DFromRM["由 r_m 反解管径"]
    DFromV --> Select["根据 snap 在标准管内吸附候选"]
    DFromRM --> Select
    Select --> CalcEntry["用 darcy_weisbach 计算选中管的 v_mps、Re、λ、r_m"]
    CalcEntry --> Warn["对比推荐风速与 100 ~ 400 Pa/m 经验区间"]
    Warn --> Return(["返回 selected、candidates、warnings 与设置"])
```

**图示来源**
- [water_pipe.py:69-179](file://backend/app/core/water_pipe.py#L69-L179)
- [fluid.py:66-119](file://backend/app/core/fluid.py#L66-L119)

### 材料与物性的影响

- **材料**：`material` 必须来自 `pipe_specs.csv` 中的记录。若不存在，返回 `PIPE_MATERIAL_UNKNOWN`，并在 detail 中列出可用材料。材料还会决定粗糙度，当前实现使用该材料第一个规格条目的粗糙度参与沿程阻力计算。
- **用途**：`usage` 除了决定默认平均水温外，还决定推荐流速的分类键。前端通常显示 `"冷冻水"`、`"冷却水"`、`"热水"` 的人类可读名称。
- **水温**：`t_k` 会影响密度、运动黏度和粗糙度所对应的 Re 计算。如果未传，则退回到用途默认平均温度。
- **吸附方向**：
  - `up`：向上选取不小于目标内径的最小标准管，超出系列最大管径时报错。
  - `down`：向下选取不大于目标内径的最大标准管，小于系列最小管径时报错。
  - `nearest`：在所有标准管中选取最接近目标内径的一根。

### 比摩阻反查

当给定 `rm_pam` 而 `v_mps` 为空时，系统不是简单按流速折算管径，而是通过二分法反解管径。反查底层使用 Darcy–Weisbach 沿程阻力计算：雷诺数低于 2300 时取层流摩擦系数；高于 2300 时用 Colebrook–White 迭代，初始值由 Blasius 公式提供，收敛阈值为 `1e-12`。

```mermaid
flowchart TD
    RMStart(["给定 q_m3s 与 rm_target"]) --> Validate["校验流量与比摩阻为正"]
    Validate --> RangeCheck["评估最小管径与最大管径处的实际 r_m"]
    RangeCheck --> TooHigh{"最小管径 r_m 仍低于目标？"}
    TooHigh -->|"是"| RMTooHigh[" RM_TOO_LARGE"]
    TooHigh -->|"否"| TooLow{"最大管径 r_m 仍高于目标？"}
    TooLow -->|"是"| RMTooLow[" RM_TOO_SMALL"]
    TooLow -->|"否"| Binary["二分查找直径"]
    Binary --> Converged{"区间宽度小于 1e-7？"}
    Converged -->|"否"| Binary
    Converged -->|"是"| ReturnD(["返回目标管径])
```

**图示来源**
- [fluid.py:66-119](file://backend/app/core/fluid.py#L66-L119)
- [water_pipe.py:120-179](file://backend/app/core/water_pipe.py#L120-L179)

### 输出中的候选项与警告

除 `selected` 外，响应还返回选中管附近最多三个候选规格，方便前端做二次比较。警告信息主要来自两条工程经验准则：

1. 所选流速超出用途推荐上下限。
2. 比摩阻低于 100 Pa/m，表示管径偏大；高于 400 Pa/m，表示能耗与噪声可能偏高。

**章节来源**
- [routes.py:98-107](file://backend/app/api/v1/routes.py#L98-L107)
- [schemas.py:120-128](file://backend/app/api/v1/schemas.py#L120-L128)
- [water_pipe.py:69-179](file://backend/app/core/water_pipe.py#L69-L179)
- [fluid.py:66-119](file://backend/app/core/fluid.py#L66-L119)
- [dataset.py:159-187](file://backend/app/core/dataset.py#L159-L187)

## WaterPropertiesRequest：水的密度、比热容、黏度与导热系数

### 请求字段

| 字段 | 类型 | 默认值 | 是否必填 | 说明 |
|---|---|---:|---:|---|
| `t_c` | float | 无 | 是 | 摄氏度 |
| `p_pa` | float | 101325.0 | 否 | 绝对压力，单位为 Pa |

### 返回字段

| 字段 | 含义 |
|---|---|
| `t_k` | 绝对温度 |
| `p_pa` | 绝对压力 |
| `rho_kgm3` | 密度 |
| `cp_jkgk` | 比热容 |
| `mu_pas` | 动力黏度 |
| `nu_m2s` | 运动黏度，等于动力黏度除以密度 |
| `lambda_wmk` | 导热系数 |
| `pr` | 普朗特数 |
| `v_m3kg` | 比容 |
| `source` | IAPWS-IF97 |
| `versions` | 接口附加的版本信息 |

### 温度范围

服务端强制要求水温在 0 ℃ ~ 150 ℃ 之间。超出范围时返回 `WATER_T_OUT_OF_RANGE`。CoolProp 内部若发生物性计算失败，也会转换成 `WATER_PROPERTY_FAILED`，并把原始异常信息写入 detail。

**章节来源**
- [routes.py:109-124](file://backend/app/api/v1/routes.py#L109-L124)
- [schemas.py:130-133](file://backend/app/api/v1/schemas.py#L130-L133)
- [water_pipe.py:21-38](file://backend/app/core/water_pipe.py#L21-L38)

## GET 便捷入口与 POST 的等价性

GET 与 POST 两种形式最终调用同一个函数：`water_pipe.water_properties(t_c, p_pa)`。差异只在 HTTP 层获取参数的形式。

| 方式 | 参数位置 | 默认压力 | 推荐场景 |
|---|---|---:|---|
| `GET /api/v1/water/properties?t_c=...&p_pa=...` | URL 查询字符串 | 101325.0 Pa | 浏览器直连、手工验证、快速诊断 |
| `POST /api/v1/water/properties` | JSON 请求体 | 101325.0 Pa | 批量查询、自动化脚本、复杂客户端 |

两者的区别：

1. GET 适合调试，但 URL 长度受限且不适合携带大量查询。
2. POST 更适合与表单或 SDK 配合，可复用同一个 `WaterPropertiesRequest` 结构。
3. 无论哪种方式，温度约束、压力默认值和返回值结构完全一致。
4. `p_pa` 没有强制要求必须等于饱和压力，因此可用于过冷水或压缩液体的简化查询。

```mermaid
flowchart LR
    GetReq["GET /water/properties?t_c=&p_pa="] --> Extract["FastAPI Query 提取"]
    PostReq["POST /water/properties {t_c,p_pa}"] --> Body["FastAPI Body 解析"]
    Extract --> SameFunc["water_pipe.water_properties(t_c, p_pa)"]
    PostReq --> SameFunc
    SameFunc --> Result["相同的物性子对象"]
```

**图示来源**
- [routes.py:109-124](file://backend/app/api/v1/routes.py#L109-L124)
- [water_pipe.py:21-38](file://backend/app/core/water_pipe.py#L21-L38)

**章节来源**
- [routes.py:109-124](file://backend/app/api/v1/routes.py#L109-L124)
- [schemas.py:130-133](file://backend/app/api/v1/schemas.py#L130-L133)

## 请求体与响应样例

以下为概念示意。实际 JSON 字段名应使用文档中的英文小写下划线命名。

### 冷热量转流量

**请求**

```json
{
  "q_kw": 100,
  "dt_k": 5,
  "usage": "chilled"
}
```

**预期响应包含**

- `q_kw`：100。
- `g_m3h`：约 17.16 m³/h。
- `g_m3s`：`g_m3h / 3600`。
- `mass_flow_kgh`：`g_m3h × ρ`。
- `dt_k`：5。
- `t_mean_c`：9.5。
- `t_mean_k`：282.65。
- `water`：该温度下的完整物性。
- `q_approx_kw`：工程近似值。
- `approx_error_pct`：近似值与精确值的百分比误差。
- `formula`：精确公式与工程近似公式文本。
- `source`：IAPWS-IF97。
- `versions`：版本信息。

**测试参考路径**

- [test_heat_flow_100kw_5k](file://backend/tests/test_water_pipe.py#L23-L27)

### 按流速选管径

**请求**

```json
{
  "q_m3s": 0.004766667,
  "material": "焊接钢管",
  "v_mps": 2.0,
  "usage": "chilled",
  "snap": "up"
}
```

**预期响应包含**

- `selected`：选定管的 label、dn、id_m、od_mm、wall_mm、v_mps、rm_pam、re、lambda。
- `candidates`：相邻候选规格。
- `target`：输入 q_m3s、v_mps、rm_pam。
- `water`：该温度下的密度、运动黏度等。
- `recommended_velocity`：用途对应的推荐流速上下限。
- `warnings`：流速与比摩阻经验警告。
- `settings`：material、roughness_mm、t_c、snap。
- `source`：IAPWS-IF97。
- `versions`：版本信息。

**测试参考路径**

- [test_pipe_size_velocity](file://backend/tests/test_water_pipe.py#L37-L41)
- [test_pipe_warning_velocity_high](file://backend/tests/test_water_pipe.py#L49-L52)

### 按比摩阻反查管径

**请求**

```json
{
  "q_m3s": 0.004766667,
  "material": "焊接钢管",
  "rm_pam": 200,
  "usage": "chilled",
  "snap": "up"
}
```

**预期行为**

返回值的 `selected.rm_pam` 落在 100 ~ 400 Pa/m 的工程建议范围内。

**测试参考路径**

- [test_pipe_size_rm_target](file://backend/tests/test_water_pipe.py#L43-L46)

### 60 ℃ 水物性查询

**请求**

```json
{
  "t_c": 60,
  "p_pa": 101325
}
```

**预期响应要点**

- 密度约为 983 kg/m³。
- 比热容约为 4185 J/(kg·K)。
- 运动黏度约为 0.78e-6 m²/s。
- 温度超出 0 ~ 150 ℃ 时将返回 `WATER_T_OUT_OF_RANGE`。
- CoolProp 调用失败时会返回 `WATER_PROPERTY_FAILED`，并在 detail 中保留原始异常消息。

**测试参考路径**

- [test_water_properties_20c](file://backend/tests/test_water_pipe.py#L9-L15)
- [test_water_temperature_range](file://backend/tests/test_water_pipe.py#L61-L62)

**章节来源**
- [test_water_pipe.py:9-62](file://backend/tests/test_water_pipe.py#L9-L62)
- [water_pipe.py:21-67](file://backend/app/core/water_pipe.py#L21-L67)

## 数据模型关系

```mermaid
classDiagram
    class WaterFlowRequest {
        +q_kw
        +g_m3h
        +dt_k
        +t_mean_k
        +usage
    }

    class WaterPipeRequest {
        +q_m3s
        +material
        +v_mps
        +rm_pam
        +usage
        +snap
        +t_k
    }

    class WaterPropertiesRequest {
        +t_c
        +p_pa
    }

    class HeatFlowResult {
        +q_kw
        +g_m3h
        +g_m3s
        +mass_flow_kgh
        +dt_k
        +t_mean_c
        +t_mean_k
        +water
        +q_approx_kw
        +approx_error_pct
        +formula
    }

    class PipeSelectionResult {
        +selected
        +candidates
        +target
        +water
        +recommended_velocity
        +warnings
        +settings
    }

    class WaterPropertyResult {
        +t_k
        +p_pa
        +rho_kgm3
        +cp_jkgk
        +mu_pas
        +nu_m2s
        +lambda_wmk
        +pr
        +v_m3kg
    }

    WaterFlowRequest --> HeatFlowResult : "经 heat_flow_conversion 生成"
    WaterPipeRequest --> PipeSelectionResult : "经 size_pipe 生成"
    WaterPropertiesRequest --> WaterPropertyResult : "经 water_properties 生成"
    HeatFlowResult --> WaterPropertyResult : "使用同一水物性子对象"
```

**图示来源**
- [schemas.py:113-133](file://backend/app/api/v1/schemas.py#L113-L133)
- [water_pipe.py:21-179](file://backend/app/core/water_pipe.py#L21-L179)

## 依赖关系分析

三个端点的依赖集中在 `water_pipe.py`。它对外依赖四项：

1. `dataset.pipe_specs()` 与 `dataset.recommended_velocity()`：读取管材规格、外径、壁厚、粗糙度与推荐流速。
2. `coolprop_rt.CP.PropsSI`：基于 IF97 获取密度、比热容、动力黏度、导热系数、普朗特数。
3. `fluid.darcy_weisbach`：由流量与管径算流速、雷诺数、摩擦系数和比摩阻。
4. `fluid.solve_diameter_for_rm`：由流量和目标比摩阻反解管径。

```mermaid
graph TB
    Routes["路由层 routes.py"] --> Schema["请求模型 schemas.py"]
    Routes --> Core["水系统核心 water_pipe.py"]
    Core --> Error["领域错误 errors.py"]
    Core --> Data["工程数据 dataset.py"]
    Core --> Fluid["流体流体 fluid.py"]
    Core --> CP["CoolProp IF97"]
    Fluid --> Error
    Test["单元测试 test_water_pipe.py"] --> Core
```

**图示来源**
- [routes.py:88-124](file://backend/app/api/v1/routes.py#L88-L124)
- [water_pipe.py:1-13](file://backend/app/core/water_pipe.py#L1-L13)
- [fluid.py:1-15](file://backend/app/core/fluid.py#L1-L15)

**章节来源**
- [water_pipe.py:1-179](file://backend/app/core/water_pipe.py#L1-L179)
- [fluid.py:66-119](file://backend/app/core/fluid.py#L66-L119)
- [dataset.py:159-187](file://backend/app/core/dataset.py#L159-L187)

## 性能与计算特性

1. **CoolProp 调用次数**：每次水流换算法至少调用一次物性查询；每次管道选型也会按用途确定设计温度并查询一次物性。
2. **二分法反查**：反解管径最多循环 120 次，收敛条件为直径搜索区间小于 `1e-7`。
3. **Colebrook–White 迭代**：最多迭代 80 次，精度阈值 `1e-12`，初始值由 Blasius 公式给出，避免从零开始导致发散。
4. **Darcy–Weisbach 复杂度**：单次选择复杂度为常数；`size_pipe` 会额外计算选中管及其前后相邻的两根候选规格，整体仍可视为常数级。
5. **工程近似误差**：`approx_error_pct` 用于衡量 `1.163` 近似与真实 ρc_p 的差异。测试保证该误差远小于 1%，但对不同水温不应把它当作精确换算。

**章节来源**
- [water_pipe.py:21-67](file://backend/app/core/water_pipe.py#L21-L67)
- [fluid.py:66-119](file://backend/app/core/fluid.py#L66-L119)

## 边界条件与异常处理

| 输入场景 | 错误码 | 原因 | 建议处理方式 |
|---|---|---|---|
| Q、G、Δt 全部为空或只有一个/三个非空 | `INPUT_PAIR_REQUIRED` | 必须恰好已知两个量 | 要求补充第三个字段 |
| Q、G、Δt 中出现小于或等于 0 的已填值 | `NONPOSITIVE_INPUT` | 热负荷、流量、温差不能为零或负 | 改为正值 |
| `usage` 不为 chilled / cooled / hot | `USAGE_INVALID` | 用途必须是三者之一 | 改用合法用途 |
| `q_m3s ≤ 0` | `FLOW_NONPOSITIVE` | 体积流量必须为正 | 改为正流量 |
| v_mps 与 rm_pam 同时为空或同时给定 | `INPUT_PAIR_REQUIRED` | 必须指定选管的一个目标 | 明确给出其中一个 |
| `snap` 不是 up / down / nearest | `SNAP_INVALID` | 吸附方向不合法 | 改为 `up`、`down` 或 `nearest` |
| `material` 不在管材表中 | `PIPE_MATERIAL_UNKNOWN` | 管材未登记 | 优先使用 `焊接钢管` 或其他已登记材料 |
| `v_mps ≤ 0` | `VELOCITY_NONPOSITIVE` | 流速必须为正 | 提供正流速 |
| `rm_pam ≤ 0` | `RM_NONPOSITIVE` | 比摩阻必须为正 | 提供正比摩阻 |
| `up` 吸附时目标管径大于标准上限 | `PIPE_SIZE_TOO_LARGE` | 所选工况需要更大管径 | 增大流量、提高流速或更换材料 |
| `down` 吸附时目标管径小于标准下限 | `PIPE_SIZE_TOO_SMALL` | 所选工况需要更小管径 | 降低流量、提高流速或减小目标比摩阻 |
| `rm_pam` 超出可解范围 | `RM_TOO_LARGE` / `RM_TOO_SMALL` | 即使最小或最大管径也达不到目标比摩阻 | 调整目标比摩阻或流量 |
| `t_c < 0` 或 `t_c > 150` | `WATER_T_OUT_OF_RANGE` | 本工具水物性适用范围 | 将水温限制在 0 ~ 150 ℃ |
| CoolProp 计算失败 | `WATER_PROPERTY_FAILED` | 底层物性库报错 | 查看 detail 中的原始错误 |

当 t_mean_k 缺失时，系统不会报错，而是使用用途默认温度：冷冻水 9.5 ℃、冷却水 34.5 ℃、热水 55.0 ℃。这是正常的降级策略，但如果设计任务确实知道供回水平均温度，应尽量显式传入，以避免默认值与实际工况不一致。

```mermaid
stateDiagram-v2
    [*] --> 接收请求
    接收请求 --> 参数校验
    参数校验 --> 物性计算 : 校验通过
    参数校验 --> 报告错误 : 参数不合法
    物性计算 --> 业务计算
    业务计算 --> 返回结果
    物性计算 --> 报告错误 : 温度超限或 CoolProp 失败
    返回结果 --> [*]
    报告错误 --> [*]
```

**图示来源**
- [water_pipe.py:21-179](file://backend/app/core/water_pipe.py#L21-L179)
- [errors.py:8-28](file://backend/app/core/errors.py#L8-L28)

**章节来源**
- [water_pipe.py:21-179](file://backend/app/core/water_pipe.py#L21-L179)
- [fluid.py:66-119](file://backend/app/core/fluid.py#L66-L119)
- [errors.py:8-28](file://backend/app/core/errors.py#L8-L28)
- [test_water_pipe.py:29-62](file://backend/tests/test_water_pipe.py#L29-L62)

## 常见问题排查

1. **三量全空或重复给定**：确认 `q_kw`、`g_m3h`、`dt_k` 中只有两个字段非 null。
2. **Δt 为 0 或负数**：即使其他两量合法，Δt 也不允许为非正值。若为设计极限，应以正向小温差提交。
3. **t_mean_k 缺失**：这不是错误，会使用用途默认温度。如果计算结果与项目手册不一致，请检查用途与默认温度假设。
4. **t_c 超出 0 ~ 150 ℃**：需要先限制查询范围，或用饱和参数查询更合适的状态定义方式。
5. **管材未知**：先用 `GET /meta` 或管线相关元数据接口了解已登记材料，不要硬编码品牌或非标准材质名。
6. **比摩阻无法反解**：检查 `rm_pam` 是否在 100 ~ 400 Pa/m 的常用设计区间；过小或过大都会让可解范围失效。
7. **流速报警**：`warnings` 不等于错误。但若 `max_mps` 超限，应考虑改小管径、增加并联支路或提升泵压头。

**章节来源**
- [test_water_pipe.py:23-52](file://backend/tests/test_water_pipe.py#L23-L52)
- [water_pipe.py:45-67](file://backend/app/core/water_pipe.py#L45-L67)
- [water_pipe.py:120-179](file://backend/app/core/water_pipe.py#L120-L179)

## 总结与建议

水系统三个端点的设计重点在于：

- 把精确的热力换算与工程近似区分开放回，既便于程序化使用，又保留了人工核对手段。
- 管径选型不是单一计算，而是“目标内径 → 标准系列吸附 → 候选对比 → 经验警告”的完整决策链。
- 用途决定默认温度、默认人类可读标签和推荐流速区间；设计人员不应只关注 `v_mps`，还应关注返回的 `warnings`。
- 温度修正集中在 ρ 与 c_p，而不是修改 Δt 单位；这一点与焓差公式的数学意义一致。
- 所有预期错误都以 `DomainError` 表达，错误码适合前端本地化为中文提示，`detail` 适合开发调试。

在实际工程中，建议：

1. 优先传入准确的 `t_mean_k` 或 `t_k`，减少默认温度假设带来的偏差。
2. 冷热量→流量用于方案估算；施工图阶段结合水泵扬程与管网阻力重新核算。
3. 管径选型先把 `rm_pam` 控制在 100 ~ 400 Pa/m，再把流速控制在用途推荐区间内。
4. 60 ℃ 物性适用于热水系统，但注意该端点只提供 IAPWS-IF97 水物性，不提供空气、制冷剂或蒸汽物性。

本节为总结性内容，不直接分析具体代码行，因此不附“章节来源”。