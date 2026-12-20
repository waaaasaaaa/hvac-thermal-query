# 干空气模块（dry_air.py）

<cite>
**本文档引用的文件**
- [backend/app/core/dry_air.py](file://backend/app/core/dry_air.py)
- [backend/app/core/fluid.py](file://backend/app/core/fluid.py)
- [backend/app/core/state.py](file://backend/app/core/state.py)
- [backend/app/core/coolprop_rt.py](file://backend/app/core/coolprop_rt.py)
- [backend/app/core/errors.py](file://backend/app/core/errors.py)
- [backend/tests/test_dry_air.py](file://backend/tests/test_dry_air.py)
- [docs/validation/dry_air.csv](file://docs/validation/dry_air.csv)
- [scripts/validate.py](file://scripts/validate.py)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与适用域](#性能与适用域)
8. [常见问题](#常见问题)
9. [校验数据说明](#校验数据说明)
10. [结论](#结论)

## 引言

本章节聚焦干空气物性计算实现，对象是 `backend/app/core/dry_air.py`。该文件提供 CoolProp Air（R729）状态点计算器 `state_pt`、`state_ph`、`state_ps`，以及密度、黏度、导热系数、比热容、普朗特数等输运物性。它对外暴露统一口径：压力单位 Pa、温度单位 K、比焓 J/kg、比熵 J/(kg·K)、密度 kg/m³、动力黏度 Pa·s、运动黏度 m²/s、导热系数 W/(m·K)、普朗特数无量纲。

干空气路径有两个入口需要区分：

- **CoolProp Air 真实流体模型**：位于 `dry_air.py`，使用 Helmholtz 型状态方程与 Lemmon & Jacobsen 输运关联式，适用于较宽压力范围和较高温度。
- **理想气体 + Sutherland 简并模型**：位于 `fluid.air_properties`，面向首屏风管阻力计算，不依赖物性库，温度范围明确限定为 -173 ~ 200 ℃。

两者在常温常压下密度偏差小于 0.1%，测试中放宽到 0.2% 作为兼容边界。

## 项目结构

干空气模块的文件位置与相邻模块如下：

```mermaid
graph TB
    subgraph "后端热力核心"
        ST["state.py<br/>统一状态点入口"]
        DA["dry_air.py<br/>CoolProp Air 物性"]
        FA["fluid.py<br/>理想气体 Air 简化物性"]
        CR["coolprop_rt.py<br/>CoolProp 运行时封装"]
        ER["errors.py<br/>DomainError、require"]
    end

    subgraph "校验与验证"
        CSV["docs/validation/dry_air.csv<br/>参考表锚点"]
        VAL["scripts/validate.py<br/>校验脚本"]
        TST["tests/test_dry_air.py<br/>单元与回归测试"]
    end

    ST --> DA
    ST --> FA
    DA --> CR
    DA --> ER
    FA --> ER
    VAL --> CSV
    TST --> ST
    TST --> DA
    TST --> FA
```

**图表来源**
- [backend/app/core/state.py:1-50](file://backend/app/core/state.py#L1-L50)
- [backend/app/core/dry_air.py:1-60](file://backend/app/core/dry_air.py#L1-L60)
- [backend/app/core/fluid.py:1-40](file://backend/app/core/fluid.py#L1-L40)

本节不涉及具体函数签名分析，仅描述组织关系。

**Section sources**
- [backend/app/core/dry_air.py:1-60](file://backend/app/core/dry_air.py#L1-L60)
- [backend/app/core/state.py:1-50](file://backend/app/core/state.py#L1-L50)
- [backend/app/core/fluid.py:1-40](file://backend/app/core/fluid.py#L1-L40)

## 核心组件

`dry_air.py` 的核心由四部分组成：

| 组件 | 作用 | 关键常量或输入 |
|---|---|---|
| 公开 API | `state_pt(p_pa, t_k)`、`state_ph(p_pa, h_jkg)`、`state_ps(p_pa, s_jkgk)` | 压力 Pa、温度 K、比焓 J/kg、比熵 J/(kg·K) |
| 区域检查 | `_check_t`、`_check_p`、`_check_solved_t` | 临界温度、状态方程温度上限、压力上限 |
| 基准偏移 | `_reference_shift` | 273.15 K / 101325 Pa 时 h = 0、s = 0 |
| 载荷组装 | `_payload` | 调用 CoolProp 求 D、CPMASS、CVMASS、V、L、H、S，并输出完整状态字典 |

返回字典包含：`medium`、`p_pa`、`t_k`、`v_m3kg`、`rho_kgm3`、`h_jkg`、`s_jkgk`、`cp_jkgk`、`cv_jkgk`、`gamma`、`mu_pas`、`nu_m2s`、`lambda_wmk`、`pr`、`phase`、`reference`、`warnings`、`source`。其中 `v_m3kg = 1 / rho_kgm3`、`nu_m2s = mu_pas / rho_kgm3`、`gamma = cp_jkgk / cv_jkgk`、`pr = cp_jkgk * mu_pas / lambda_wmk`，均由基础量派生。

**Section sources**
- [backend/app/core/dry_air.py:60-173](file://backend/app/core/dry_air.py#L60-L173)

## 架构总览

CoolProp Air 状态点计算控制流如下：

```mermaid
flowchart TD
    ENTRY(["state_pt / state_ph / state_ps"]) --> CHECK_P["检查压力 P_min ~ p_max"]
    ENTRY --> PH_CHECK_P["state_ph / state_ps 只检查压力"]
    CHECK_P --> T_OR_T_SOLVED{"是否为 t+h / t+s"}
    T_OR_T_SOLVED -->|否| CHECK_T["检查温度高于临界温度且低于状态方程上限"]
    T_OR_T_SOLVED -->|是| REJECT_REDUNDANT["抛出 PARAM_REDUNDANT"]
    CHECK_T --> SHIFT["读取基准平移量 Δh、Δs"]
    PH_CHECK_P --> SHIFT
    SHIFT --> CALL_PROP["调用 CoolProp 计算密度、比热、黏度、导热系数、比焓、比熵"]
    CALL_PROP --> WARN["生成超临界、近临界、高温提示"]
    WARN --> BUILD["组装状态点字典"]
    BUILD --> RETURN(["返回状态点"])
```

**图表来源**
- [backend/app/core/dry_air.py:60-173](file://backend/app/core/dry_air.py#L60-L173)
- [backend/app/core/state.py:150-200](file://backend/app/core/state.py#L150-L200)

## 详细组件分析

### 与 fluid.air_properties 的区别与选择场景

`fluid.air_properties(t_c, p_pa=101325.0)` 使用：

- 定压比热容固定为 `1006.0 J/(kg·K)`；
- 动力黏度用 Sutherland 公式：以 173.15 K 的参考值乘以 `(T / 273.15)^1.5 × (273.15 + S) / (T + S)`；
- 密度按理想气体 `p / (R_DA × T)`，干空气常数 `R_DA = 287.05 J/(kg·K)`；
- 导热系数用幂律近似，随 293.15 K 归一化；
- 显式拒绝温度 ≤ -173 ℃，即 `T ≤ 100 K`；
- 返回 `rho_kgm3`、`mu_pas`、`nu_m2s`、`cp_jkgk`、`lambda_wmk`、`pr`。

`dry_air.state_pt` 则走 CoolProp Air：

- 热力性质来自 Helmholtz 型状态方程；
- 输运物性来自 Lemmon & Jacobsen 关联式；
- 密度、比热、黏度、导热系数随压力变化；
- 压力下限 5000 Pa，防止把 kPa 误传入 Pa；
- 温度下限取 Air 临界温度，超过状态方程温度上限直接报错；
- 温度 > 1300 K 时给出警告，但不拦截；状态方程硬上限约 2000 K；
- 返回更完整状态点，包括 `cv_jkgk`、`gamma`、`h_jkg`、`s_jkgk`、`phase`、`reference`、`warnings`。

两种实现的共同点是常温常压下密度偏差 < 0.1%，测试采用不超过 0.2% 的宽松条件。因此：

- 若业务只需管道风阻初算，并且强调首屏快速启动且不依赖物性库，应继续使用 `fluid.air_properties`；
- 若涉及状态点查表、热力循环、湿空气与干空气基准一致性、高压力或高温度，应通过 `dry_air.state_*` 及 `state.state_point("air", ...)` 调用。

**Section sources**
- [backend/app/core/fluid.py:19-45](file://backend/app/core/fluid.py#L19-L45)
- [backend/app/core/dry_air.py:1-30](file://backend/app/core/dry_air.py#L1-L30)
- [backend/tests/test_dry_air.py:34-49](file://backend/tests/test_dry_air.py#L34-L49)

#### 对比要点

| 维度 | `fluid.air_properties` | `dry_air.state_pt` |
|---|---|---|
| 工质模型 | 理想气体 + Sutherland | CoolProp Air 真实流体 |
| 是否读预生成物性表 | 不读，纯公式 | 不读表，实时查询物性库 |
| 依赖 | 无外部库 | 依赖 `coolprop_rt.CP` |
| 温度输入 | `t_c`，单位 ℃ | `t_k`，单位 K |
| 温度限制 | -173 ~ 200 ℃ | 临界温度 ~ 状态方程上限 |
| 压力范围 | 未显式限下限，默认常压 | 5000 Pa ~ `pmax` |
| 输出项 | 密度、黏度、运动黏度、cp、λ、Pr | 含 h、s、cv、γ、相位、警告、源信息 |
| 典型用途 | 风管与局部阻力首屏计算 | 状态点、热力参数、与湿空气基准对齐 |

### 三个公开函数的签名与单位

| 函数 | 参数 | 单位 | 返回值要点 |
|---|---|---|---|
| `state_pt(p_pa, t_k)` | `p_pa`、`t_k` | Pa、K | 同压同温状态点 |
| `state_ph(p_pa, h_jkg)` | `p_pa`、`h_jkg` | Pa、J/kg | 由比焓反解温度后查态 |
| `state_ps(p_pa, s_jkgk)` | `p_pa`、`s_jkgk` | Pa、J/(kg·K) | 由比熵反解温度后查态 |

所有返回字典中的体积比单位为 m³/kg，密度为 kg/m³，动力黏度为 Pa·s，运动黏度为 m²/s，比热为 J/(kg·K)，导热系数为 W/(m·K)，普朗特数为无量纲。比焓和比熵基于 273.15 K / 101325 Pa 的干空气零点，与湿空气模块一致。

**Section sources**
- [backend/app/core/dry_air.py:150-173](file://backend/app/core/dry_air.py#L150-L173)
- [backend/app/core/dry_air.py:60-140](file://backend/app/core/dry_air.py#L60-L140)

### Sutherland 粘度公式与理想气体密度公式

Sutherland 粘度和理想气体密度不在 `dry_air.py`，而是在 `fluid.air_properties`：

- 动力黏度参考值 `MU_0 = 1.716e-5 Pa·s`，对应 273.15 K；
- Sutherland 常数 `SUTHERLAND_S = 110.4 K`；
- 实际黏度按 `MU_0 × (T / 273.15)^1.5 × (273.15 + SUTHERLAND_S) / (T + SUTHERLAND_S)` 计算；
- 理想气体常数 `R_DA = 287.05 J/(kg·K)`；
- 密度按 `ρ = p / (R_DA × T)`。

`dry_air.py` 不使用这两个公式；它从 CoolProp Air 直接求动态黏度 `V`、密度 `D`、比热 `CPMASS` 与导热系数 `L`。这种分工使第一层快速估算和严格状态点计算各自独立，同时又由测试保证常温常压下接近一致。

**Section sources**
- [backend/app/core/fluid.py:13-45](file://backend/app/core/fluid.py#L13-L45)
- [backend/app/core/dry_air.py:120-145](file://backend/app/core/dry_air.py#L120-L145)

### 输运物性 μ、ν、λ、Pr 的温度适用范围

`dry_air.py` 本身没有硬编码“输运物性适用范围”。它把温度上下限交给 CoolProp Air 的状态方程声明：

- 下限为 Air 临界温度，低于该值进入液空两相区，CoolProp 伪纯物质模型不再适合暖通应用；
- 上限为 Air 状态方程的 `Tmax`；
- 温度超出上述范围会抛出 `AIR_T_OUT_OF_RANGE`；
- 压力超出 `P_MIN_PA = 5000 Pa` 到 `pmax` 会抛出 `AIR_P_OUT_OF_RANGE`；
- 由 `h` 或 `s` 反解出的温度若落在临界温度附近浮点误差范围内，会先给 1e-4 K 容差，再夹回临界温度到 `Tmax`；越界仍抛 `STATE_OUT_OF_RANGE`；
- 温度 > 1300 K 时给出高温警告，但不拦截，因为参考表中 NOₓ 生成和离解导致定组分模型偏差增大。

`fluid.air_properties` 则有独立且更早的限制：温度必须大于 100 K，即约 -173 ℃，同时函数文档指明常用口径是 -173 ~ 200 ℃。该限制属于经验范围，而 `dry_air` 的上下界由物性库元数据驱动。

**Section sources**
- [backend/app/core/dry_air.py:70-115](file://backend/app/core/dry_air.py#L70-L115)
- [backend/app/core/fluid.py:23-45](file://backend/app/core/fluid.py#L23-L45)
- [backend/tests/test_dry_air.py:68-114](file://backend/tests/test_dry_air.py#L68-L114)

### 与 state.py 的 air 参数对映射

`state.MEDIA["air"]` 把介质名 `air` 与参数对数组绑定起来：

| `pair` | 语义 | 调用 |
|---|---|---|
| `["p", "t"]` | 压力和温度 | `dry_air.state_pt` |
| `["p", "h"]` | 压力和比焓 | `dry_air.state_ph` |
| `["p", "s"]` | 压力和比熵 | `dry_air.state_ps` |

其他组合会被 `state._air_state` 判定为无效：

- `t` 与 `h`、`s` 与 `t` 抛出 `PARAM_REDUNDANT`；
- `p` 与 `x` 抛出 `PARAM_COMBINATION_UNSUPPORTED`；
- `p` 与 `p` 抛出 `PARAM_DUPLICATE`。

`_air_state` 还允许参数顺序交换，例如 `h` + `p` 仍能落到同一分支，但 `t` + `h` 与 `t` + `s` 始终不被接受。原因在于干空气接近理想气体，比焓与比熵几乎只随温度变化，给定温度无法唯一确定压力；比焓相差 1 kJ/kg 对应的压力差约为 0.4 MPa，反解病态。

```mermaid
flowchart TD
    INPUT(["state.state_point("air", pair, values)"]) --> ALLOWED{"是否在 MEDIA["air"]["pairs"] 中？"}
    ALLOWED -->|"否"| UNSUPPORTED["PARAM_COMBINATION_UNSUPPORTED"]
    ALLOWED -->|"是"| DUP{"两个键是否相同？"}
    DUP -->|"是"| DUPLICATE["PARAM_DUPLICATE"]
    DUP -->|"否"| PAIR{"pair 是哪一组？"}
    PAIR -->|"p+t"| STATE_PT["dry_air.state_pt"]
    PAIR -->|"p+h"| STATE_PH["dry_air.state_ph"]
    PAIR -->|"p+s"| STATE_PS["dry_air.state_ps"]
    PAIR -->|"t+h 或 s+t"| REDUNDANT["PARAM_REDUNDANT"]
```

**图表来源**
- [backend/app/core/state.py:12-17](file://backend/app/core/state.py#L12-L17)
- [backend/app/core/state.py:160-190](file://backend/app/core/state.py#L160-L190)

**Section sources**
- [backend/app/core/state.py:12-17](file://backend/app/core/state.py#L12-L17)
- [backend/app/core/state.py:160-190](file://backend/app/core/state.py#L160-L190)
- [backend/tests/test_dry_air.py:116-149](file://backend/tests/test_dry_air.py#L116-L149)

### 公共调用链与错误处理

`dry_air` 的错误分为三类：

| 错误场景 | 异常类型 | 含义 |
|---|---|---|
| 参数组合无效 | `DOMAIN_ERROR` 中 `PARAM_COMBINATION_UNSUPPORTED` / `PARAM_DUPLICATE` | `state._air_state` 不允许 |
| 温度不在可用区间 | `DomainError`，代码 `AIR_T_BELOW_CRITICAL` 或 `AIR_T_OUT_OF_RANGE` | 低于临界温度或超出状态方程上限 |
| 压力不在可用区间 | `DomainError`，代码 `AIR_P_OUT_OF_RANGE` | 低于 5000 Pa 或高于状态方程压力上限 |
| 反解状态不可用 | `DomainError`，代码 `STATE_OUT_OF_RANGE` | 由 h / s 反解的温度落在液空或越界 |
| 物性库不可用 | `DomainError`，代码 `AIR_CALC_FAILED` | CoolProp 返回异常或适用域读取失败 |

`_call` 负责把 CoolProp 异常转换为带输入快照的 `DomainError`，便于日志排查。

```mermaid
sequenceDiagram
    participant User as "调用方"
    participant State as "state.state_point"
    participant Air as "dry_air.state_pt"
    participant CP as "coolprop_rt.CP"
    participant Errors as "errors.DomainError"

    User->>State: "传入 medium=air、pair=(p,t)"
    State->>Air: "state_pt(p_pa, t_k)"
    Air->>Air: "_check_p"
    Air->>Air: "_check_t"
    Air->>CP: "PropsSI 求 D、CPMASS、CVMASS、V、L、H、S"
    CP-->>Air: "返回数值或异常"
    Air->>Errors: "异常时抛出 DomainError"
    Air-->>State: "返回状态点字典"
    State-->>User: "最终结果"
```

**图表来源**
- [backend/app/core/dry_air.py:60-173](file://backend/app/core/dry_air.py#L60-L173)
- [backend/app/core/state.py:196-200](file://backend/app/core/state.py#L196-L200)

**Section sources**
- [backend/app/core/dry_air.py:60-173](file://backend/app/core/dry_air.py#L60-L173)
- [backend/tests/test_dry_air.py:84-114](file://backend/tests/test_dry_air.py#L84-L114)

## 依赖关系分析

干空气模块直接依赖以下内部模块：

- `coolprop_rt.CP`：CoolProp 运行时代码访问；
- `errors.DomainError` 与 `errors.require`：强制断言与领域错误；
- `state.py`：把 `air` 参数对路由到三个公开方法。

同时，`fluid.air_properties` 与其形成并列依赖关系：测试用二者在同一批常温工况下进行收敛比较，而不构成相互导入。

```mermaid
graph LR
    CORE["dry_air.py"]
    STATE["state.py"]
    FLUID["fluid.py"]
    COOLPROP["coolprop_rt.py"]
    ERRORS["errors.py"]

    STATE --> CORE
    CORE --> COOLPROP
    CORE --> ERRORS
    FLUID --> ERRORS
    TEST["test_dry_air.py"] --> CORE
    TEST --> STATE
    TEST --> FLUID
```

**图表来源**
- [backend/app/core/dry_air.py:25-35](file://backend/app/core/dry_air.py#L25-L35)
- [backend/app/core/state.py:7-10](file://backend/app/core/state.py#L7-L10)
- [backend/app/core/fluid.py:10-13](file://backend/app/core/fluid.py#L10-L13)
- [backend/tests/test_dry_air.py:5-7](file://backend/tests/test_dry_air.py#L5-L7)

**Section sources**
- [backend/app/core/dry_air.py:25-35](file://backend/app/core/dry_air.py#L25-L35)
- [backend/app/core/state.py:7-17](file://backend/app/core/state.py#L7-L17)
- [backend/tests/test_dry_air.py:1-20](file://backend/tests/test_dry_air.py#L1-L20)

## 性能与适用域

`_domain()`、`_reference_shift()` 都使用 `lru_cache(maxsize=1)` 缓存一次运行期的物性库查询结果。这能避免重复读取临界温度、最大温度和 273.15 K / 101325 Pa 基准偏移。真正的物性计算没有被整体缓存，每一次状态点都会向 CoolProp 求值。

适用域策略值得注意：

- 温度不得低于 Air 临界温度；
- 压力不得小于 5000 Pa；
- 压力不得高于状态方程给出的 `pmax`；
- 温度不得高于状态方程给出的 `Tmax`；
- 超过 1300 K 只警告；
- 近临界区提示精度下降；
- 超临界密集状态给出压力不低于临界压力的提示。

这些限制是为了防止 CoolProp 静默外推产生看似合理但物理意义不明的结果，同时也覆盖用户把 kPa 当 Pa 传入的典型输入错误。

**Section sources**
- [backend/app/core/dry_air.py:60-115](file://backend/app/core/dry_air.py#L60-L115)
- [backend/tests/test_dry_air.py:116-134](file://backend/tests/test_dry_air.py#L116-L134)

## 常见问题

### 为什么不提供 t+h 与 t+s 组合

`state._air_state` 显式拒绝了 `{t, h}` 与 `{s, t}` 两个顺序的组合，错误码是 `PARAM_REDUNDANT`。原因是：

- 干空气接近理想气体，比焓和比熵主要取决于温度；
- 给定温度和任意 h 或 s 并不能唯一确定压力；
- 很小的比焓差就对应较大的压力差，导致反解不稳定；
- 因此干空气的状态点定义域被收窄为 `p+t`、`p+h`、`p+s` 三组；
- 如果确实只知道温度和一个与温度强耦合的量，应改用制冷剂或水蒸气等其他介质提供的组合，或补充压力。

**Section sources**
- [backend/app/core/state.py:12-17](file://backend/app/core/state.py#L12-L17)
- [backend/app/core/state.py:160-190](file://backend/app/core/state.py#L160-L190)
- [backend/tests/test_dry_air.py:124-132](file://backend/tests/test_dry_air.py#L124-L132)

### 常温常压下为何建议先看 fluid.air_properties

`fluid.air_properties` 不启动 CoolProp，也不加载 Air 真实流体模型，仅用 `R_DA = 287.05`、`MU_0 = 1.716e-5`、`SUTHERLAND_S = 110.4` 与固定 `cp = 1006.0` 做估算。它的优势是：

- 首屏响应快；
- 可单独用于风管沿程阻力、局部阻力及流速、雷诺数、比摩阻计算；
- 在 -173 ~ 200 ℃ 内稳定返回；
- 与 `dry_air.state_pt` 在 -20 ~ 80 ℃、常压附近比较时，密度偏差不超过 0.2%，黏度偏差不超过 1%。

若计算涉及高压力、高精度热力参数、跨介质基准一致性或状态点溯源，应使用 `dry_air` 路径。

**Section sources**
- [backend/app/core/fluid.py:13-45](file://backend/app/core/fluid.py#L13-L45)
- [backend/tests/test_dry_air.py:34-49](file://backend/tests/test_dry_air.py#L34-L49)

### 为什么会报 AIR_T_BELOW_CRITICAL

低于空气临界温度时，CoolProp 的 `Air` 处于冷双原子流体的低温侧，不再是暖通意义上的“干空气气体”。模块据此拒绝，并要求更高温度。若目标是低温工程中的液空，应更换介质；暖通空调工程中应避免该区间。

**Section sources**
- [backend/app/core/dry_air.py:90-100](file://backend/app/core/dry_air.py#L90-L100)
- [backend/tests/test_dry_air.py:108-114](file://backend/tests/test_dry_air.py#L108-L114)

### 为什么温度高于 1300 K 没有报错而是警告

模块把 1300 K 定义为提示信息阈值，不拦截。原因是有参考表显示，自 1400 K 起空气的比热和导热系数因 NOₓ 生成和分子离解而偏离定组分 Air 模型。该行为保持向后兼容：硬性上限仍是状态方程的 `Tmax`。

**Section sources**
- [backend/app/core/dry_air.py:28-35](file://backend/app/core/dry_air.py#L28-L35)
- [backend/app/core/dry_air.py:120-145](file://backend/app/core/dry_air.py#L120-L145)
- [backend/tests/test_dry_air.py:136-142](file://backend/tests/test_dry_air.py#L136-L142)

## 校验数据说明

`docs/validation/dry_air.csv` 以逗号分隔记录不同温度下的计算值、参考值和相对偏差。字段含义如下：

| 字段 | 含义 | 典型单位 |
|---|---|---|
| `t_k` | 绝对温度 | K |
| `p_pa` | 压力 | Pa |
| `rho_calc_kgm3` | 计算密度 | kg/m³ |
| `rho_ref_kgm3` | 参考密度 | kg/m³ |
| `rho_dev_pct` | 密度相对偏差 | % |
| `cp_calc_kjkgk` | 计算定压比热容 | kJ/(kg·K) |
| `cp_ref_kjkgk` | 参考比热容 | kJ/(kg·K) |
| `cp_dev_pct` | 比热容相对偏差 | % |
| `mu_calc_pas` | 计算动力黏度 | Pa·s |
| `mu_ref_pas` | 参考动力黏度 | Pa·s |
| `mu_dev_pct` | 动力黏度相对偏差 | % |
| `nu_calc_m2s` | 计算运动黏度 | m²/s |
| `nu_ref_m2s` | 参考运动黏度 | m²/s |
| `nu_dev_pct` | 运动黏度相对偏差 | % |
| `lambda_calc_wmk` | 计算导热系数 | W/(m·K) |
| `lambda_ref_wmk` | 参考导热系数 | W/(m·K) |
| `lambda_dev_pct` | 导热系数相对偏差 | % |
| `alpha_calc_m2s` | 计算热扩散率 | m²/s |
| `alpha_ref_m2s` | 参考热扩散率 | m²/s |
| `alpha_dev_pct` | 热扩散率相对偏差 | % |
| `pr_calc` | 计算普朗特数 | 无量纲 |
| `pr_ref` | 参考普朗特数 | 无量纲 |
| `pr_dev_pct` | 普朗特数相对偏差 | % |
| `source` | 数据来源说明 | 文本 |
| `page` | 原始表页码 | 数字 |

每一行都以 Incropera & DeWitt《Fundamentals of Heat and Mass Transfer》附录 A Table A.4 的空气行为参考值来源，并在 `source` 列标注了条目页号。校验脚本 `scripts/validate.py` 中另有 `DRY_AIR_ANCHORS`、`DRY_AIR_P_PA = 100000.0`、`DRY_AIR_TOL`、`DRY_AIR_HIGH_T` 与 `DRY_AIR_PAIR_GRID`，用于把计算值与表格值进行比较，并为高温段单独说明口径。

当前 CSV 中的压力多为 100000 Pa，温度覆盖约 200 K 至 1000 K。`scripts/validate.py` 使用的温度判据放宽到：密度与比热容不超过 0.1%，输运物性和普朗特数不超过 3%，这对应参考表的 3~4 位有效数字精度。

**Section sources**
- [docs/validation/dry_air.csv:1-11](file://docs/validation/dry_air.csv#L1-L11)
- [scripts/validate.py:55-90](file://scripts/validate.py#L55-L90)

## 结论

`dry_air.py` 提供了 CoolProp Air 的严格状态点实现，以压力、温度、比焓、比熵四种 SI 单位为基础，产出完整的输运物性和状态标识。它并不复用 `fluid.air_properties` 的理想气体与 Sutherland 估算，而是各自负责不同场景：前者偏向首屏、低耦合的风管估算，后者面向压力范围更广、热力状态一致的真实 Air 计算。

设计上的关键点有三：

1. 参数对仅限 `p+t`、`p+h`、`p+s`；`t+h` 与 `t+s` 被视为冗余组合。
2. 温度上限和下限来自 CoolProp Air 状态方程声明；-173 ~ 200 ℃ 的经验范围属于 `fluid.air_properties` 的设计约束。
3. 基准与湿空气模块保持一致，从而保障系统级热力参数比较。

遇到计算失败时，应按错误码优先检查压力是否误传为 kPa、温度是否低于临界温度、状态点是否落入液空区，以及在 1300 K 以上的高温场景中使用校验报告里的偏差容忍规则解释定组分模型的偏差。