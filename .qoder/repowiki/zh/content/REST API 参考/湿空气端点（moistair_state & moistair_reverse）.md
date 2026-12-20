# 湿空气端点（moistair/state & moistair/reverse）

<cite>
**本文档引用的文件**
- [routes.py](file://backend/app/api/v1/routes.py)
- [schemas.py](file://backend/app/api/v1/schemas.py)
- [moist_air.py](file://backend/app/core/moist_air.py)
- [state.py](file://backend/app/core/state.py)
- [errors.py](file://backend/app/core/errors.py)
- [moist_air.csv](file://docs/validation/moist_air.csv)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构与定位](#项目结构与定位)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件-analysis)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 简介

本章节聚焦服务端 REST API 中「湿空气」相关的两个状态点计算端点，用于在给定任意两个独立热力学参数后，求解完整的湿空气物性集合（干球温度、湿球温度、露点温度、相对湿度、含湿量、比焓、水蒸气分压、饱和压力、比容、密度等）。

后端实现遵循 ASHRAE Fundamentals 湿空气模型：干空气与水蒸气按理想气体混合；饱和线采用 Hyland-Wexler 公式；湿球温度通过迭代求解（容差 0.01 ℃）。API 层只做参数校验、单位换算与序列化，所有物性公式集中在内核模块 `core/moist_air.py`。

需要特别注意的是：**实际代码中的请求体名称与标题所述略有差异**。本端点使用的是通用状态点接口 `/state/point`（携带 `medium=moist_air`）以及专用的 `/moistair/state` 与 `/moistair/reverse` 两个端点。下文以仓库中真实源码为准进行说明。

## 项目结构与定位

湿空气相关逻辑分布在三层：

| 层次 | 文件 | 职责 |
| --- | --- | --- |
| 路由层 | `backend/app/api/v1/routes.py` | 注册 `/moistair/state` 与 `/moistair/reverse`，做入参取值与 `-273.15` 单位转换，再调用内核并打包 metadata |
| 请求模型层 | `backend/app/api/v1/schemas.py` | 定义 `MoistAirStateRequest` 与 `MoistAirReverseRequest` 的字段、默认值与校验 |
| 物性内核 | `backend/app/core/moist_air.py` | Hyland-Wexler 饱和压、含湿量、比焓、比容、湿球、露点、二分法求根、FR-301 状态点、FR-302 反查 |
| 错误处理 | `backend/app/core/errors.py` | 统一的 `DomainError` 领域错误与 `require` 前置校验辅助函数 |
| 对比入口 | `backend/app/core/state.py` | 通用 `state_point` 多介质入口，其中 `medium=moist_air` 与专用端点的差异见后续章节 |

```mermaid
graph TB
    subgraph "路由层 routes.py"
        R1["POST /state/point<br/>StatePointRequest"]
        R2["POST /moistair/state<br/>MoistAirStateRequest"]
        R3["POST /moistair/reverse<br/>MoistAirReverseRequest"]
    end

    subgraph "请求模型 schemas.py"
        S1["MoistAirStateRequest<br/>pair + values + p_pa=101325"]
        S2["MoistAirReverseRequest<br/>h_jkg + other + value + p_pa=101325"]
    end

    subgraph "物性内核 moist_air.py"
        M1["_solve() 两参数求 t,w"]
        M2["state_point() FR-301 全输出"]
        M3["reverse_temperature() FR-302 反查"]
        M4["saturation_pressure_pa()<br/>wet_bulb_c()<br/>dew_point_c()"]
    end

    subgraph "错误 errors.py"
        E1["DomainError / require()"]
    end

    R2 --> S1
    R3 --> S2
    R2 --> M1
    R3 --> M3
    M1 --> M2
    M2 --> M4
    M1 --> E1
    M2 --> E1
    M3 --> E1
```

**图表来源**
- [routes.py:36-70](file://backend/app/api/v1/routes.py#L36-L70)
- [schemas.py:29-50](file://backend/app/api/v1/schemas.py#L29-L50)
- [moist_air.py:237-374](file://backend/app/core/moist_air.py#L237-L374)
- [errors.py:11-27](file://backend/app/core/errors.py#L11-L27)

**小节来源**
- [routes.py:36-70](file://backend/app/api/v1/routes.py#L36-L70)
- [schemas.py:29-50](file://backend/app/api/v1/schemas.py#L29-L50)

## 核心组件

### 1. MoistAirStateRequest — POST /moistair/state

该端点对应 ASHRAE **FR-301**，由任意两个独立参数求出全部湿空气状态量。

#### 请求体结构

| 字段 | 类型 | 必填 | 默认值 | 语义 |
| --- | --- | --- | --- | --- |
| `pair` | `tuple[str, str]` | 是 | — | 两个独立参数的短键对，如 `["t", "rh"]` |
| `values` | `dict[str, float]` | 是 | — | 以短键为名的 SI 值字典，温度用 K，压力用 Pa，比焓用 J/kg，含湿量 kg/kg，相对湿度 % |
| `p_pa` | `float` | 否 | `101325.0` | 大气压力（Pa），缺省为标准海平面大气压 |

`MoistAirStateRequest` 定义于 `schemas.py`：`pair` 无长度限制，`values` 无必填键约束，仅由下游 `_solve()` 校验。

#### pair 参数组合

可支持的状态参数集为 `("t", "tw", "tdp", "rh", "w", "h", "pv")`。互不独立的组合会被拒绝（冗余对）：

- `("tdp", "w")` —— 露点与含湿量一一对应
- `("tdp", "pv")` —— 露点与水蒸气分压一一对应
- `("w", "pv")` —— 含湿量与水蒸气分压一一对应

其余被显式实现的组合分支包括（部分示例）：`t+tw`、`t+tdp`、`t+rh`、`t+w`、`t+h`、`t+pv`、`tw+rh`、`tw+w`、`tw+h`、`tw+pv`、`tdp+rh`、`tdp+h`、`rh+w`、`rh+h`、`rh+pv`、`w+h`、`h+pv` 等。未在 `_solve()` 中分支覆盖的组合将抛出 `PARAM_COMBINATION_UNSUPPORTED`。

#### 自动 -273.15 单位转换逻辑

路由层在调用内核前会做一轮「温度短键」识别：若 `pair[0]` 或 `pair[1]` 属于 `("t", "tw", "tdp")` 之一，则从传入的 `values[...]` 中减去 `273.15`，把开尔文（K）换算为摄氏度（℃）再送入内核；其他短键（`rh`、`w`、`h`、`pv`）保持原值。

这解释了为什么客户端可以传入温度为 K 或 ℃——但注意：`value` 字段在 `other` 为 `tdp` 时同样会执行一次 `value - 273.15` 的转换（见下一节）。

#### 计算流程

1. 校验 `p_pa >= 5000.0`（`PRESSURE_OUT_OF_RANGE`）
2. 校验两短键互不相同且不冗余（`PARAM_DUPLICATE` / `PARAM_REDUNDANT`）
3. `_solve()` 根据 `pair` 落入不同分支，先得到 `t_c`（℃）与 `w`（kg/kg）
4. 校验求解结果落在适用范围 `[T_MIN=-60, T_MAX=100]`（`STATE_OUT_OF_RANGE`）且含湿量非负
5. `state_point()` 一次性计算 ps、pv、rh、h、v、tw、tdp、ws、饱和度比等全量状态量
6. 若 `rh > 100%`，加入「过饱和（φ > 100%），将结露」警告；若 `rh > 95%`，提示接近饱和风险

#### 返回值结构

| 字段 | 说明 |
| --- | --- |
| `pair` | 输入的两个短键 |
| `t_k` | 干球温度（K） |
| `tw_k` | 湿球温度（K） |
| `tdp_k` | 露点温度（K），`None` 表示含湿量为 0 时无定义 |
| `rh_pct` | 相对湿度（%） |
| `w_kgkg` | 含湿量（kg/kg） |
| `h_jkg` | 比焓（J/kg，基准：0℃ 干空气 / 0℃ 饱和水） |
| `pv_pa` | 水蒸气分压（Pa） |
| `ps_pa` | 饱和水蒸气压（Pa） |
| `v_m3kg` | 比容（m³/kg 干空气） |
| `rho_kgm3` | 密度（(1+w)/v） |
| `ws_kgkg` | 饱和含湿量 |
| `degree_of_saturation_pct` | 饱和度百分比 |
| `phase` | 未饱和湿空气 / 饱和湿空气 / 过饱和湿空气 |
| `p_pa` | 使用的大气压 |
| `reference` | 基准描述 |
| `warnings` | 物理风险提示列表 |
| `source` | `"ASHRAE Fundamentals 湿空气模型 + Hyland-Wexler 饱和压力式"` |

**小节来源**
- [routes.py:44-52](file://backend/app/api/v1/routes.py#L44-L52)
- [schemas.py:35-39](file://backend/app/api/v1/schemas.py#L35-L39)
- [moist_air.py:26-35](file://backend/app/core/moist_air.py#L26-L35)
- [moist_air.py:237-317](file://backend/app/core/moist_air.py#L237-L317)

---

### 2. MoistAirReverseRequest — POST /moistair/reverse

该端点对应 ASHRAE **FR-302**：已知比焓 `h` 与另一个参数，求解全部可能的温度解。典型场景是「已知设计焓差与相对湿度，反求干球温度」。

#### 请求体结构

| 字段 | 类型 | 必填 | 默认值 | 语义 |
| --- | --- | --- | --- | --- |
| `h_jkg` | `float` | 是 | — | 目标比焓（J/kg），以 0℃ 干空气 / 0℃ 饱和水为基准 |
| `other` | `Literal["w","rh","tdp","pv"]` | 是 | — | 与 `h` 配对的第二个约束短键 |
| `value` | `float` | 是 | — | `other` 对应的值；SI 单位（含湿量 kg/kg、相对湿度 %、露点 K、分压 Pa） |
| `p_pa` | `float` | 否 | `101325.0` | 大气压力（Pa） |

`MoistAirReverseRequest` 定义于 `schemas.py`，`other` 严格限定为四个短键之一。

#### other/value/p_pa 语义

- `other == "w"`：`value` 为含湿量 kg/kg；此时方程退化为单值求解（含湿量确定后 h 唯一随 t），通常只给出一个解。
- `other == "rh"`：`value` 为相对湿度 %；由于同一 h 下可能对应多个温度（例如低温高湿与高温低湿两条曲线相交），返回多解。
- `other == "tdp"`：`value` 为露点温度 **K**（注意此处不是 ℃），路由层会做 `value - 273.15` 转换为 ℃ 再传给内核。
- `other == "pv"`：`value` 为水蒸气分压 Pa。

#### 反查算法（多解检测）

`reverse_temperature()` 在温度区间 `[-60, 100] ℃` 上以 800 等分步长扫描，逐点构造含湿量并计算 `enthalpy(t, w) - h_jkg`：

1. 逐点求 `val = enthalpy(tt, w) - h_jkg`；遇 `DomainError` 则跳过该点
2. 当相邻两点的 `prev_val * val <= 0`，说明穿过零点，进入二分法 `_bisect_t()` 精化
3. 二分得到的解若已存在（去重阈值 0.01 K），则忽略
4. 若整段扫描均无解，回退到边界 `T_MIN` / `T_MAX` 二次检查

返回结果为「温度解 → 状态点字典」列表。

#### 返回值含义

| 字段 | 含义 |
| --- | --- |
| `solutions` | 所有满足条件的完整状态点字典（同 `state_point` 输出格式） |
| `count` | 解的个数（Python `len(solutions)`） |
| `source` | 数据来源字符串，取自 `moist_air.SOURCE` |

**多解场景**：`other = "rh"` 时，因相同比焓可在两条温湿度曲线上出现，`solutions` 可包含 1～2 个温度；前端应渲染多个可选温度供设计者挑选。**`φ > 100%` 提示**：每个解内部自带 `warnings` 字段，若求解得到的 `rh > 100%`，会包含「过饱和（φ > 100%），将结露；相对湿度按过饱和水蒸气计算」的提示。

**小节来源**
- [routes.py:54-64](file://backend/app/api/v1/routes.py#L54-L64)
- [schemas.py:41-46](file://backend/app/api/v1/schemas.py#L41-L46)
- [moist_air.py:319-374](file://backend/app/core/moist_air.py#L319-L374)

---

### 3. 与 /state/point（medium=moist_air）的差异对比

| 对比维度 | `/state/point`（`medium=moist_air`） | `/moistair/state` |
| --- | --- | --- |
| 请求模型 | `StatePointRequest`（带 `fluid`、`reference`、`p_atm_pa`） | `MoistAirStateRequest`（仅 `pair` + `values` + `p_pa`） |
| 压力参数名 | `p_atm_pa` | `p_pa` |
| 单位处理 | 路由层不做任何 `-273.15` 转换，`values` 必须直接传 SI | 路由层对 `t/tw/tdp` 自动 `-273.15` |
| 多介质 | 通过 `medium` 分发到 dry_air/refrigerant/water/steam | 专属湿空气路径 |
| 适用域 | 通用，含各介质各自允许的 pair 清单 | 针对 ASHRAE 湿空气模型的配对 |

选用建议：
- 只需计算湿空气，优先 `/moistair/state` / `/moistair/reverse`——更简洁，无需指定 `medium`，温度可直接传 K 或 ℃。
- 需要在同一批请求里混算多种介质，或需要自定义参考态（`reference`）/工质（`fluid`），使用 `/state/point`。
- 两者底层都最终落到 `moist_air.state_point` 与 `moist_air.reverse_temperature`，因此物性数值一致。

**小节来源**
- [routes.py:33-43](file://backend/app/api/v1/routes.py#L33-L43)
- [routes.py:44-64](file://backend/app/api/v1/routes.py#L44-L64)
- [schemas.py:18-50](file://backend/app/api/v1/schemas.py#L18-L50)

## 架构总览

```mermaid
sequenceDiagram
    participant Client as "客户端"
    participant Router as "路由 moistair/state"
    participant Schema as "MoistAirStateRequest"
    participant Core as "moist_air.state_point"
    participant Errors as "DomainError"

    Client->>Router: POST {pair, values, p_pa}
    Router->>Schema: Pydantic 校验
    Note over Schema: pair 为双元组，values 为键值表
    Router->>Router: 对 t/tw/tdp 自动 -273.15
    Router->>Core: state_point(pair, a, b, p_pa)
    Core->>Core: _solve(pair, a, b, p_pa) 求 t_c,w
    Core->>Errors: require(p_pa>=5000)
    Core->>Core: saturation_pressure_pa / wet_bulb_c / dew_point_c
    Core-->>Router: 全量状态字典
    Router-->>Client: {结果, warnings, source} + metadata
    Note over Errors: 任一校验失败抛 DomainError(code,message,detail)
```

**图表来源**
- [routes.py:44-52](file://backend/app/api/v1/routes.py#L44-L52)
- [moist_air.py:237-317](file://backend/app/core/moist_air.py#L237-L317)
- [errors.py:11-27](file://backend/app/core/errors.py#L11-L27)

```mermaid
flowchart TD
    Start(["FR-301 输入 pair,a,b,p_pa"]) --> CheckP["校验 p_pa >= 5000"]
    CheckP --> ValidPair{"两参数合法?"}
    ValidPair -->|否| ErrDup["PARAM_DUPLICATE / PARAM_REDUNDANT"]
    ValidPair -->|是| HasT{"是否含 t?"}
    HasT -->|是| GetW["由 w_from_constraint 求 w"]
    HasT -->|否| HasW{"是否含 w?"}
    HasW -->|是| SolveT["由 h/tw/rh 求 t"]
    HasW -->|否| HasTdp{"是否含 tdp?"}
    HasTdp -->|是| DpSolve["由 tdp 转 pv→w 再求 t"]
    HasTdp -->|否| HasH{"是否含 h?"}
    HasH -->|是| HCombo["h+rh/h+tw/h+pv 分支"]
    HasH -->|否| HasRhTw{"rh+tw?"}
    HasRhTw -->|是| RhTwBranch["二分 rh+tw"]
    HasRhTw -->|否| Unsupported["PARAM_COMBINATION_UNSUPPORTED"]
    GetW --> Range{"t∈[-60,100] 且 w>=0?"}
    SolveT --> Range
    DpSolve --> Range
    HCombo --> Range
    RhTwBranch --> Range
    Range -->|否| ErrRange["STATE_OUT_OF_RANGE / HUMIDITY_RATIO_NEGATIVE"]
    Range -->|是| Build["构建 ps,pv,rh,h,v,tw,tdp,..."]
    Build --> Warn{"rh>100% ?"}
    Warn -->|是| W1["加入过饱和警告"]
    Warn -->|否| Check95{"rh>95% ?"}
    Check95 -->|是| W2["加入接近饱和警告"]
    Check95 -->|否| Return(["返回 full state dict"])
    W1 --> Return
    W2 --> Return
    ErrDup --> Return
    ErrRange --> Return
    Unsupported --> Return
```

**图表来源**
- [moist_air.py:237-317](file://backend/app/core/moist_air.py#L237-L317)

## 详细组件分析

### 关键数据流与数据结构

```mermaid
classDiagram
    class DomainError {
        +string code
        +string message
        +Any detail
        +to_dict() dict
    }
    class MoistAirStateRequest {
        +tuple pair
        +dict values
        +float p_pa = 101325
    }
    class MoistAirReverseRequest {
        +float h_jkg
        +str other
        +float value
        +float p_pa = 101325
    }
    class MoistAirCore {
        +saturation_pressure_pa(t_c) float
        +humidity_ratio_from_pv(pv_pa, p_pa) float
        +enthalpy_jkg(t_c, w) float
        +specific_volume(t_c, w, p_pa) float
        +wet_bulb_c(t_c, w, p_pa) float
        +dew_point_c(w, p_pa) float
        +_w_from_constraint(t_c, key, value, p_pa) float
        +_bisect_t(func, lo, hi) float
        +_solve(t_pair, a, b, p_pa) dict
        +state_point(pair, a, b, p_pa) dict
        +reverse_temperature(h_jkg, other, value, p_pa) list
    }

    MoistAirStateRequest --> MoistAirCore : "pair/values/p_pa"
    MoistAirReverseRequest --> MoistAirCore : "h_jkg/other/value"
    MoistAirCore --> DomainError : "raise"
```

**图表来源**
- [errors.py:11-27](file://backend/app/core/errors.py#L11-L27)
- [schemas.py:35-46](file://backend/app/api/v1/schemas.py#L35-L46)
- [moist_air.py:26-374](file://backend/app/core/moist_air.py#L26-L374)

### FR-302 反查时序

```mermaid
sequenceDiagram
    participant Client as "客户端"
    participant Router as "路由 moistair/reverse"
    participant Core as "moist_air.reverse_temperature"
    participant BS as "_bisect_t"

    Client->>Router: POST {h_jkg, other, value, p_pa}
    alt other == "tdp"
        Router->>Router: value = value - 273.15
    end
    Router->>Core: reverse_temperature(h_jkg, other, value, p_pa)
    loop 800 次温度扫描 [-60,100]
        Core->>Core: w = _w_from_constraint(tt, other, value)
        Core->>Core: val = enthalpy(tt, w) - h_jkg
        alt 穿越零点
            Core->>BS: 二分精炼 (prev_t, tt)
            BS-->>Core: t_sol
            Core->>Core: state_point(("t","h"), t_sol, h_jkg)
        end
    end
    Core-->>Router: solutions 列表
    Router-->>Client: {solutions, count, source}
```

**图表来源**
- [routes.py:54-64](file://backend/app/api/v1/routes.py#L54-L64)
- [moist_air.py:319-374](file://backend/app/core/moist_air.py#L319-L374)

## 依赖关系分析

湿空气模块内部依赖紧密：`_solve()` 依赖 `_w_from_constraint`、`wet_bulb_c`、`dew_point_c`、`_bisect_t`；`state_point()` 依赖上述全部子函数及饱和压函数；`reverse_temperature()` 复用 `state_point()` 完成最终格式化。全局常量 `R_DA`、`RWV`、`T_MIN`、`T_MAX`、`SOURCE`、`REFERENCE`、`PARAMS`、`REDUNDANT_PAIRS` 贯穿模块。

```mermaid
graph LR
    PARSER["路由层 routes.py"] --> MODEL["请求模型 schemas.py"]
    MODEL --> CORE["moist_air.py 核心"]
    CORE --> ERR["errors.py DomainError"]
    CORE --> SAT["saturation_pressure_pa"]
    CORE --> WB["wet_bulb_c"]
    CORE --> DP["dew_point_c"]
    CORE --> ENTH["enthalpy_jkg"]
    CORE --> SPV["specific_volume"]
    CORE --> SOLVE["_solve / state_point"]
    SOLVE --> REVERSE["reverse_temperature"]
```

**图表来源**
- [routes.py:36-64](file://backend/app/api/v1/routes.py#L36-L64)
- [moist_air.py:14-23](file://backend/app/core/moist_air.py#L14-L23)
- [moist_air.py:237-374](file://backend/app/core/moist_air.py#L237-L374)

**小节来源**
- [moist_air.py:14-23](file://backend/app/core/moist_air.py#L14-L23)
- [routes.py:36-64](file://backend/app/api/v1/routes.py#L36-L64)

## 性能考量

- 温度扫描规模固定为 800 档（`n = 800`），每档最多一次 `_w_from_constraint` 加一次 `enthalpy_jkg`；遇到二分时额外做一次 `state_point`。单次反查的典型耗时为数十毫秒级，受 CPU 与 Python 解释开销影响。
- 二分最大迭代上限为 120 次（`_bisect_t`）与 100 次（`wet_bulb_c`），收敛判定为 `abs(fm) < 1e-9` 或区间 `< 1e-4` / `< 1e-6`。
- 饱和压函数在正负温区分别走两套公式，避免跨符号跳变。
- 密度由 `(1+w)/v` 推导而非另求 EOS，节省一次物性调用。

## 故障排查指南

| 现象 | 错误码 | 含义与处置 |
| --- | --- | --- |
| `tw < td p`（湿球低于露点） | `TW_ABOVE_T` 的逆方向矛盾 | 物理上不成立：湿球温度不可能低于露点温度（除非处于过冷雾滴区，本模型按标准湿空气假设）。请检查输入温度顺序，改用 `t` 与 `rh`/`w` 等有效组合。 |
| `p_pa` 偏离标准大气压 | `PRESSURE_OUT_OF_RANGE`（当 `< 5000 Pa`） | 海拔修正时大气压不应低于 5 kPa。超出范围时需人工确认输入，或改用 `/state/point` 的 `p_atm_pa`。 |
| 数值收敛失败 | `STATE_UNSOLVABLE` | 二分与网格搜索均未找到异号区间，说明给定参数组合在合理范围内无解。请核对参数是否与 ASHRAE 适用范围（`[-60,100] ℃`）一致。 |
| 温度越界 | `STATE_OUT_OF_RANGE` | 求解温度不在 `[-60,100] ℃`。通常是焓值或相对湿度极端导致，需放宽范围或换参数组合。 |
| 求得到负含湿量 | `HUMIDITY_RATIO_NEGATIVE` | 输入自洽性不足。注意 `w < -1e-9` 时 `_w_from_constraint` 会报 `INPUT_INCONSISTENT`。 |
| 未知短键 | `PARAM_UNKNOWN` | `pair` 或 `other` 中出现非法键。当前允许为 `t,tw,tdp,rh,w,h,pv`。 |
| 参数重复或冗余 | `PARAM_DUPLICATE` / `PARAM_REDUNDANT` | 选择了相同键或互不独立的一对（如 `tdp+w`）。 |

提示机制：当 `rh > 100%` 时，返回体 `warnings` 数组包含「过饱和（φ > 100%），将结露」警告；当 `rh > 95%` 时提示「接近饱和，注意结露风险」。这些警告不影响求解成功，只是物理状态提醒。

**小节来源**
- [moist_air.py:37-40](file://backend/app/core/moist_air.py#L37-L40)
- [moist_air.py:237-317](file://backend/app/core/moist_air.py#L237-L317)
- [errors.py:11-27](file://backend/app/core/errors.py#L11-L27)

## 结论

- `POST /moistair/state` 提供 ASHRAE FR-301 湿空气正向求解，`pair` 取任意两个独立参数，`values` 中 `t/tw/tdp` 自动减 273.15 做 K→℃ 转换，`p_pa` 默认 101325 Pa，输出完整状态点集合及 `warnings`。
- `POST /moistair/reverse` 提供 FR-302 反查，由 `h_jkg` 与 `other/value`（`w/rh/tdp/pv`）反求全部温度解，返回 `{solutions, count, source}`，天然支持多解与 `φ > 100%` 物理提示。
- 与通用 `/state/point`（`medium=moist_air`）相比，专用端点省略了 `medium`/`fluid`/`reference` 等冗余字段，并在路由层主动做单位换算，更适合纯湿空气场景。
- 边界条件上需特别注意：`tw < td p` 属物理矛盾；`p_pa` 过低触发压力下限检查；数值收敛失败会回退到 `STATE_UNSOLVABLE`，前端应据此向用户给出中文错误消息。

[无小节来源：本节为总结性内容，未直接分析具体源码行]