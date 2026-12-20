# 水系统模块（water_pipe.py）

<cite>
**本文档引用的文件 **
- [water_pipe.py](file://backend/app/core/water_pipe.py)
- [pipe_specs.csv](file://backend/app/core/data/pipe_specs.csv)
- [recommended_velocity.csv](file://backend/app/core/data/recommended_velocity.csv)
- [dataset.py](file://backend/app/core/dataset.py)
- [fluid.py](file://backend/app/core/fluid.py)
- [routes.py](file://backend/app/api/v1/routes.py)
- [schemas.py](file://backend/app/api/v1/schemas.py)
- [test_water_pipe.py](file://backend/tests/test_water_pipe.py)
- [water.csv](file://docs/validation/water.csv)
</cite>

## 目录

1. [引言](#引言)
2. [模块定位与文件结构](#模块定位与文件结构)
3. [核心 API 概览](#核心-api-概览)
4. [冷热量、流量与温差换算](#冷热量流量与温差换算)
5. [管径选型流程](#管径选型流程)
6. [公开接口：请求体与返回结构](#公开接口请求体与返回结构)
7. [管道规格数据 pipe_specs.csv](#管道规格数据-pipe_specscsv)
8. [流体阻力底层协作关系](#流体阻力底层协作关系)
9. [物性锚点与验证文件 water.csv](#物性锚点与验证文件-watercsv)
10. [常见问题与单位陷阱](#常见问题与单位陷阱)
11. [测试与回归策略](#测试与回归策略)
12. [性能与可维护性建议](#性能与可维护性建议)

## 引言

水系统模块负责暖通中与水直接相关的基础水力计算，包括：

- 以 IAPWS-IF97 为基础的冷水、热水密度、比热、粘度、导热系数和普朗特数查询；
- 冷热量 `Q`、体积流量 `G`、温差 `ΔT` 的三者互算；
- 按推荐流速或目标比摩阻选择标准管径，并给出实际流速、雷诺数、沿程阻力系数与比摩阻；
- 将工程常用单位（kW、m³/h、℃）与 SI 内核（W、m³/s、K）隔离。

对外暴露三个主要能力：水物性查询、冷热量‑流量‑温差换算、水管选型。其中换算公式来源于能量守恒的宏观形式，而阻力与雷诺数交给流体力学层 `fluid.py` 处理。

该模块同时标注了数据来源：**IAPWS-IF97 水物性**与 **Darcy‑Weisbach + Colebrook‑White** 阻力模型，使输出结果具备可追溯性。

## 模块定位与文件结构

从调用方向看，HTTP 路由只承担参数校验与序列化职责；真正的物理计算集中在 `water_pipe.py`，而管道规格数据位于 `data/pipe_specs.csv`。

```mermaid
graph TB
    HTTP["API 路由<br/>POST /water/flow<br/>POST /water/pipe<br/>GET /water/properties"] --> Router["路由与模式定义<br/>routes.py / schemas.py"]
    Router --> Core["水系统内核<br/>water_pipe.py"]
    Core --> IF97["CoolProp / IF97<br/>coolprop_rt.py"]
    Core --> Fluid["流体阻力公共计算<br/>fluid.py"]
    Core --> Dataset["工程数据加载器<br/>dataset.py"]
    Dataset --> PipeSpecs["管道规格表<br/>pipe_specs.csv"]
    Dataset --> RecVel["推荐流速表<br/>recommended_velocity.csv"]
```

**图示来源**
- [routes.py:118-168](file://backend/app/api/v1/routes.py#L118-L168)
- [water_pipe.py:1-179](file://backend/app/core/water_pipe.py#L1-L179)
- [dataset.py:1-200](file://backend/app/core/dataset.py#L1-L200)
- [pipe_specs.csv:1-56](file://backend/app/core/data/pipe_specs.csv#L1-L56)

**本节来源**
- [water_pipe.py:1-20](file://backend/app/core/water_pipe.py#L1-L20)
- [routes.py:118-168](file://backend/app/api/v1/routes.py#L118-L168)
- [dataset.py:1-200](file://backend/app/core/dataset.py#L1-L200)

## 核心 API 概览

水系统模块对外提供的主要函数是 `water_properties`、`heat_flow_conversion` 和 `size_pipe`。

| 公开函数 | 所属角色 | 典型输入 | 主要输出 |
|---|---|---|---|
| `water_properties(t_c, p_pa)` | 水物性查询 | 温度、压力 | 密度、比热、动力粘度和运动粘度等字典 |
| `heat_flow_conversion(q_kw, g_m3h, dt_k, t_mean_c, usage)` | 冷热量‑流量‑温差换算 | 两个已知量 | 第三个未知量及近似误差 |
| `size_pipe(q_m3s, material, v_mps, rm_pam, usage, snap, t_c)` | 管径选型 | 流量加流速或比摩阻 | 选定管径与相邻候选管的水力结果 |

此外，模块还包含 `_pipe_material` 内部校验辅助函数，以及若干常量：用途中文标签 `USAGE_CATEGORY`、默认平均水温 `DEFAULT_T_MEAN`、数据来源说明 `SOURCE_WATER`。

```mermaid
flowchart LR
    Input["用户输入：<br/>Q、G、Δt、T、V、Rm、材料、吸附方式"] --> WaterPipe["water_pipe.py"]
    WaterPipe --> Check["取值范围与配对校验"]
    Check --> Props["water_properties<br/>IAPWS-IF97"]
    Check --> Specs["pipe_specs.csv<br/>吸附到标准规格"]
    Check --> Fluid["darcy_weisbach / solve_diameter_for_rm"]
    Props --> Result["SI 与工程双单位结果"]
    Specs --> Result
    Fluid --> Result
```

**图示来源**
- [water_pipe.py:22-179](file://backend/app/core/water_pipe.py#L22-L179)
- [fl uid.py:67-119](file://backend/app/core/fluid.py#L67-L119)
- [dataset.py:138-160](file://backend/app/core/dataset.py#L138-L160)

**本节来源**
- [water_pipe.py:1-45](file://backend/app/core/water_pipe.py#L1-L45)
- [routes.py:118-168](file://backend/app/api/v1/routes.py#L118-L168)

## 冷热量、流量与温差换算

### 公式与温度修正

`heat_flow_conversion` 对应需求 FR-502。其核心是质量流量形式的能量平衡：

```math
Q = \rho \cdot c_p \cdot G_{m^3/s} \cdot \Delta T
```

由于 API 默认接受 m³/h，代码在内部统一除以 3600，因此等效写成：

```math
Q\text{ (W)} = \rho \cdot c_p \cdot G_{m^3/h} \cdot \Delta T / 3600
```

当 `q_kw` 以 kW 参与运算时，乘以 `3.6e6` 完成 kW → W 的统一。

| 行含义 | 实现要点 |
|---|---|
| 取默认温度 | 未显式传入 `t_mean_c` 时，按用途查 `DEFAULT_T_MEAN` |
| 密度与比热来源 | 由 `water_properties` 通过 CoolProp 的 IF97 子程序库读取 |
| 三选二约束 | 必须且只能给定两个非空变量 |
| 正数校验 | `q_kw`、`g_m3h`、`dt_k` 每个非空值都必须大于 0 |
| 工程近似对比 | 使用 `1.163 × G × ΔT` 给出经验估算值，并计算相对误差百分比 |

### 默认平均水温

| 用途键 | 中文标签 | 默认平均温度 ℃ |
|---|---|---|
| `chilled` | 冷冻水 | 9.5 |
| `cooled` | 冷却水 | 34.5 |
| `hot` | 热水 | 55.0 |

这些默认值是“设计工况的典型平均水温”，不是冰点或沸点。若业务明确知道供回水平均值，应显式传入 `t_mean_c`，避免按默认水温算出偏差较大的结果。

### 计算流程图

```mermaid
flowchart TD
    Start(["进入 heat_flow_conversion"]) --> ValidateUsage{"用途是否为 chilled / cooled / hot"}
    ValidateUsage -->|否| RaiseUsage["抛出 USAGE_INVALID"]
    ValidateUsage -->|是| CountGiven["统计给定数量 Q、G、Δt"]
    CountGiven --> PairCheck{"是否恰好为 2"}
    PairCheck -->|否| RaisePair["抛出 INPUT_PAIR_REQUIRED"]
    PairCheck -->|是| PositiveCheck["逐个检查正值"]
    PositiveCheck --> TempChoice{"是否传入 t_mean_c"}
    TempChoice -->|否| DefaultTemp["按用途取 DEFAULT_T_MEAN"]
    TempChoice -->|是| UseInputTemp["使用传入平均温度"]
    DefaultTemp --> Properties["调用 water_properties"]
    UseInputTemp --> Properties
    Properties --> SolveBranch{"哪两个量已给定"}
    SolveBranch -->|"Q 与 G"| CalcDelta["反解 ΔT"]
    SolveBranch -->|"Q 与 ΔT"| CalcFlow["反解 G"]
    SolveBranch -->|"G 与 ΔT"| CalcHeat["正解 Q"]
    CalcDelta --> Approx["计算 1.163×G×ΔT"]
    CalcFlow --> Approx
    CalcHeat --> Approx
    Approx --> Return(["返回完整结果字典"])
```

**图示来源**
- [water_pipe.py:46-94](file://backend/app/core/water_pipe.py#L46-L94)
- [water_pipe.py:14-20](file://backend/app/core/water_pipe.py#L14-L20)

**本节来源**
- [water_pipe.py:46-94](file://backend/app/core/water_pipe.py#L46-L94)
- [test_water_pipe.py:16-31](file://backend/tests/test_water_pipe.py#L16-L31)

## 管径选型流程

`size_pipe` 对应需求 FR-503，解决“给定流量，应该用多大管”的问题。它有两个互相排斥的设计入口：

1. **按推荐流速设计**：给出目标流速 `v_mps`，先求理想直径，再吸附到标准管。
2. **按目标比摩阻设计**：给出目标比摩阻 `rm_pam`，先反向求解理论管径，再吸附到标准管。

### 步骤一：入参校验

| 字段 | 要求 |
|---|---|
| `q_m3s` | 必须为正 |
| `v_mps` 与 `rm_pam` | 必须且只能给定一个 |
| `usage` | 必须属于内置用途集合 |
| `snap` | 必须为 `up`、`down`、`nearest` |
| `material` | 必须在 `pipe_specs.csv` 中存在 |

如果 `v_mps` 为正，则走流速路径；否则要求 `rm_pam > 0` 并调用 `solve_diameter_for_rm`。

### 步骤二：水物性与粗糙度

模块不固定水的物性，而是根据用途或显式传入温度计算：

- 密度用于质量和比摩阻；
- 运动粘度用于雷诺数和摩擦因子；
- 粗糙度取所选材料第一个规格的 `roughness_mm`，并转换为米。

注意：当前实现把整个材料系列视为同一粗糙度。这意味着镀锌钢管（`0.15 mm`）、铜管（`0.0015 mm`）、PPR（`0.007 mm`）会因选择不同材料而整体切换粗糙度，但材料内部所有规格共用该行第一项的粗糙度。

### 步骤三：反解目标直径

- 由流速路径：`d_target = √(4·Q / π·V)`。
- 由比摩阻路径：二分搜索单调下降的比摩阻‑管径曲线，收敛精度到 `1e‑7 m`，最大迭代次数为 120。

### 步骤四：吸附到标准规格

```mermaid
flowchart TD
    Target["理论目标直径"] --> Split["分割为 id_mm ≤ target 与 id_mm ≥ target 的两组索引"]
    Split --> Snap{"吸附方式"}
    Snap -->|"up"| UpPick["从上方取第一个不小于目标的规格"]
    Snap -->|"down"| DownPick["从下方取最后一个不超过目标的规格"]
    Snap -->|"nearest"| NearPick["取绝对差最小的一项"]
    UpPick --> Bounds{"是否存在上限或下限"}
    DownPick --> Bounds
    Bounds -->|超出| RaiseSize["PIPE_SIZE_TOO_LARGE 或 PIPE_SIZE_TOO_SMALL"]
    Bounds -->|可用| Compute["计算实际流速、Re、λ、Rm"]
    Compute --> Warn["比较推荐风速与 100~400 Pa/m 边界"]
    Warn --> Result(["返回 selected 与 candidates"])
```

**图示来源**
- [water_pipe.py:96-179](file://backend/app/core/water_pipe.py#L96-L179)
- [fl uid.py:90-119](file://backend/app/core/fluid.py#L90-L119)

### 步骤五：候选结果与告警

- `selected`：吸附后的最优规格。
- `candidates`：左右各扩展 1~2 个邻近规格，便于人工横向比较。
- 推荐流速告警：与 `recommended_velocity.csv` 中的 `min_mps`、`max_mps` 比较。
- 经济型告警：比摩阻低于 100 Pa/m 表示管径偏大、初投资偏高；高于 400 Pa/m 表示运行能耗与噪声偏大。

**本节来源**
- [water_pipe.py:96-179](file://backend/app/core/water_pipe.py#L96-L179)
- [dataset.py:170-181](file://backend/app/core/dataset.py#L170-L181)
- [recommended_velocity.csv:1-13](file://backend/app/core/data/recommended_velocity.csv#L1-L13)
- [test_water_pipe.py:33-51](file://backend/tests/test_water_pipe.py#L33-L51)

## 公开接口：请求体与返回结构

### POST `/water/flow`

冷热量、流量与温差换算。

#### 请求体：WaterFlowRequest

| 字段 | 类型 | 必填 | 默认值 | 单位与说明 |
|---|---|---|---|---|
| `q_kw` | 浮点 | 可选 | — | kW |
| `g_m3h` | 浮点 | 可选 | — | m³/h |
| `dt_k` | 浮点 | 可选 | — | K |
| `t_mean_k` | 浮点 | 可选 | — | K；路由将其减去 273.15 转为 ℃ |
| `usage` | 枚举 | 否 | `chilled` | `chilled`、`cooled`、`hot` |

#### 响应体关键字段

| 字段 | 含义 |
|---|---|
| `usage` | 用途中文 |
| `q_kw` | kW |
| `g_m3h` | m³/h |
| `g_m3s` | m³/s |
| `mass_flow_kgh` | kg/h |
| `dt_k` | K |
| `t_mean_c` / `t_mean_k` | 参与计算的密度和比热所对应的平均温度 |
| `water` | 完整水物性子字典 |
| `q_approx_kw` | `1.163 × G × ΔT` |
| `approx_error_pct` | 近似估算相对于精确值的百分比偏差 |
| `formula` | 说明使用的能量方程与工程近似形式 |

### POST `/water/pipe`

水管比摩阻与管径选型。

#### 请求体：WaterPipeRequest

| 字段 | 类型 | 必填 | 默认值 | 单位与说明 |
|---|---|---|---|---|
| `q_m3s` | 浮点 | 是 | — | m³/s |
| `material` | 字符串 | 否 | `焊接钢管` | 须存在于 `pipe_specs.csv` |
| `v_mps` | 浮点 | 二选一 | — | m/s |
| `rm_pam` | 浮点 | 二选一 | — | Pa/m |
| `usage` | 枚举 | 否 | `chilled` | 决定默认温度与推荐流速 |
| `snap` | 枚举 | 否 | `up` | `up`、`down`、`nearest` |
| `t_k` | 浮点 | 可选 | — | K；路由将其减 273.15 转为 ℃ |

#### 响应体结构

| 顶层字段 | 说明 |
|---|---|
| `selected` | 吸附后选定规格的完整水力信息 |
| `candidates` | 上下相邻几个规格的对比结果 |
| `usage` | 用途中文 |
| `target` | 传入的 Q、V 或 Rm 目标 |
| `water` | 物性子结果 |
| `recommended_velocity` | 匹配到的推荐风速区间 |
| `warnings` | 速度越限、比摩阻过小或过大等提示 |
| `settings` | 参与计算的材料、粗糙度、温度和吸附方式 |
| `source` | 数据来源说明 |

`selected` 和 `candidates` 均含：

| 字段 | 含义 |
|---|---|
| `material` | 管材 |
| `label` | 规格描述，如 DN65 或 Φxx×x.x |
| `dn` | 公称直径；非公称材质可能为空 |
| `id_m` | 内径，单位 m |
| `od_mm` | 外径，单位 mm |
| `wall_mm` | 壁厚，单位 mm |
| `v_mps` | 实际流速 |
| `rm_pam` | 比摩阻 |
| `re` | 雷诺数 |
| `lambda` | Darcy‑Weisbach 摩擦因子 |

### GET /water/properties 与 POST /water/properties

水物性查询。请求接受摄氏度与帕斯卡，返回 Kelvin、Pa、密度、比热、动力粘度、运动粘度、导热系数、普朗特数、比容和数据源说明。该端点在路由中有 POST 与 GET 两处入口，GET 更适合浏览器直接预览单点结果。

```mermaid
sequenceDiagram
    participant Client as "客户端"
    participant Router as "FastAPI 路由"
    participant Schema as "Pydantic 模式"
    participant Core as "water_pipe"
    participant IF97 as "CoolProp / IF97"
    participant Fluid as "darcy_weisbach"
    participant Data as "pipe_specs.csv"

    Client->>Router: POST /water/pipe
    Router->>Schema: 构造 WaterPipeRequest
    Schema-->>Router: q_m3s / material / v_mps / rm_pam
    Router->>Core: size_pipe(...)
    Core->>Data: 获取材料规格列表
    Core->>IF97: water_properties(t_c, p_pa)
    IF97-->>Core: ρ、c_p、μ
    alt v_mps 给定
        Core->>Core: d = √(4Q/πV)
    else rm_pam 给定
        Core->>Fluid: solve_diameter_for_rm
        Fluid->>Fluid: 二分 Rm(d)
        Fluid-->>Core: d_target
    end
    Core->>Data: 吸附到 nearest / up / down
    Core->>Fluid: darcy_weisbach(q, d, ρ, ν, roughness)
    Fluid-->>Core: v、Re、λ、Rm
    Core-->>Router: selected + candidates + warnings
    Router-->>Client: JSON 结果
```

**图示来源**
- [routes.py:118-168](file://backend/app/api/v1/routes.py#L118-L168)
- [schemas.py:118-148](file://backend/app/api/v1/schemas.py#L118-L148)
- [water_pipe.py:96-179](file://backend/app/core/water_pipe.py#L96-L179)
- [fl uid.py:67-119](file://backend/app/core/fluid.py#L67-L119)

**本节来源**
- [routes.py:118-168](file://backend/app/api/v1/routes.py#L118-L168)
- [schemas.py:102-148](file://backend/app/api/v1/schemas.py#L102-L148)
- [water_pipe.py:46-179](file://backend/app/core/water_pipe.py#L46-L179)

## 管道规格数据 pipe_specs.csv

### 字段说明

CSV 头部为 `material,label,dn,id_mm,od_mm,wall_mm,roughness_mm`。数据加载器会把它转换为内部元组，并将数值列转成 `float`。

| CSV 列 | 内部名 | 含义 |
|---|---|---|
| `material` | `material` | 管材名称 |
| `label` | `label` | 人类可读规格串 |
| `dn` | `dn` | 公称直径；非公称系统可能为空 |
| `id_mm` | `id_mm` | 内径，毫米 |
| `od_mm` | `od_mm` | 外径，毫米 |
| `wall_mm` | `wall_mm` | 壁厚，毫米 |
| `roughness_mm` | `roughness_mm` | 内壁绝对粗糙度，毫米 |

加载器会对 `material` 和 `label` 做 `.strip()`，对数值做安全转换；若某列缺失或无法转成数字，会通过 `DATA_FILE_INVALID` 报错。`dn` 列被允许为空，因为铜管和 PPR 通常按外径‑壁厚命名。

### 多材料分组

`pipe_specs.csv` 目前包含四类材料：

| 材料 | 典型 label 前缀 | 粗糙度 mm | 备注 |
|---|---|---|---|
| 焊接钢管 | DN15 … DN600 | 0.2 | 常用室内消防与空调供水管 |
| 镀锌钢管 | DN15 … DN300 | 0.15 | 一般给水或风管类机械连接场景 |
| 铜管 | Φ15×1.0 … Φ108×2.5 | 0.0015 | 光滑管内壁，比摩阻显著更低 |
| PPR | De20×2.0 … De315×28.6 | 0.007 | 常见建筑给水管，名义口径以 De 表示 |

材料分组由 `_pipe_material` 动态扫描数据集构建，因此新增管材无需修改硬编码列表。

```mermaid
classDiagram
    class 管道规格 {
        +string material
        +string label
        +string dn
        +float id_mm
        +float od_mm
        +float wall_mm
        +float roughness_mm
    }

    class 水系统选型 {
        +选择理论直径()
        +吸附到标准规格()
        +计算候选规格()
        +检查推荐流速()
    }

    class 数据加载器 {
        +pipe_specs()
        +recommended_velocity()
    }

    管道规格 --> 数据加载器 : "CSV 解析"
    水系统选型 --> 管道规格 : "筛选 material 并排序"
    水系统选型 --> 数据加载器 : "读取推荐流速"
```

**图示来源**
- [pipe_specs.csv:1-56](file://backend/app/core/data/pipe_specs.csv#L1-L56)
- [dataset.py:138-160](file://backend/app/core/dataset.py#L138-L160)
- [water_pipe.py:96-140](file://backend/app/core/water_pipe.py#L96-L140)

**本节来源**
- [pipe_specs.csv:1-56](file://backend/app/core/data/pipe_specs.csv#L1-L56)
- [dataset.py:1-160](file://backend/app/core/dataset.py#L1-L160)
- [water_pipe.py:96-110](file://backend/app/core/water_pipe.py#L96-L110)

## 流体阻力底层协作关系

水系统模块本身不包含 Colebrook‑White 迭代与 Darcy‑Weisbach 公式实现，而是委托 `fluid.py`。这种分层带来两点好处：

- 水与空气可以共享相同的阻力基础逻辑；
- 水系统模块只关心 SI 单位、密度、运动粘度、粗糙度与管径。

### 依赖链

```mermaid
flowchart LR
    Subsys["water_pipe.size_pipe"] --> Darcy["fluid.darcy_weisbach"]
    Subsys --> SolveD["fluid.solve_diameter_for_rm"]
    SolveD --> Friction["fluid.friction_factor"]
    Friction --> Lambda["Colebrook‑White 迭代"]
```

**图示来源**
- [water_pipe.py:109-165](file://backend/app/core/water_pipe.py#L109-L165)
- [fl uid.py:38-119](file://backend/app/core/fluid.py#L38-L119)

### darcy_weisbach

输入 SI：`q_m3s`、`d_m`、`rho`、`nu`、`roughness_m`。输出流速、雷诺数、沿程阻力系数和比摩阻。当雷诺数小于 2300 时使用层流公式，否则用 Blasius 初值启动 Colebrook‑White 迭代，最多循环 80 次或直到新旧结果相差小于 `1e‑12`。

### solve_diameter_for_rm

该函数假设 `Rm` 随管径单调下降，因此在 `0.02 m` 到 `5.0 m` 之间进行二分搜索。它在开始前检测目标比摩阻是否落在可解范围内：

- 若最小管径处的比摩阻仍小于目标值，抛出 `RM_TOO_LARGE`；
- 若最大管径处的比摩阻仍大于目标值，抛出 `RM_TOO_SMALL`；
- 成功时在 120 次迭代内收敛至 `hi − lo < 1e‑7`。

因此，当业务传入的目标 `rm_pam` 极大而流量很小时，不应静默返回不合理管径，而应查看错误码与异常上下文中的 `rm_pam`、`d_min_m` 与 `d_max_m`。

**本节来源**
- [fl uid.py:38-119](file://backend/app/core/fluid.py#L38-L119)
- [water_pipe.py:128-165](file://backend/app/core/water_pipe.py#L128-L165)

## 物性锚点与验证文件 water.csv

`docs/validation/water.csv` 是一个数值锚点文件，用于保证 `water_pipe.water_properties` 的结果长期稳定。每一行代表一个温度点，记录：

| 列 | 含义 |
|---|---|
| `t_c` | 水温，单位 ℃ |
| `rho_calc_kgm3` | 当前实现的密度结果 |
| `rho_ref_kgm3` | 交叉实现的参考密度 |
| `rho_dev_pct` | 密度相对偏差百分比 |
| `cp_calc_kjkgk` | 当前实现的比热结果，单位 kJ/(kg·K) |
| `cp_ref_kjkgk` | 参考比热 |
| `cp_dev_pct` | 比热相对偏差百分比 |
| `nu_1e6_m2s` | 运动粘度，乘以 1e6 后以 m²/s 量级存储 |
| `source` | 数据来源与版本 |

覆盖温度范围从 5 ℃ 到 100 ℃。其中 5 ℃ 至 95 ℃ 是液态水区域；100 ℃ 行为明显变化，因为 IF97 在饱和线附近会出现密度大幅下降，此时不能再把它当作普通液态冷水使用。

`test_water_pipe.py` 中对 20 ℃ 做了更贴近工程师直觉的断言，即密度约 998.2 kg/m³、比热约 4184.8 J/(kg·K)，并且 100 kW、5 K 温差下回流量约为 17.16 m³/h。这说明 `water.csv` 侧重严格数值一致性，而单元测试侧重工程可读性。

| 温度 | 密度锚点 kg/m³ | 比热锚点 kJ/(kg·K) | 运动粘度量级 10⁻⁶ m²/s |
|---|---|---|---|
| 5 | 约 999.97 | 约 4.205 | 约 1.518 |
| 10 | 约 999.70 | 约 4.195 | 约 1.306 |
| 15 | 约 999.10 | 约 4.189 | 约 1.139 |
| 20 | 约 998.21 | 约 4.185 | 约 1.003 |
| 25 | 约 997.05 | 约 4.182 | 约 0.893 |
| 30 | 约 995.65 | 约 4.180 | 约 0.801 |
| 35 | 约 994.04 | 约 4.179 | 约 0.723 |
| 40 | 约 992.22 | 约 4.179 | 约 0.658 |
| 45 | 约 990.22 | 约 4.179 | 约 0.602 |
| 50 | 约 988.05 | 约 4.180 | 约 0.553 |
| 55 | 约 985.71 | 约 4.181 | 约 0.511 |
| 60 | 约 983.21 | 约 4.183 | 约 0.474 |
| 65 | 约 980.57 | 约 4.185 | 约 0.441 |
| 70 | 约 977.78 | 约 4.188 | 约 0.413 |
| 75 | 约 974.86 | 约 4.192 | 约 0.387 |
| 80 | 约 971.80 | 约 4.196 | 约 0.364 |
| 85 | 约 968.62 | 约 4.200 | 约 0.344 |
| 90 | 约 965.32 | 约 4.205 | 约 0.325 |
| 95 | 约 961.90 | 约 4.211 | 约 0.309 |
| 100 | 约 0.598 | 约 2.077 | 约 20.47 |

**本节来源**
- [water.csv:1-21](file://docs/validation/water.csv#L1-L21)
- [water_pipe.py:22-44](file://backend/app/core/water_pipe.py#L22-L44)
- [test_water_pipe.py:8-31](file://backend/tests/test_water_pipe.py#L8-L31)

## 常见问题与单位陷阱

### ρ、c_p 取用哪个温度

这是最容易产生分歧的地方。当前实现默认取用途对应的平均温度：

- 冷冻水按 9.5 ℃；
- 冷却水按 34.5 ℃；
- 热水按 55 ℃。

若项目设计供温为 7 ℃/12 ℃，平均温度为 9.5 ℃，默认值正好接近；但如果是高温供热或变工况较大，默认温度会产生可观测误差。建议在明确知道供回水平均值时，始终传入 `t_mean_k`，并在返回结构中核对 `t_mean_c` 与 `water` 中的密度、比热。

### m³/h 与 m³/s 陷阱

`heat_flow_conversion` 接受的流量单位是 m³/h，返回的 `g_m3s` 是通过除以 3600 得到的。若前端自行再乘或再除一次，容易出现三倍于常量的误差。反之，`size_pipe` 要求 SI 体积流量 m³/s，不能直接传 m³/h。

推荐的传递约定是：

- 面向业务人员的查询接口保留 kW、m³/h、℃；
- 面向后端内核和阻力函数的接口一律使用 m³/s、m、Pa、kg/m³、m²/s。

### kW 与 W 陷阱

`heat_flow_conversion` 内部统一采用瓦特，因此 `q_kw * 3.6e6 / (ρ·c_p·G)` 成立。如果把 `q_kw` 理解为瓦特，会把结果放大 1000 倍。`q_approx_kw` 使用 `1.163 × G × ΔT` 作为快速估算，但该常数仅来自 1000 kg/m³ 与约 4180 J/(kg·K) 的组合，不是真实温度修正结果。

### 管径吸附方向不同带来的差异

`up` 会选择内径不小于目标的最小规格，流速会比目标低、比摩阻也偏低；`down` 则相反，流速更高、比摩阻更高；`nearest` 只看几何距离，可能在 `up` 和 `down` 之间产生意外选择。对于泵扬程受限的系统，通常应优先检查 `up` 下的实际流速和比摩阻。

### 比摩阻合理区间

代码内给出了 100 Pa/m 和 400 Pa/m 两条启发式边界。这两条不是物理上限，而是经济和噪声方面的经验判断：

- 低于 100 Pa/m：容易选到过大管径，初投资上升。
- 高于 400 Pa/m：压降与噪音上升，水泵能耗增加。

### 物性范围限制

`water_properties` 的温度有效范围是 0 ℃ 到 150 ℃。超过范围会抛出 `WATER_T_OUT_OF_RANGE`。若需要蒸汽区或高压蒸汽特性，应使用 Steam 模块而非该函数。另外，`water.csv` 中 100 ℃ 的行为已经偏离常规液体密度，使用时需注意两相区边界条件。

**本节来源**
- [water_pipe.py:22-94](file://backend/app/core/water_pipe.py#L22-L94)
- [water_pipe.py:135-179](file://backend/app/core/water_pipe.py#L135-L179)
- [test_water_pipe.py:16-31](file://backend/tests/test_water_pipe.py#L16-L31)

## 测试与回归策略

现有测试覆盖了以下关键场景：

| 测试场景 | 关注点 |
|---|---|
| 20 ℃ 水物性 | 密度、比热和运动粘度处于预期区间 |
| 100 kW、5 K 温差 | 回流量约 17.16 m³/h，近似误差很小 |
| 换算往返一致性 | 由 Q、ΔT 得到 G 后，再用 G、ΔT 应回到原 Q |
| 缺项输入 | 抛出 `INPUT_PAIR_REQUIRED` |
| 按流速选管径 | 17.16 m³/h、2 m/s 对应 DN65，实际流速约 1.31 m/s |
| 按比摩阻选型 | 目标 200 Pa/m 时结果落在 100~400 Pa/m 区间 |
| 速度告警 | 较高流速时返回 warnings |
| 未知管材 | 抛出 `PIPE_MATERIAL_UNKNOWN` |
| 超范围温度 | 200 ℃ 抛出温度范围错误 |

建议在新增物性或更改常数时，同时更新 `water.csv` 与至少一个回归断言。这样可以防止跨依赖重构造成冷量计算出现隐蔽偏差。

**本节来源**
- [test_water_pipe.py:1-63](file://backend/tests/test_water_pipe.py#L1-L63)
- [water.csv:1-21](file://docs/validation/water.csv#L1-L21)

## 性能与可维护性建议

### 优点

1. **SI 与工程单位分离**：API 使用 kW、m³/h、℃，内核使用瓦、m³/s、K，单位混用的风险被路由层吸收。
2. **外部数据内聚**：管道规格、推荐流速、版本号集中管理，并通过 `dataset.py` 校验列名与数值格式。
3. **失败语义清晰**：缺少必填量、非法材料、超物性范围、超出比摩阻可解范围都有独立错误码。
4. **结果可解释**：返回结果包含公式、温度、物性来源、粗糙度设置和告警，便于审计。

### 可改进点

| 现象 | 影响 | 建议 |
|---|---|---|
| 粗糙度取同材料的第一行 | 不同壁厚管道的粗糙度被视为相同 | 如需更高精度，可将 `roughness_mm` 改为 `(material, dn_or_label)` 联合键 |
| 比摩阻求解固定边界 `0.02–5.0 m` | 极小或极大流量场景可能直接报错 | 根据输入流量自动缩放搜索范围，或在前置阶段输出 `RM_TOO_LARGE` 的替代设计建议 |
| 物性每次按需调用 | CPU 消耗较低，但没有全局缓存 | 若存在批量冷负荷计算，可在外层加入 `(t_c, p_pa)` 的小范围缓存 |
| 近似公式误差未设强制阈值 | 只做提示不做拦截 | 对于强约束项目，可额外配置 `approx_error_max_pct` |
| `water.csv` 中 100 ℃ 密度突变 | 可能被误用于液态水设计 | 在文档和错误提示中强调两相区边界，必要时限定默认用途温度 |

**本节来源**
- [water_pipe.py:1-179](file://backend/app/core/water_pipe.py#L1-L179)
- [dataset.py:1-160](file://backend/app/core/dataset.py#L1-L160)
- [fl uid.py:90-119](file://backend/app/core/fluid.py#L90-L119)