# 蒸汽端点（steam/saturation、steam/saturation_table、steam/state）

<cite>
**本文档引用的文件**
- [routes.py](file://backend/app/api/v1/routes.py)
- [schemas.py](file://backend/app/api/v1/schemas.py)
- [steam.py](file://backend/app/core/steam.py)
- [state.py](file://backend/app/core/state.py)
- [coolprop_rt.py](file://backend/app/core/coolprop_rt.py)
- [errors.py](file://backend/app/core/errors.py)
- [test_steam.py](file://backend/tests/test_steam.py)
- [openapi-v1.json](file://docs/contracts/openapi-v1.json)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考虑](#性能考虑)
8. [故障排查](#故障排查)
9. [结论](#结论)

## 引言

本章面向“蒸汽”相关的热力参数查询接口，对应 FR-601 饱和水蒸气表以及通用状态点能力。蒸汽分支通过 IAPWS-IF97 区域方程实现，由 CoolProp 的 IF97 后端调用，主要涉及三个 POST 入口：

- `POST /steam/saturation`：根据温度或压力查单点饱和性质。
- `POST /steam/saturation_table`：按温度或压力区间生成饱和表。
- `POST /steam/state`：以任意两个独立参数求解水蒸气状态点。

此外，`POST /state/point` 在介质为 `steam` 时与本模块等价，可作为通用多介质统一入口。整体设计遵循“路由只做校验与分发、物性计算落在内核”的分层原则，输入单位统一采用 SI 基本单位，输出附加来源、参考基准和适用范围警告。

[无需来源，因为本节仅作概念性介绍]

## 项目结构

蒸汽功能分布在 API 层、Schema 层、物理内核层以及测试层四个位置：

| 层次 | 文件 | 职责 |
|---|---|---|
| API 路由 | `routes.py` | 注册 `/steam/saturation`、`/steam/saturation_table`、`/steam/state`，完成请求模型绑定、参数分发与响应包装 |
| Schema 定义 | `schemas.py` | 定义 `SteamSaturationRequest`、`SteamSaturationTableRequest`、`SteamStateRequest` |
| 物理内核 | `steam.py` | IAPWS-IF97 饱和性质、饱和表、状态点计算 |
| 通用状态点 | `state.py` | 按介质分发状态点计算，将 `steam` 路由到水蒸气分支 |
| 底层物性 | `coolprop_rt.py` | CoolProp 进程外实时后端封装 |
| 错误定义 | `errors.py` | `DomainError`、`require` 等域异常与前置校验 |
| 回归测试 | `test_steam.py` | 使用 IAPWS-IF97 官方校验值验证区域 1、区域 2、饱和性质、状态点和边界行为 |

```mermaid
graph TB
    Client["客户端"] --> Routes["FastAPI 路由<br/>backend/app/api/v1/routes.py"]
    Routes --> Schemas["Pydantic 请求模型<br/>backend/app/api/v1/schemas.py"]
    Routes --> SteamCore["蒸汽内核<br/>backend/app/core/steam.py"]
    Routes --> StateCore["通用状态点<br/>backend/app/core/state.py"]
    StateCore --> SteamCore
    SteamCore --> CP["CoolProp IF97 后端<br/>backend/app/core/coolprop_rt.py"]
    SteamCore --> Errors["域错误与校验<br/>backend/app/core/errors.py"]
    Tests["回归测试<br/>backend/tests/test_steam.py"] --> SteamCore
```

**图表来源**
- [routes.py:150-171](file://backend/app/api/v1/routes.py#L150-L171)
- [schemas.py:175-188](file://backend/app/api/v1/schemas.py#L175-L188)
- [steam.py:1-120](file://backend/app/core/steam.py#L1-L120)
- [state.py:1-215](file://backend/app/core/state.py#L1-L215)

**章节来源**
- [routes.py:1-224](file://backend/app/api/v1/routes.py#L1-L224)
- [schemas.py:1-225](file://backend/app/api/v1/schemas.py#L1-L225)
- [steam.py:1-216](file://backend/app/core/steam.py#L1-L216)
- [state.py:1-215](file://backend/app/core/state.py#L1-L215)

## 核心组件

### SteamSaturationRequest

该请求对象用于单点饱和性质查询，包含两个必填字段：

| 字段 | 类型 | 含义 | 限制或默认值 |
|---|---|---|---|
| `by` | 枚举字符串 | 查表自变量方向 | 仅接受 `"temperature"` 或 `"pressure"` |
| `value` | 浮点数 | 查表数值 | `by=temperature` 时为 K；`by=pressure` 时为 Pa |

`by` 决定内部调用路径：`"temperature"` 走温度饱和函数，`"pressure"` 走压力饱和函数。返回体除中间结果外还携带工质标识、饱和温度、饱和压力、比体积、密度、比焓、汽化热、比熵、参考基准、数据来源以及近临界区警告。

**章节来源**
- [schemas.py:175-178](file://backend/app/api/v1/schemas.py#L175-L178)
- [routes.py:150-158](file://backend/app/api/v1/routes.py#L150-L158)
- [steam.py:82-120](file://backend/app/core/steam.py#L82-L120)

### SteamSaturationTableRequest

该请求对象用于整张饱和表查询，字段如下：

| 字段 | 类型 | 含义 | 限制或默认值 |
|---|---|---|---|
| `by` | 枚举字符串 | 对照方向 | 仅接受 `"temperature"` 或 `"pressure"` |
| `start` | 浮点数 | 起始值 | 单位为 K 或 Pa |
| `end` | 浮点数 | 终止值 | 必须严格大于 `start` |
| `step` | 浮点数 | 步长 | 必须大于 0 |

表行数为 `(end - start) / step` 四舍五入取整后再加一，并设有最大行数保护。若请求数据量过大，系统直接拒绝，避免生成超大响应。

**章节来源**
- [schemas.py:180-185](file://backend/app/api/v1/schemas.py#L180-L185)
- [steam.py:90-120](file://backend/app/core/steam.py#L90-L120)
- [test_steam.py:67-90](file://backend/tests/test_steam.py#L67-L90)

### SteamStateRequest

该请求对象用于两参数状态点求解：

| 字段 | 类型 | 含义 |
|---|---|---|
| `pair` | 两元组字符串 | 两个独立状态参数短键 |
| `values` | 字典 | 参数名到 SI 数值的映射 |

支持的参数组合包括 `p-t`、`p-h`、`p-x`、`t-x`。其中 `x` 表示干度，仅适用于蒸汽。参数组合合法性在通用状态点层的 `_water_state` 中检查；进入内核后分别转发至压力-温度、压力-比焓或温度-干度专用求解器。

**章节来源**
- [schemas.py:187-189](file://backend/app/api/v1/schemas.py#L187-L189)
- [routes.py:165-171](file://backend/app/api/v1/routes.py#L165-L171)
- [state.py:160-190](file://backend/app/core/state.py#L160-L190)
- [steam.py:122-216](file://backend/app/core/steam.py#L122-L216)

## 架构总览

蒸汽端点在 FastAPI 路由中接收请求，先交给 Pydantic 做字段类型与取值约束校验；随后由路由函数把参数转给内核函数；最终通过统一的版本信息包装函数返回 JSON。

```mermaid
sequenceDiagram
    participant Client as "客户端"
    participant Router as "FastAPI 路由"
    participant Schema as "Pydantic Schema"
    participant Core as "蒸汽内核"
    participant IF97 as "CoolProp IF97 后端"

    Client->>Router: POST /steam/saturation
    Router->>Schema: 解析 SteamSaturationRequest
    Schema-->>Router: by、value 已校验
    Router->>Core: saturation_at_temperature(value) 或 saturation_at_pressure(value)
    Core->>Core: _check_t 或 _check_p
    Core->>IF97: 求饱和温度或饱和压力
    IF97-->>Core: Tsat 或 Psat
    Core->>IF97: 求 h、s、ρ 等饱和性质
    IF97-->>Core: 饱和性质
    Core-->>Router: 带 source、reference、warnings 的载荷
    Router-->>Client: 带 versions 的最终响应
```

**图表来源**
- [routes.py:150-158](file://backend/app/api/v1/routes.py#L150-L158)
- [steam.py:44-120](file://backend/app/core/steam.py#L44-L120)

```mermaid
sequenceDiagram
    participant Client as "客户端"
    participant Router as "FastAPI 路由"
    participant Core as "通用状态点 state_point"
    participant Steam as "steam 分支"
    participant Solver as "压力-温度/压力-比焓/温度-干度求解器"
    participant IF97 as "CoolProp IF97 后端"

    Client->>Router: POST /steam/state
    Router->>Core: state_point("steam", pair, values)
    Core->>Steam: _water_state
    alt 参数对为 p-t
        Steam->>Solver: state_pt(p, t)
    else 参数对为 p-h
        Steam->>Solver: state_ph(p, h)
    else 参数对为 p-x
        Steam->>Solver: state_tx(t_sat(p), x)
    else 参数对为 t-x
        Steam->>Solver: state_tx(t, x)
    end
    Solver->>IF97: PropsSI 求解状态性质
    IF97-->>Solver: T、P、H、S、D、Cp、相态
    Solver-->>Router: 状态点结果
    Router-->>Client: 带 source、reference 的最终响应
```

**图表来源**
- [routes.py:165-171](file://backend/app/api/v1/routes.py#L165-L171)
- [state.py:150-215](file://backend/app/core/state.py#L150-L215)
- [steam.py:122-216](file://backend/app/core/steam.py#L122-L216)

## 详细组件分析

### POST /steam/saturation：饱和单点查询

该接口以温度或压力确定饱和状态，返回饱和液与饱和蒸汽的体积、密度、比焓、汽化热、比熵等属性，并补充来源与参考基准。

| 操作 | 输入 | 内部路径 | 返回要点 |
|---|---|---|---|
| 温度查压温 | `by="temperature"`、`value` 为 K | `saturation_at_temperature` → `psat` → `_sat_payload` | 饱和温度、饱和压力、液体与蒸汽体积、密度、比焓、汽化热、比熵 |
| 压力查压温 | `by="pressure"`、`value` 为 Pa | `saturation_at_pressure` → `tsat` → `_sat_payload` | 同上，且额外给出当前温度下的饱和值 |

温度与压力范围分别为：

- 最小温度：`273.16 K`
- 最大温度：`1073.15 K`
- 最小压力：`611.657 Pa`
- 最大压力：`100 MPa`
- 临界压力：`22.064 MPa`
- 临界温度：`647.096 K`

当温度接近临界温度附近时，系统会在返回体的 `warnings` 中提示“近临界区，物性变化剧烈，精度下降”。这一行为有助于使用者判断高临界区数据是否仍满足工程精度要求。

#### 1 MPa 饱和性质查询样例

请求体示例：

```json
{
  "by": "pressure",
  "value": 1000000
}
```

预期响应主体包含以下关键项：

| 字段 | 说明 |
|---|---|
| `medium` | `"steam"` |
| `t_sat_k` | 1 MPa 对应的饱和温度，约 453.04 K |
| `p_sat_pa` | 1000000 |
| `v_f_m3kg` | 饱和液比体积 |
| `v_g_m3kg` | 饱和汽比体积 |
| `rho_f_kgm3` | 饱和液密度 |
| `rho_g_kgm3` | 饱和汽密度 |
| `h_f_jkg` | 饱和液比焓，约 762.68 kJ/kg |
| `h_g_jkg` | 饱和汽比焓，约 2777.1 kJ/kg |
| `r_jkg` | 汽化热，约 2014.4 kJ/kg |
| `s_f_jkgk` | 饱和液比熵 |
| `s_g_jkgk` | 饱和汽比熵 |
| `reference.name` | `"IAPWS-IF97"` |
| `source` | `"IAPWS-IF97 区域方程（CoolProp 8.1.0 IF97 后端）"` |

注意 `rho_f_kgm3` 与 `rho_g_kgm3` 由比体积的倒数导出，因此可直接视为“密度”，但不应把它理解为黏度或导热系数等其他输运属性；这些属性不在本接口的标准返回集中。

```mermaid
flowchart TD
    Start(["POST /steam/saturation"]) --> Validate["校验 by、value"]
    Validate --> Branch{"by 等于 temperature？"}
    Branch -->|"是"| ToTemperature["saturation_at_temperature(value)"]
    Branch -->|"否"| ToPressure["saturation_at_pressure(value)"]
    ToTemperature --> CheckT["_check_t 校验温度范围"]
    ToPressure --> CheckP["_check_p 校验压力范围"]
    CheckT --> Tsat["psat 求饱和压力"]
    CheckP --> SatT["tsat 求饱和温度"]
    Tsat --> Payload["_sat_payload 计算饱和性质"]
    SatT --> Payload
    Payload --> NearCritical{"温度接近临界温度？"}
    NearCritical -->|"是"| Warn["添加近临界警告"]
    NearCritical -->|"否"| Normal["正常返回"]
    Warn --> Return["返回完整载荷"]
    Normal --> Return
```

**图表来源**
- [routes.py:150-158](file://backend/app/api/v1/routes.py#L150-L158)
- [steam.py:62-120](file://backend/app/core/steam.py#L62-L120)

**章节来源**
- [routes.py:150-158](file://backend/app/api/v1/routes.py#L150-L158)
- [schemas.py:175-178](file://backend/app/api/v1/schemas.py#L175-L178)
- [steam.py:24-120](file://backend/app/core/steam.py#L24-L120)
- [test_steam.py:37-44](file://backend/tests/test_steam.py#L37-L44)

### POST /steam/saturation_table：饱和整表

该接口以温度或压力自变量生成完整饱和表。其处理逻辑如下：

1. 校验 `by` 只能是 `"temperature"` 或 `"pressure"`。
2. 校验 `step > 0`。
3. 校验 `end > start`。
4. 计算行数，若超过 500 行则直接报错。
5. 逐行生成饱和点，并保留饱和温度、饱和压力、比体积、比焓、汽化热、比熵等字段。

#### 步长选择对精度与性能的影响

| 步长 | 优点 | 缺点 |
|---|---|---|
| 较大 | 行少、响应快、内存占用低 | 可能遗漏两相区拐点附近的细节变化 |
| 较小 | 更贴近连续曲线，便于插值和绘图 | 行数和响应体量增加，接近上限时被拒绝 |

最大行数限制为 500，因此大范围区间不能无限制缩小步长。例如从 0.1 MPa 到 20 MPa 用 0.001 MPa 步长会超出限制；而 0.1 MPa 到 1.6 MPa 用 0.1 MPa 步长会产生 16 行，符合测试中的期望数量。

#### 100 ℃ 到 200 ℃ 饱和表样例

请求体示例：

```json
{
  "by": "temperature",
  "start": 373.15,
  "end": 473.15,
  "step": 10
}
```

响应主体字段：

| 字段 | 含义 |
|---|---|
| `medium` | `"steam"` |
| `by` | `"temperature"` |
| `rows` | 按 `start + i × step` 顺序排列的饱和点数组 |
| `rows[].t_sat_k` | 第 i 行的饱和温度 |
| `rows[].p_sat_pa` | 第 i 行的饱和压力 |
| `rows[].v_f_m3kg` | 饱和液比体积 |
| `rows[].v_g_m3kg` | 饱和汽比体积 |
| `rows[].h_f_jkg` | 饱和液比焓 |
| `rows[].h_g_jkg` | 饱和汽比焓 |
| `rows[].r_jkg` | 汽化热，应近似等于 `h_g_jkg - h_f_jkg` |
| `rows[].s_f_jkgk` | 饱和液比熵 |
| `rows[].s_g_jkgk` | 饱和汽比熵 |
| `warnings` | 警告列表，当前表模式一般保持为空 |
| `reference` | IAPWS-IF97 参考基准 |
| `source` | 数据来源名称 |

```mermaid
flowchart TD
    Start(["POST /steam/saturation_table"]) --> CheckBy["校验 by"]
    CheckBy --> CheckStep["校验 step > 0"]
    CheckStep --> CheckRange["校验 end > start"]
    CheckRange --> ComputeRows["n = round((end - start)/step) + 1"]
    ComputeRows --> OverLimit{"n > 500？"}
    OverLimit -->|"是"| Reject["返回 TABLE_TOO_LARGE"]
    OverLimit -->|"否"| Loop["i 从 0 遍历到 n-1"]
    Loop --> Value["value = start + i × step"]
    Value --> SatPoint["按 by 求饱和点"]
    SatPoint --> Append["追加到 rows"]
    Append --> More{"还有下一行？"}
    More -->|"是"| Loop
    More -->|"否"| Build["构造 rows、warnings、reference、source"]
    Build --> Return(["返回饱和表"])
    Reject --> End(["结束"])
    Return --> End
```

**图表来源**
- [routes.py:159-163](file://backend/app/api/v1/routes.py#L159-L163)
- [steam.py:90-120](file://backend/app/core/steam.py#L90-L120)
- [test_steam.py:67-90](file://backend/tests/test_steam.py#L67-L90)

**章节来源**
- [routes.py:159-163](file://backend/app/api/v1/routes.py#L159-L163)
- [schemas.py:180-185](file://backend/app/api/v1/schemas.py#L180-L185)
- [steam.py:90-120](file://backend/app/core/steam.py#L90-L120)
- [test_steam.py:67-90](file://backend/tests/test_steam.py#L67-L90)

### POST /steam/state：水蒸气状态点

该端点的实现方式是把 `steam` 作为通用介质传入 `state.state_point`：

```python
result = state.state_point("steam", req.pair, req.values)
```

这与 `POST /state/point` 传 `medium="steam"` 的行为完全一致。唯一区别在于：后者允许同时传入 `fluid`、`reference`、`p_atm_pa` 等可选字段；对于蒸汽，这些可选字段不会改变 `_water_state` 的分支路径，因此两者在实际返回结果上等价。

#### 支持参数对

| 参数对 | 说明 |
|---|---|
| `["p", "t"]` | 压力、温度 |
| `["p", "h"]` | 压力、比焓 |
| `["p", "x"]` | 压力、干度 |
| `["t", "x"]` | 温度、干度 |

#### 内部解算流程

```mermaid
flowchart TD
    Entry(["POST /steam/state"]) --> RouteToState["调用 state.state_point(medium=steam, pair, values)"]
    RouteToState --> WaterBranch["_water_state 校验参数对不同介质是否合法"]
    WaterBranch --> PairChoice{"pair 是哪一组？"}
    PairChoice -->|"p-t"| Pt["steam.state_pt"]
    PairChoice -->|"p-h"| Ph["steam.state_ph"]
    PairChoice -->|"p-x"| Px["先求 t_sat(p)，再 steam.state_tx(t, x)"]
    PairChoice -->|"t-x"| Tx["steam.state_tx(t, x)"]
    Pt --> PhasePt["确定相区：过冷液、过热汽、两相、超临界流体等"]
    Ph --> TwoPhaseCheck["按 h 判定两相干度 q"]
    Px --> Quality["q = x"]
    Tx --> Quality
    PhasePt --> Output["输出 P、T、v、ρ、h、s、Cp、phase、reference、source"]
    TwoPhaseCheck --> Output
    Quality --> Output
```

**图表来源**
- [routes.py:165-171](file://backend/app/api/v1/routes.py#L165-L171)
- [state.py:150-215](file://backend/app/core/state.py#L150-L215)
- [steam.py:122-216](file://backend/app/core/steam.py#L122-L216)

#### 两点求解示例：T-s 两点

假设已知同压力下两个比熵，要得到中间状态的比焓与干度，可分两步调用：

第一步：压力-熵求第一个状态点。

```json
{
  "pair": ["p", "s"],
  "values": {"p": 1000000, "s": 6.5}
}
```

第二步：用同一压力和另一个 `s` 值重复调用，得到第二个状态点。

第三步：在业务层按熵差线性插值得到目标比熵对应的 `h` 和 `x`。

该流程是推荐用法，而不是 `steam/state` 内置功能。服务端一次只返回一个确定的状态点。

**章节来源**
- [routes.py:165-171](file://backend/app/api/v1/routes.py#L165-L171)
- [state.py:1-215](file://backend/app/core/state.py#L1-L215)
- [steam.py:122-216](file://backend/app/core/steam.py#L122-L216)

### IAPWS-IF97 区域划分与适用范围

IAPWS-IF97 使用区域方程描述水与水蒸物的热力学性质。本模块通过常量显式记录适用范围：

| 常量 | 值 | 意义 |
|---|---|---|
| `T_MIN_K` | `273.16 K` | IF97 最低适用温度，即三相点 |
| `T_MAX_K` | `1073.15 K` | IF97 最高适用温度，对应约 800 ℃ |
| `P_MIN_PA` | `611.657 Pa` | 最低适用压力 |
| `P_MAX_PA` | `100.0e6 Pa` | 最高适用压力 |
| `P_CRIT_PA` | `22.064 MPa` | 临界压力 |
| `T_CRIT_K` | `647.096 K` | 临界温度 |

IF97 的区域划分如下：

| 区域 | 物理意义 | 典型输入特点 |
|---|---|---|
| 区域 1 | 过冷水 | 压力较高、温度低于同压力下的饱和温度 |
| 区域 2 | 过热蒸汽 | 压力较低、温度高于同压力下的饱和温度 |
| 区域 3 | 临界附近流体 | 靠近临界点，物性变化剧烈 |
| 区域 4 | 饱和线 | 泡点与露点构成的饱和曲线 |
| 区域 5 | 高温低压区 | 用于高温低压区的经验表达式 |

本代码没有显式返回“Region 1/2/3/4/5”标签，而是通过以下方式暴露相近语义：

- `_check_t`、`_check_p` 负责 IF97 全局温度与压力区间。
- `psat`、`tsat` 在达到或超过临界值时报 `STEAM_ABOVE_CRITICAL`。
- `_sat_payload` 对接近临界温度的饱和点给出精度警告。
- `state_pt` 根据 CoolProp 的相态识别输出“过冷液”“过热汽”“两相”“超临界流体”“临界点”“未知”等可读阶段。
- `state_ph` 根据压力、温度与饱和温度比较，推断过冷液、过热汽、两相或超临界流体。
- `state_tx` 校验干度范围 `[0, 1]`，两相状态通过质量加权得到体积、密度、比焓与比熵。

```mermaid
classDiagram
    class SteamKernels {
        +FLUID
        +SOURCE
        +REFERENCE
        +T_MIN_K
        +T_MAX_K
        +P_MIN_PA
        +P_MAX_PA
        +P_CRIT_PA
        +T_CRIT_K
        +_call(output, k1, v1, k2, v2) float
        +_check_t(t_k) void
        +_check_p(p_pa) void
        +tsat(p_pa) float
        +psat(t_k) float
        +saturation_at_pressure(p_pa) dict
        +saturation_at_temperature(t_k) dict
        +saturation_table(by, start, end, step, max_rows) dict
        +_sat_payload(t_k, p_pa) dict
        +state_pt(p_pa, t_k) dict
        +state_ph(p_pa, h_jkg) dict
        +state_tx(t_k, x) dict
    }

    class CoolPropRT {
        +PropsSI(output, k1, v1, k2, v2, fluid)
        +PhaseSI(k1, v1, k2, v2, fluid)
    }

    class DomainErrors {
        +DomainError
        +require(condition, code, message, context)
    }

    SteamKernels --> CoolPropRT : "调用 PropsSI 与 PhaseSI"
    SteamKernels --> DomainErrors : "抛出 STEAM_T_OUT_OF_RANGE、STEAM_P_OUT_OF_RANGE、STEAM_ABOVE_CRITICAL 等"
```

**图表来源**
- [steam.py:12-216](file://backend/app/core/steam.py#L12-L216)
- [errors.py](file://backend/app/core/errors.py)

**章节来源**
- [steam.py:12-216](file://backend/app/core/steam.py#L12-L216)
- [test_steam.py:46-65](file://backend/tests/test_steam.py#L46-L65)

## 依赖关系分析

蒸汽端点的外部依赖包括 CoolProp 的 IF97 后端和全局错误工具。内部依赖链条为：

- 路由层只依赖 Schema、`core.steam` 与 `core.state`。
- `state_point` 根据介质选择不同分支，蒸汽落入 `_water_state`。
- `_water_state` 把状态点任务进一步委派给 `steam.state_pt`、`steam.state_ph`、`steam.state_tx`。
- 所有物性调用经 `_call` 统一进入 `coolprop_rt.CP`。
- 失败一律被包装成带业务码的 `DomainError`。

```mermaid
graph LR
    Routes["routes.py"] --> Schemas["schemas.py"]
    Routes --> Steam["steam.py"]
    Routes --> State["state.py"]
    State --> Steam
    Steam --> CP["coolprop_rt.py"]
    Steam --> Errors["errors.py"]
    Test["test_steam.py"] --> Steam
```

**图表来源**
- [routes.py:1-10](file://backend/app/api/v1/routes.py#L1-L10)
- [state.py:1-10](file://backend/app/core/state.py#L1-L10)
- [steam.py:1-6](file://backend/app/core/steam.py#L1-L6)
- [test_steam.py:1-8](file://backend/tests/test_steam.py#L1-L8)

**章节来源**
- [routes.py:1-224](file://backend/app/api/v1/routes.py#L1-L224)
- [state.py:1-215](file://backend/app/core/state.py#L1-L215)
- [steam.py:1-216](file://backend/app/core/steam.py#L1-L216)
- [test_steam.py:1-90](file://backend/tests/test_steam.py#L1-L90)

## 性能考虑

1. **单点查询成本固定。** 饱和单点最多需要两次饱和线求值，再加若干次物性求值，单次响应开销较低。
2. **整表查询成本随行数线性增长。** 行数由 `(end - start)/step + 1` 决定，CPU 耗时与行数成正比，JSON 体积也随行数增长。
3. **500 行限制降低超大响应风险。** 超过上限的请求在开始生成表格前就被拒绝。
4. **近临界区代价更高。** 临界温度附近的方程梯度较大，既需要更谨慎的业务容差，也可能带来更高的迭代次数。
5. **建议优先使用较合理的步长。** 如 100 ℃ 到 200 ℃ 用 10 K 步长能取得合理精度；仅在需要绘图或高精度插值时缩小步长，并关注行数上限。
6. **状态点查询通常一次调用完成求解。** 如果需要两点之间的中间状态，应在客户端插值，减少冗余请求。

[本节提供通用指导，未直接分析具体代码行，故不附章节来源]

## 故障排查

### 常见错误及修复方案

| 错误表现 | 可能原因 | 修复方式 |
|---|---|---|
| 温度或压力超出范围 | 输入超过 273.16 ~ 1073.15 K 或 611.657 Pa ~ 100 MPa | 调整为 IF97 有效区间 |
| 报告“压力达到或超过临界压力，不存在饱和温度” | `by="pressure"` 且压力 ≥ 22.064 MPa，或 `by="temperature"` 且温度 ≥ 647.096 K | 改为超临界状态点查询，或改用其它介质或方法 |
| 报告步长非正数 | `step <= 0` | 保证 `step > 0` |
| 报告终止值无效 | `end <= start` | 使 `end > start` |
| 报告行数过多 | `(end - start)/step + 1 > 500` | 增大 `step` 或缩小区间 |
| 压力与温度落在两相区状态不唯一 | 对制冷剂或纯工质，`p-t` 落在泡露线之间 | 改为 `p-h`、`p-x` 或 `t-h`、`t-s` |
| 水蒸气参数组合不支持 | 使用了非允许的组合 | 只使用 `p-t`、`p-h`、`p-x`、`t-x` |
| 干度不在有效范围 | 干度小于 0 或大于 1 | 限制在 `[0, 1]` |
| `by` 与 `value` 单位混淆 | `temperature` 用了摄氏度而非开尔文 | 输入单位全部按 SI：K 和 Pa |

### 温度单位混淆

`by=temperature` 的 `value` 必须是开尔文。例如 100 ℃ 应写 373.15 K，而不是 100。这是最容易出错的位置之一。压力单位也必须写成帕斯卡，例如 1 MPa 应写 1000000。

### 区间起止关系导致的无数据

如果 `start == end`，`range(n)` 无法产生任何满足预期的递增序列，代码会触发 `RANGE_INVALID`。因此 `start` 必须严格小于 `end`，`step` 必须严格大于 0，两者共同决定 `n`。

```mermaid
stateDiagram-v2
    [*] --> 校验输入
    校验输入 --> 参数组合非法 : "pair 不被 steam 支持"
    校验输入 --> 步长为零 : "step ≤ 0"
    校验输入 --> 区间无效 : "end ≤ start"
    校验输入 --> 区间过大 : "行数超过 500"
    校验输入 --> 温度越界 : "T < 273.16 K 或 T > 1073.15 K"
    校验输入 --> 压力越界 : "P < 611.657 Pa 或 P > 100 MPa"
    校验输入 --> 超过临界 : "饱和线查询超过临界值"
    校验输入 --> 正常计算
    参数组合非法 --> [*]
    步长为零 --> [*]
    区间无效 --> [*]
    区间过大 --> [*]
    温度越界 --> [*]
    压力越界 --> [*]
    超过临界 --> [*]
    正常计算 --> [*]
```

**图表来源**
- [steam.py:24-120](file://backend/app/core/steam.py#L24-L120)
- [state.py:160-190](file://backend/app/core/state.py#L160-L190)
- [test_steam.py:58-90](file://backend/tests/test_steam.py#L58-L90)

**章节来源**
- [steam.py:24-120](file://backend/app/core/steam.py#L24-L120)
- [state.py:150-215](file://backend/app/core/state.py#L150-L215)
- [test_steam.py:46-90](file://backend/tests/test_steam.py#L46-L90)

## 结论

蒸汽端点围绕 IAPWS-IF97 提供三类能力：单点饱和查询、饱和整表查询和两参数状态点求解。它们的共同特点是：

- 输入严格按 SI 单位组织，温度用 K，压力用 Pa，比焓用 J/kg，比熵用 J/(kg·K)，干度无量纲。
- 单点查询返回饱和液与饱和蒸汽的体积、密度、比焓、汽化热、比熵，并附带来源与参考基准。
- 整表查询返回等距 `rows` 数组，行数受 500 行上限控制；步长需要在精度与响应体量之间权衡。
- 状态点查询支持 `p-t`、`p-h`、`p-x`、`t-x`，并通过 `POST /state/point` 的 `medium="steam"` 完全等价调用。
- 超出 IF97 适用范围、接近临界区、两相区状态不唯一、步长非法、区间反向、参数组合不支持等情况都会返回明确的业务错误码或警告。

对于工程用户，推荐先把单位统一到 SI，再用饱和单点确认边界条件，最后按需选择饱和整表或状态点求解。复杂的热力路径应由业务层组合多次端点调用，并由客户端完成插值与符号处理。

[本节为总结，不直接分析具体代码行，故不附章节来源]