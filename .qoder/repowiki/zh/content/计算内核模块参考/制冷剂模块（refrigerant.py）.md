# 制冷剂模块（refrigerant.py）

<cite>
**本文档引用的文件**   
- [refrigerant.py](file://backend/app/core/refrigerant.py)
- [coolprop_rt.py](file://backend/app/core/coolprop_rt.py)
- [dataset.py](file://backend/app/core/dataset.py)
- [errors.py](file://backend/app/core/errors.py)
- [test_refrigerant.py](file://backend/tests/test_refrigerant.py)
- [refrigerant_anchors.csv](file://docs/validation/refrigerant_anchors.csv)
- [校验报告.md](file://docs/校验报告.md)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考虑](#性能考虑)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：锚点字段与校验策略](#附录锚点字段与校验策略)

## 简介

制冷剂模块面向 FR-201~FR-204 相关需求，提供 R134a、R22、R410A、R32、R404A、R717、R290、R744、R1234yf、R407C 等常用工质的饱和表、过热蒸汽及两相区物性查询。它不维护独立的预生成物性表，而是通过 CoolProp 调用 Helmholtz 型多参数状态方程实时计算；焓与熵以 IIR 为默认基准，并可按基准常数平移。

模块的目标是在保证工程精度（饱和压力对 ASHRAE/NIST 锚点最大偏差约 +0.22%，IIR 基准自检满足教科书约定）的前提下，避免首屏启动时承担物性库导入开销，并通过 `pt_table()` 输出可直接用于教学对照的 P-T 表。

**节来源**
- [refrigerant.py:1-12](file://backend/app/core/refrigerant.py#L1-L12)
- [校验报告.md:1-9](file://docs/校验报告.md#L1-L9)

## 项目结构

制冷剂逻辑位于后端应用的核心层中，采用“数据目录 → 内核 API → CoolProp 物性库”的分层组织。数据侧使用通用 CSV 加载器统一校验列名、编码和空文件；物性侧通过延迟懒对象访问 CoolProp，避免在热路径上阻塞 GIL。

```mermaid
graph TB
    Data["CSV 工质目录<br/>refrigerants.csv"] --> Loader["数据集加载器<br/>dataset.load_csv()"]
    Loader --> API["制冷剂内核 API<br/>refrigerant.py"]
    API --> Lazy["延迟物性模块<br/>coolprop_rt.CP"]
    Lazy --> CP["CoolProp 8.1.0<br/>CoolProp.CoolProp"]
    API --> Errors["领域错误<br/>DomainError"]
    API --> Anchors["校验锚点<br/>refrigerant_anchors.csv"]
```

**图示来源**
- [refrigerant.py:1-18](file://backend/app/core/refrigerant.py#L1-L18)
- [coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)
- [dataset.py:1-50](file://backend/app/core/dataset.py#L1-L50)

**节来源**
- [refrigerant.py:1-18](file://backend/app/core/refrigerant.py#L1-L18)
- [dataset.py:20-50](file://backend/app/core/dataset.py#L20-L50)
- [coolprop_rt.py:1-20](file://backend/app/core/coolprop_rt.py#L1-L20)

## 核心组件

### 常量与基准机制

| 名称 | 类型 | 含义 |
| --- | --- | --- |
| `SOURCE` | 字符串 | 标注数据来源为 CoolProp 8.1.0，基于 Helmholtz 型多参数状态方程，并引用 REFPROP / ASHRAE 数据源 |
| `DEFAULT_REFERENCE` | 字符串 | 默认基准键为 `IIR` |
| `REFERENCES` | 字典 | 记录可用基准及其说明，包括 IIR、ASHRAE、NBP 和 CoolProp 内置默认基准 |
| `_shift_cache` | 缓存 | 按 `(流体, 基准)` 缓存相对 IIR 的焓/熵偏移量 |
| `_lock` | 锁 | 保护基准切换过程中的共享状态读写 |

基准转换并不重新求解状态方程，而是先读取同一参考态（300 K、1 MPa）下两种基准的 H、S，再以差值作为 `(Δh, Δs)`。若某个基准不可用，则回退为 `(0.0, 0.0)`，最后总会尝试将基准恢复为 IIR。

### 工质目录与 `fluids()`

`fluids()` 是对 `dataset.refrigerants()` 的薄封装，返回由 CSV 行转成的元组。该 CSV 必须在启动时登记以下列：`fluid`、`name`、`family`。缺失任一项会触发 `DATA_FILE_INVALID`，并在响应中给出具体列名。

| 字段 | 类型 | 用途 |
| --- | --- | --- |
| `fluid` | 字符串 | CoolProp 工质标签，如 `R134a` |
| `name` | 字符串 | 可读名称，用于界面展示 |
| `family` | 字符串 | 工质族谱标签 |

`_check_fluid()` 通过逐行比对 `fluid` 字段验证工质是否可查；不在目录中的请求返回 `FLUID_UNKNOWN`，并同时列出允许值，便于前端补全建议。

### 公开 API

| 函数 | 输入要点 | 返回值要点 | 异常 |
| --- | --- | --- | --- |
| `saturation_at_pressure` | 压力与可选基准 | 泡露点温度、密度、h_f/h_g/s_f/s_g、汽化潜热、滑移及警告信息 | `SATURATION_FAILED` |
| `saturation_at_temperature` | 温度与可选基准 | 泡露点压力及相同物性集合 | `SATURATION_FAILED` |
| `superheated` | 压力、过热温度、可选基准 | 过热度、比容、密度、h/s/cp/cv、相名及临界警告 | `SUPERHEAT_BELOW_SAT` |
| `two_phase` | (P,h)、(P,x) 或 (T,x) | 干度、体积、密度、h/s，并嵌套原饱和载荷 | `PHASE_MISMATCH`、`QUALITY_OUT_OF_RANGE` |
| `pt_table` | 方向、范围、步长、可选基准 | 最多 500 行的标准 P-T 对照表 | 范围、步长、行数非法时报 `RANGE_INVALID`、`STEP_NONPOSITIVE`、`TABLE_TOO_LARGE` |

### 内部调用辅助

- `_call(output, k1, v1, k2, v2)`：把 CoolProp 标量结果转为浮点，捕获底层异常并包装为 `PROPERTY_CALC_FAILED`。
- `_phase_name(...)`：把 CoolProp 相字符串映射到中文状态，缺省时返回“未知”。
- `_domain(fluid)`：汇总三重点附近下限、临界温度、最低可用压力和临界压力。
- `_check_t`、`_check_p`：判断温度与压力是否在三相点下限之上、临界点之下。
- `_near_critical`：当温度距临界温度不超过 2 K 时返回精度下降警告。
- `_sat_payload`：统一产出饱和载荷，同时注入基准说明、临界警告和混合物滑移提示。

**节来源**
- [refrigerant.py:14-18](file://backend/app/core/refrigerant.py#L14-L18)
- [refrigerant.py:20-32](file://backend/app/core/refrigerant.py#L20-L32)
- [refrigerant.py:34-48](file://backend/app/core/refrigerant.py#L34-L48)
- [refrigerant.py:50-90](file://backend/app/core/refrigerant.py#L50-L90)
- [refrigerant.py:92-120](file://backend/app/core/refrigerant.py#L92-L120)
- [refrigerant.py:122-160](file://backend/app/core/refrigerant.py#L122-L160)
- [refrigerant.py:162-200](file://backend/app/core/refrigerant.py#L162-L200)
- [refrigerant.py:201-340](file://backend/app/core/refrigerant.py#L201-L340)

## 架构总览

```mermaid
sequenceDiagram
    participant Caller as "上层业务"
    participant Ref as "制冷剂内核"
    participant DS as "数据集加载器"
    participant RT as "延迟预热代理"
    participant Prop as "CoolProp 物性库"

    Caller->>Ref: "saturation(p/t)"
    Ref->>DS: "refrigerants()"
    DS-->>Ref: "fluid/name/family 元组"
    Ref->>RT: "PropsSI(...) 首次访问"
    RT->>Prop: "import 并缓存模块"
    Prop-->>RT: "标量物性"
    RT-->>Ref: "浮点值"
    Ref->>Ref: "_shift() 计算基准偏移"
    Ref-->>Caller: "饱和载荷 + reference + warnings + source"
```

**图示来源**
- [refrigerant.py:20-120](file://backend/app/core/refrigerant.py#L20-L120)
- [refrigerant.py:201-240](file://backend/app/core/refrigerant.py#L201-L240)
- [coolprop_rt.py:38-84](file://backend/app/core/coolprop_rt.py#L38-L84)

## 详细组件分析

### 基准偏移 `_shift()`

基准切换的关键思路是保持状态方程不变，只对 h 和 s 加上相对于 IIR 的常数偏移。实现流程如下：

```mermaid
flowchart TD
    Start(["进入 _shift"]) --> Validate{"基准属于 REFERENCES？"}
    Validate -->|否| Raise["抛出 REFERENCE_UNKNOWN"]
    Validate -->|是| IsIIR{"是否等于 IIR？"}
    IsIIR -->|是| ReturnZero["直接返回 0.0, 0.0"]
    IsIIR -->|否| CacheHit{"_shift_cache 命中？"}
    CacheHit -->|是| ReturnCache["返回缓存偏移"]
    CacheHit -->|否| SetIIR["设置 IIR 基准"]
    SetIIR --> ReadIIR["读 300 K/1 MPa 下 H₀、S₀"]
    ReadIIR --> SetRef["切换到目标基准"]
    SetRef --> ReadRef["读同状态 H₁、S₁"]
    ReadRef --> Shift["计算 (H₁-H₀ , S₁-S₀)"]
    Shift --> Restore["切回 IIR 并写入缓存"]
    Restore --> ReturnShift["返回偏移"]
```

**图示来源**
- [refrigerant.py:50-90](file://backend/app/core/refrigerant.py#L50-L90)

关键行为包括：

1. 非 IIR 基准先在 `(流体, 基准)` 维度查找缓存。
2. 基准切换过程使用全局锁，防止并发重复初始化。
3. 所有计算都固定在同一参考态 300 K、1 MPa 上进行差分，因此偏移量仅取决于基准定义差异。
4. `try/finally` 保证最终恢复 IIR；失败分支回退为零偏移，避免后续调用连带失败。

测试用例明确要求切换基准后差值保持不变：`ash.h_g_jkg - ash.h_f_jkg` 与 `iir` 版本一致，而绝对焓不应相等。这确认了 `REFERENCE` 的作用是纯平移，而非改写状态方程本身。

**节来源**
- [refrigerant.py:50-90](file://backend/app/core/refrigerant.py#L50-L90)
- [test_refrigerant.py:28-34](file://backend/tests/test_refrigerant.py#L28-L34)

### 临界区警告与泡露点区间判断

两个阶段会参与临界判断：

| 位置 | 触发条件 | 输出 |
| --- | --- | --- |
| `_near_critical` | `Tcrit - t_k ≤ 2.0` | “近临界区，物性变化剧烈，精度下降” |
| `_sat_payload` | `min(t_bubble, t_dew) > Tcrit - 2.0` | 追加 `_near_critical` 警告 |
| `_sat_payload` | `abs(t_dew - t_bubble) > 0.5 K` | “混合物存在温度滑移……请按用途选取” |

因此，所谓“气泡/露点区间判断”并非直接比较单个温度，而是检查两条饱和曲线之间的距离是否明显，同时检查两者最低值是否逼近临界温度。对于纯工质，泡点等于露点；对于 R410A、R407C 等共沸/非共混物，滑移会被检测并在 `warnings` 中提示，且两相结果继承该警告列表。

**节来源**
- [refrigerant.py:116-120](file://backend/app/core/refrigerant.py#L116-L120)
- [refrigerant.py:138-160](file://backend/app/core/refrigerant.py#L138-L160)
- [refrigerant.py:242-300](file://backend/app/core/refrigerant.py#L242-L300)
- [test_refrigerant.py:36-43](file://backend/tests/test_refrigerant.py#L36-L43)

### `saturation`、`superheated`、`two_phase`、`pt_table` 的数据流

```mermaid
flowchart LR
    P["压力 p"] --> SatP["saturation_at_pressure"]
    T["温度 t"] --> SatT["saturation_at_temperature"]
    SatP --> Payload["_sat_payload"]
    SatT --> Payload
    Payload --> OutSat["饱和载荷字典"]
    P2["p + t"] --> Sh["superheated"]
    Sh --> ShOut["过热载荷"]
    Px["p_or_t + x|h"] --> Tp["two_phase"]
    Tp --> TwoOut["两相载荷"]
    Range["by + start + end + step"] --> Pt["pt_table"]
    Pt --> Rows["最多 500 行饱和表"]
```

**图示来源**
- [refrigerant.py:162-340](file://backend/app/core/refrigerant.py#L162-L340)

各函数的典型返回结构可归纳如下：

| 返回对象 | 必需字段 | 说明 |
| --- | --- | --- |
| 饱和载荷 | `fluid`、`t_bubble_k`、`t_dew_k`、`p_bubble_pa`、`p_dew_pa`、`rho_f_kgm3`、`rho_g_kgm3`、`v_f_m3kg`、`v_g_m3kg`、`h_f_jkg`、`h_g_jkg`、`s_f_jkgk`、`s_g_jkgk`、`latent_heat_jkg` | 由 `_sat_payload` 统一构造 |
| 过热载荷 | `fluid`、`t_k`、`p_pa`、`t_sat_k`、`superheat_k`、`v_m3kg`、`rho_kgm3`、`h_jkg`、`s_jkgk`、`cp_jkgk`、`cv_jkgk`、`phase` | `phase` 经 `_phase_name` 转换为中文 |
| 两相载荷 | `fluid`、`p_pa`、`t_bubble_k`、`t_dew_k`、`x`、`v_m3kg`、`rho_kgm3`、`h_jkg`、`s_jkgk`、`sat` | 顶层再嵌套一次饱和载荷供复用 |
| 温度-压力表 | `fluid`、`by`、`step`、`rows[]` | `rows[i]` 含对应方向下的泡露点、压力和滑移 |
| 公共元数据 | `reference.name`、`reference.description`、`warnings[]`、`source` | 每次调用都会附带 |

基准信息以嵌套字典形式返回，确保 API 使用者可以打印当前使用的基准说明而不必猜测键值。

**节来源**
- [refrigerant.py:138-160](file://backend/app/core/refrigerant.py#L138-L160)
- [refrigerant.py:201-240](file://backend/app/core/refrigerant.py#L201-L240)
- [refrigerant.py:242-340](file://backend/app/core/refrigerant.py#L242-L340)

### 冷却器物性调用 `_call`

`_call` 是整个物性访问的唯一安全通道。它接受目标物理量和两组自变量键值对，再将结果强制转为 Python 浮点数。任何底层异常都被包装成 `PROPERTY_CALC_FAILED`，携带工质名、原始异常消息和输入快照，方便调试。

实际被调用的物性包括：

| 输出参数 | 示例 | 用途 |
| --- | --- | --- |
| `H` | 比焓 | 饱和液、饱和汽和基准平移 |
| `S` | 比熵 | 饱和载荷及基准偏移 |
| `D` | 密度 | 泡点与露点密度 |
| `CPMASS` | 定压比热 | 过热状态返回 cp |
| `CVMASS` | 定容比热 | 过热状态返回 cv |
| `T`、`P` | 状态反解 | 两相平均温度、PT 表插值 |
| `PhaseSI` | 相区域 | 返回 `phase` 中文名称 |

**节来源**
- [refrigerant.py:92-115](file://backend/app/core/refrigerant.py#L92-L115)
- [refrigerant.py:162-180](file://backend/app/core/refrigerant.py#L162-L180)
- [refrigerant.py:214-238](file://backend/app/core/refrigerant.py#L214-L238)

### 与 CoolProp 延迟预热的依赖

`refrigerant.py` 只写 `from .coolprop_rt import CP`，并不会立即导入真正的 CoolProp 模块。真正导入发生在第一次访问 `CP.PropsSI`、`CP.PhaseSI` 等方法时。预热线程则在进程启动后由生命周期接口发起后台加载，从而避免首屏占用 GIL。

| 方法 | 作用 | 触发时机 |
| --- | --- | --- |
| `ready()` | 判断是否已可用 | 无需导入物性库 |
| `version()` | 读取包元数据版本号 | 优先走 dist 元数据 |
| `ensure()` | 返回已初始化的 CoolProp 模块 | 第一次真实访问属性时同步完成 |
| `start()` | 启动后台预热线程 | `/lifecycle/stream` 首次心跳 |

这意味着制冷剂的第一个调用既可能是“等待预热线程完成”，也可能是“线程内再次导入模块”；由于 Python 的模块导入锁保证第二次调用只会等待，不会产生重复初始化。无浏览器运行时也会按既有语义即时预热。

**节来源**
- [coolprop_rt.py:1-20](file://backend/app/core/coolprop_rt.py#L1-L20)
- [coolprop_rt.py:22-84](file://backend/app/core/coolprop_rt.py#L22-L84)
- [refrigerant.py:8-9](file://backend/app/core/refrigerant.py#L8-L9)

## 依赖关系分析

```mermaid
classDiagram
    class RefrigerantAPI {
        +fluids()
        +saturation_at_pressure()
        +saturation_at_temperature()
        +superheated()
        +two_phase()
        +pt_table()
        +_shift()
        +_call()
        +_phase_name()
        +_domain()
        +_check_t()
        +_check_p()
        +_near_critical()
    }
    class DatasetLoader {
        +refrigerants()
        +load_csv()
    }
    class DelayedCP {
        +PropsSI()
        +PhaseSI()
        +set_reference_state()
        +ready()
        +ensure()
        +start()
    }
    class DomainError {
        +code
        +message
        +context
    }
    RefrigerantAPI --> DatasetLoader : "读取 fluids() 目录"
    RefrigerantAPI --> DelayedCP : "通过 CP 获取物性"
    RefrigerantAPI --> DomainError : "抛出领域错误"
    DelayedCP --> DelayedCP : "ensure() 互斥初始化"
```

**图示来源**
- [refrigerant.py:14-200](file://backend/app/core/refrigerant.py#L14-L200)
- [dataset.py:52-105](file://backend/app/core/dataset.py#L52-L105)
- [coolprop_rt.py:38-84](file://backend/app/core/coolprop_rt.py#L38-L84)

直接依赖包括：

| 依赖 | 依赖方式 | 风险点 |
| --- | --- | --- |
| `dataset.refrigerants()` | 静态调用 | 若 `refrigerants.csv` 缺少列或为空，会在启动期报错 |
| `coolprop_rt.CP` | 懒属性访问 | 冷启动首次调用可能阻塞，预热失败则由 `ensure()` 重新抛错 |
| `errors.DomainError` | 业务异常 | 所有输入域错误均带可机器解析的 `code` |

`pt_table` 还会递归复用 `saturation_at_temperature` 或 `saturation_at_pressure`，因此其错误路径天然继承饱和求解失败、边界检查与基准校验逻辑。

**节来源**
- [refrigerant.py:14-20](file://backend/app/core/refrigerant.py#L14-L20)
- [refrigerant.py:242-340](file://backend/app/core/refrigerant.py#L242-L340)
- [coolprop_rt.py:38-84](file://backend/app/core/coolprop_rt.py#L38-L84)

## 性能考虑

1. **基准偏移缓存**：`(fluid, reference)` 组合只计算一次，后续重载直接返回 `(Δh, Δs)`。
2. **单次计算固定参考态**：偏移计算集中在 300 K、1 MPa，不需要遍历状态空间。
3. **物性调用集中包装**：所有标量请求都经过 `_call`，便于未来加入重试、超时或监控指标。
4. **预热与首屏隔离**：CoolProp 导入成本被移出首屏路径；页面首次心跳后再预热，使用户在打开制冷剂界面前已完成最重的导入。
5. **表格规模上限**：`pt_table` 将行数限制为 500，防止一次性产生超大数据集导致序列化或网络传输开销。
6. **基准切换最小副作用**：虽然 `set_reference_state` 可能引发内部状态切换，但始终在 `finally` 中切回 IIR，避免跨请求污染。

[本节为通用指导，不涉及具体代码片段，故不提供节来源]

## 故障排查指南

| 现象 | 常见原因 | 定位方式 |
| --- | --- | --- |
| `FLUID_UNKNOWN` | `fluid` 未在 `refrigerants.csv` 中登记 | 查看异常上下文中的 `allowed` 列表，从 `fluids()` 取合法值 |
| `REFERENCE_UNKNOWN` | 基准名拼写错误或使用非注册键 | 核对 `REFERENCES` 的键 |
| `T_ABOVE_CRITICAL` / `P_ABOVE_CRITICAL` | 输入达到或超过临界点 | 改用超临界查询，或先调用 `fluid_info()` 获取 `t_critical_k`、`p_critical_pa` |
| `T_BELOW_TRIPLE` / `P_BELOW_MIN` | 低于三相点附近可用域 | 调整温度或压力，或换用适合低温/高压的工质 |
| `SUPERHEAT_BELOW_SAT` | 给定温度不高于该压力下的饱和温度 | 改为饱和查询或两相区查询 |
| `PHASE_MISMATCH` | 给定焓对应的干度超出 `[0, 1]` | 检查输入是否已进入过冷或过热区 |
| `QUALITY_OUT_OF_RANGE` | 干度小于 0 或大于 1 | 归一化后重新传入 |
| `PROPERTY_CALC_FAILED` | 超出状态方程适用域 | 检查 `inputs.fluid` 和输入坐标是否在有效范围 |
| 首屏明显变慢 | 预热未生效或运行环境跳过 HTTP 路径 | 确认定位器 `ready()` 状态；调试模式下应即时预热 |
| 数值偏离教科书 | 基准不一致或未加警告信息 | 检查 `reference.description` 和 `warnings`，必要时显式传 `"IIR"` |

测试覆盖的典型异常包括 `FLUID_UNKNOWN`、`SUPERHEAT_BELOW_SAT`、`PHASE_MISMATCH`、`T_ABOVE_CRITICAL`，可用于回归验证边界行为是否符合预期。

**节来源**
- [refrigerant.py:34-48](file://backend/app/core/refrigerant.py#L34-L48)
- [refrigerant.py:50-90](file://backend/app/core/refrigerant.py#L50-L90)
- [refrigerant.py:162-240](file://backend/app/core/refrigerant.py#L162-L240)
- [test_refrigerant.py:1-90](file://backend/tests/test_refrigerant.py#L1-L90)

## 结论

制冷剂模块以极薄的 CSV 目录描述工质清单，以常量字典声明可用基准，再以一组稳定 API 暴露饱和、过热、两相及 P-T 表能力。其行为的关键保障有三点：一是基准切换严格等价于 h/s 常数平移且不改变状态方程；二是泡露点和临界距离联合判断，避免把临近临界点或混合物滑移当作普通饱和线；三是通过延迟预热把 CoolProp 导入成本从首屏剥离。

校验证据表明，R134a/R22/R410A/R32/R404A/R717/R290/R744/R1234yf/R407C 的饱和压力在多个锚点上的最大偏差约为 +0.22%，IIR 基准下 R134a 在 0 ℃ 的饱和液焓与熵符合教科书定义。未来若新增基准、替换物性后端或增加新锚点，应优先更新 `REFERENCES`、基准偏移逻辑以及 `refrigerant_anchors.csv`。

[本节为总结性内容，不直接分析具体代码行，故不提供节来源]

## 附录：锚点字段与校验策略

`docs/validation/refrigerant_anchors.csv` 是制冷剂校准的基础数据。

| 字段 | 含义 | 校验用途 |
| --- | --- | --- |
| `fluid` | 工质标签，应与 `refrigerants.csv` 的 `fluid` 保持一致 | 关联待测工况 |
| `t_c` | 摄氏度温度锚点 | 驱动 `saturation_at_temperature` |
| `p_calc_kpa` | 程序计算出的饱和压力（kPa） | 对比基准 |
| `p_ref_kpa` | 手工录入的 ASHRAE / NIST 参考压力（kPa） | 判定偏差 |
| `dev_pct` | 百分比偏差 | 阈值判断与趋势监控 |
| `source` | 数据来源说明 | 保留人工复核线索 |
| `page` | 页码占位列 | 当前为空，可补充教材页码 |

校验策略可从文件结构和测试结果推断：

1. 每个锚点代表一个“工质 + 温度”下的饱和压力断言。
2. 偏差按公式 `(p_calc - p_ref) / p_ref` 计算；部分条目为负值，表示计算值略低。
3. 测试中对 R22 等工质在 0 ℃ 的要求为相对误差 1%。
4. 混合物例如 R410A 和 R407C 的压力与表中“露点压力”约定一致，因为混合物在该温度下具有非零滑移。
5. 所有锚点的 `source` 都标注为“ASHRAE Fundamentals / NIST 饱和表（人工录入，待复核）”，说明该表目前适合作为回归基准而非权威定稿。

建议在扩充实机前执行以下步骤：先核对 `refrigerants.csv` 的 `fluid`，再用 `saturation_at_temperature` 重新生成 `p_calc_kpa`，重算 `dev_pct`，最后在报告中标注哪些锚点是实测、哪些是估算。

**节来源**
- [refrigerant_anchors.csv:1-34](file://docs/validation/refrigerant_anchors.csv#L1-L34)
- [test_refrigerant.py:9-26](file://backend/tests/test_refrigerant.py#L9-L26)
- [校验报告.md:9-96](file://docs/校验报告.md#L9-L96)