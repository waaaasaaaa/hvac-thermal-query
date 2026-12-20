# 风管模块（duct.py）

<cite>
**本文引用的文件**
- [backend/app/core/duct.py](file://backend/app/core/duct.py)
- [backend/app/core/fluid.py](file://backend/app/core/fluid.py)
- [backend/app/core/dataset.py](file://backend/app/core/dataset.py)
- [backend/app/core/metadata.py](file://backend/app/core/metadata.py)
- [backend/app/core/data/duct_materials.csv](file://backend/app/core/data/duct_materials.csv)
- [backend/app/core/data/rect_sides_csv_placeholder](file://backend/app/core/data/duct_rect_sides.csv)
- [backend/app/core/data/duct_round_diameters.csv](file://backend/app/core/data/duct_round_diameters.csv)
- [backend/app/core/data/duct_wall_thickness.csv](file://backend/app/core/data/duct_wall_thickness.csv)
- [backend/app/core/data/recommended_velocity.csv](file://backend/app/core/data/recommended_velocity.csv)
- [docs/validation/duct.csv](file://docs/validation/duct.csv)
- [backend/tests/test_duct.py](file://backend/tests/test_duct.py)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考虑](#性能考虑)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录](#附录)

## 引言

风管模块是暖通热力参数查询后端风系统计算内核，主要实现圆形与矩形风管的规格吸附、沿程比摩阻计算、三量反查、壁厚选取以及空气物性修正。它不直接暴露 HTTP 接口，而是通过 `app.core.fluid` 提供流体力学原语，通过 `app.core.dataset` 加载标准规格与材料表，通过 `app.core.metadata.DEFAULTS` 提供默认粗糙度与默认空气温度。

该模块对外主要暴露两个入口：

| 功能 | 入口函数 | 典型输入 | 典型输出 |
|---|---|---|---|
| 风管选型与候选规格 | `size_duct` | 风量、形状、风速或比摩阻、吸附方式、材质、压力等级、空气温度与压力 | 选中管径/截面、前后候选、比摩阻、Re、阻力系数、壁厚、警告信息 |
| 三量互求 | `duct_friction` | 圆形：Q/v/d/Rm 中任意两个；矩形：a/b 加 Q/v/Rm 之一 | Q/v/d/a/b/Rm/λ/Re 等已知量与结果量 |

## 项目结构

风管相关数据按“源码 + CSV 工程数据”组织：

- `backend/app/core/duct.py`：风管算法与入口。
- `backend/app/core/fluid.py`：Darcy–Weisbach、Colebrook–White 迭代、Air 物性、Rm 反解管径二分法。
- `backend/app/core/dataset.py`：所有 CSV 的启动期加载、列校验、数值解析与缓存。
- `backend/app/core/metadata.py`：应用元数据、单位定义、`DEFAULTS`，并在 `metadata.meta()` 中导出风管素材清单、形状、吸附方式、压力等级、公称直径与侧边规格系列、推荐流速范围。
- `backend/app/core/data/duct_*.csv`：圆管直径、矩形管侧边、壁厚、材质粗糙度。
- `backend/app/core/data/recommended_velocity.csv`：各风/水/蒸汽系统的推荐流速建议区间。
- `docs/validation/duct.csv`：Darcy–Weisbach/Colebrook–White 与 Swamee–Jain 显式公式的对比例验表。
- `backend/tests/test_duct.py`：覆盖率覆盖吸附方向、反查自洽、空气条件修正及错误码。

```mermaid
graph TB
    duct["duct.py<br/>风管选型与三量反查"] --> fluid["fluid.py<br/>空气物性、达西魏巴赫、二分法"]
    duct --> dataset["dataset.py<br/>CSV 加载与缓存"]
    duct --> errors["errors.py<br/>DomainError、require"]
    metadata["metadata.py<br/>DEFAULTS 与 duct 元数据"] --> duct
    material_csv["duct_materials.csv<br/>材质与粗糙度"] --> dataset
    round_csv["duct_round_diameters.csv<br/>标准圆管直径"] --> dataset
    rect_csv["duct_rect_sides.csv<br/>标准矩形边长"] --> dataset
    wall_csv["duct_wall_thickness.csv<br/>压力等级壁厚表"] --> dataset
    velocity_csv["recommended_velocity.csv<br/>推荐流速"] --> metadata
    validation["docs/validation/duct.csv<br/>Swamee-Jain 对比例"] --> duct
    test["test_duct.py<br/>吸附方向、反查、错误码"] --> duct
```

**图表来源**
- [backend/app/core/duct.py:1-30](file://backend/app/core/duct.py#L1-L30)
- [backend/app/core/fluid.py:1-20](file://backend/app/core/fluid.py#L1-L20)
- [backend/app/core/dataset.py:20-50](file://backend/app/core/dataset.py#L20-L50)
- [backend/app/core/metadata.py:60-80](file://backend/app/core/metadata.py#L60-L80)

**章节来源**
- [backend/app/core/duct.py:1-30](file://backend/app/core/duct.py#L1-L30)
- [backend/app/core/dataset.py:20-50](file://backend/app/core/dataset.py#L20-L50)
- [backend/app/core/metadata.py:1-100](file://backend/app/core/metadata.py#L1-L100)

## 核心组件

### 规格吸附逻辑

风管规格吸附由 `_snap_index` 完成，其依据标准规格序列和吸附方式返回索引：

- `up`：从大于等于目标值的规格中选择第一个。若目标值超出上限，则抛出 `DUCT_SIZE_TOO_LARGE`。
- `down`：从小于等于目标值的规格中选择最后一个。若目标值低于下限，则抛出 `DUCT_SIZE_TOO_SMALL`。
- `nearest`：选择绝对差最小的规格。

对于圆形风管，目标直径来自风速公式或直接由 `solve_diameter_for_rm` 反解；对于矩形风管，目标面积或当量直径用于给候选组合排序后取最优组合。选中后，`size_duct` 会额外计算“前 1 个 + 选中 + 后 1 个”共三个候选，便于前端展示上下相邻规格。

| 吸附方式 | 适用场景 | 偏差表现 | 可能警告 |
|---|---|---|---|
| `up` | 安全优先、保证最小截面对应最大风速 | 实际风速略小于目标 | 无 |
| `down` | 尺寸或噪声敏感 | 实际风速略大于目标 | 可选 |
| `nearest` | 最接近理论设计值 | 偏差最小 | `v_mps` 偏差超过±50% 时提示 |

**章节来源**
- [backend/app/core/duct.py:52-76](file://backend/app/core/duct.py#L52-L76)
- [backend/app/core/duct.py:122-165](file://backend/app/core/duct.py#L122-L165)
- [backend/tests/test_duct.py:34-49](file://backend/tests/test_duct.py#L34-L49)

### 比摩阻 Rm 与当量直径转换

圆形管使用达西–魏巴赫公式：先算流速和雷诺数，再进入 Colebrook–White 迭代求解 λ，最终得到 `rm_pam = λ/d × ρ×v²/2`。

矩形管用真实截面求实际流速，再用流速当量直径参与阻力与 Re 计算：

- 流速当量直径：`Dv = 2ab / (a + b)`。
- 阻力当量直径经验式：`Dl = 1.3 × (ab)^0.625 / (a + b)^0.25`。
- 矩形路径最终把 `dv_m` 作为等效直径，并以 `dl_m` 保留经验阻力直径。

```mermaid
flowchart TD
    Start(["矩形截面 a、b"]) --> Area["计算面积 a×b"]
    Area --> Velocity["v = Q ÷ 面积"]
    Velocity --> Dv["Dv = 2ab ÷ (a+b)"]
    Dv --> Dl["Dl = 1.3(ab)^0.625 ÷ (a+b)^0.25"]
    Dl --> Re["Re = v Dv ÷ ν"]
    Re --> Lambda["Colebrook 迭代得 λ"]
    Lambda --> Rm["Rm = λ ÷ Dv × ρv² ÷ 2"]
    Rm --> Result(["返回 v、Re、λ、Rm、Dv、Dl"])
```

**图表来源**
- [backend/app/core/duct.py:78-101](file://backend/app/core/duct.py#L78-L101)
- [backend/app/core/fluid.py:60-90](file://backend/app/core/fluid.py#L60-L90)

**章节来源**
- [backend/app/core/duct.py:78-101](file://backend/app/core/duct.py#L78-L101)
- [backend/app/core/fluid.py:60-119](file://backend/app/core/fluid.py#L60-L119)

### 三量反查：已知 Q 与 v、Q 与 Rm 求 D

`duct_friction` 对圆形管道支持以下已知两量组合：

| 已知输入 | 中间求解 | 最终输出 |
|---|---|---|
| Q 与 v | 由 `d = √(4Q/πv)` 求 d | Rm、Re、λ |
| Q 与 d | 直接进入达西–魏巴赫 | v、Rm、Re、λ |
| Q 与 Rm | 用 `solve_diameter_for_rm` 二分法求 d | v、Re、λ |
| v 与 d | 由流量公式求 Q | Rm、Re、λ |
| v 与 Rm | 二分法在 0.02 m ~ 5.0 m 内求 d | Q、Re、λ |
| d 与 Rm | 二分法在速度上求 v | Q、Re、λ |

矩形管道要求先给定 a 与 b；此时可在 Q、v、Rm 中任选一个补足，不足时按各自分支求解。其中 Rm → v 的反查采用二分法在 0.1~100 m/s 间搜索。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant Duct as "duct.friction"
    participant Fluid as "fluid.darcy_weisbach"
    participant Solve as "fluid.solve_diameter_for_rm"

    Caller->>Duct: Q 与 Rm
    Duct->>Fluid: air_properties(t_c, p_pa)
    Duct->>Solve: Q、Rm、ρ、ν、ε
    Solve->>Solve: 二分法估计直径
    Solve-->>Duct: 当量管径
    Duct->>Fluid: darcy_weisbach(Q, d, ρ, ν, ε)
    Fluid-->>Duct: v、Re、λ、Rm
    Duct-->>Caller: 完整三量结果
```

**图表来源**
- [backend/app/core/duct.py:201-298](file://backend/app/core/duct.py#L201-L298)
- [backend/app/core/fluid.py:92-119](file://backend/app/core/fluid.py#L92-L119)

**章节来源**
- [backend/app/core/duct.py:201-298](file://backend/app/core/duct.py#L201-L298)
- [backend/tests/test_duct.py:62-90](file://backend/tests/test_duct.py#L62-L90)

### 壁厚与压力等级确定规则

壁厚由 `_wall_thickness` 查询 `duct_wall_thickness.csv`：

1. 过滤形状与压力等级 `low`/`medium`/`high`。
2. 按 `max_long_side_mm` 升序排序。
3. 找到第一个满足 `long_side ≤ max_long_side` 的行。
4. 如果找不到匹配行，回退到最后一行的厚度。

该规则不是压力等级乘以静压的显式代数公式，而是基于 GB 50243 常用表的经验分段规则；`SOURCE_DUCT` 字符串已明确标注“规格与壁厚待与规范原文核对”。压力等级在 `metadata.meta()["meta"]["duct"]["pressure_classes"]` 中以 Pa 范围解释：≤500 Pa、500~1500 Pa、1500~2500 Pa。

```mermaid
flowchart TD
    Input["形状、长边 mm、压力等级"] --> Filter["按形状与压力等级筛选表"]
    Filter --> Sort["按最大长边升序排序"]
    Sort --> Match{"是否存在<br/>长边 ≤ 表中上限？"}
    Match -->|是| Select["返回对应厚度"]
    Match -->|否| Fallback["返回表格最后一行厚度"]
    Select --> Output["壁厚 mm"]
    Fallback --> Output
```

**图表来源**
- [backend/app/core/duct.py:36-48](file://backend/app/core/duct.py#L36-L48)
- [backend/app/core/data/duct_wall_thickness.csv:1-31](file://backend/app/core/data/duct_wall_thickness.csv#L1-L31)
- [backend/app/core/metadata.py:209-216](file://backend/app/core/metadata.py#L209-L216)

**章节来源**
- [backend/app/core/duct.py:36-48](file://backend/app/core/duct.py#L36-L48)
- [backend/app/core/data/duct_wall_thickness.csv:1-31](file://backend/app/core/data/duct_wall_thickness.csv#L1-L31)
- [backend/app/core/metadata.py:209-216](file://backend/app/core/metadata.py#L209-L216)

### 默认值与空气物性

`metadata.DEFAULTS` 提供两类默认参数：

| 键 | 默认值 | 作用 |
|---|---:|---|
| `duct_roughness_mm` | 0.15 | 未指定 `roughness_mm` 时的表面粗糙度毫米值 |
| `duct_air_t_c` | 20.0 | 默认摄氏度温度 |
| `duct_air_t_k` | 293.15 | 默认开尔文温度 |
| `pipe_roughness_mm` | 0.2 | 水管模块默认粗糙度 |
| `p_atm_pa` | 101325.0 | 默认大气压 |

默认值经 `metadata.meta()["defaults"]` 对外暴露，供前端初始化默认表单字段。`duct_air_t_c` 与 `duct_air_t_k` 共同决定默认状态点，但真正参与流体计算的是摄氏度 `t_c` 与绝对压力 `p_pa`：

- `air_properties` 内部用 `T = t_c + 273.15`。
- 密度按理想气体 `ρ = p / (R_da × T)`。
- 运动粘度按 Sutherland 公式由动力粘度除以密度得到。

因此，相同风量相同风速下，20 ℃ 与 40 ℃ 会得到不同密度与运动粘度，进而改变 Re、λ 与 Rm；气压降低也会降低密度，从而降低 Rm。

**章节来源**
- [backend/app/core/metadata.py:60-80](file://backend/app/core/metadata.py#L60-L80)
- [backend/app/core/metadata.py:110-140](file://backend/app/core/metadata.py#L110-L140)
- [backend/app/core/fluid.py:18-45](file://backend/app/core/fluid.py#L18-L45)
- [backend/tests/test_duct.py:91-100](file://backend/tests/test_duct.py#L91-L100)

## 架构总览

风管模块处于“API 层之下、数据集之上”的计算层，其外部依赖边界清晰：

```mermaid
graph LR
    API["V1 API 路由"] --> Duct["duct.py<br/>size_duct、duct_friction"]
    Duct --> Fluid["fluid.py<br/>air_properties、darcy_weisbach、friction_factor、solve_diameter_for_rm"]
    Duct --> Dataset["dataset.py<br/>round_diameters_m、rect_sides_m、duct_materials、wall_thickness"]
    Duct --> Errors["errors.py<br/>DomainError、require"]
    Metadata["metadata.py<br/>DEFAULTS、duct 元数据"] --> API
    Data["core/data/*.csv"] --> Dataset
    Validation["docs/validation/duct.csv"] --> Test["test_duct.py"]
```

**图表来源**
- [backend/app/core/duct.py:1-10](file://backend/app/core/duct.py#L1-L10)
- [backend/app/core/fluid.py:1-20](file://backend/app/core/fluid.py#L1-L20)
- [backend/app/core/dataset.py:20-50](file://backend/app/core/dataset.py#L20-L50)
- [backend/app/core/metadata.py:100-140](file://backend/app/core/metadata.py#L100-L140)

## 详细组件分析

### `size_duct`：按风速或比摩阻选风管规格并生成候选

#### 输入签名

| 参数 | 类型 | 默认值 | 含义 |
|---|---|---:|---|
| `q_m3s` | `float` | 必填 | 体积流量，SI 单位 m³/s |
| `shape` | `str` | `"round"` | 圆形或矩形 |
| `v_mps` | `float \| None` | `None` | 目标风速 |
| `rm_pam` | `float \| None` | `None` | 目标比摩阻 Pa/m |
| `snap` | `str` | `"up"` | 向上/向下/最接近 |
| `material` | `str` | `"镀锌钢板"` | 材质名称 |
| `pressure_class` | `str` | `"medium"` | `low`/`medium`/`high` |
| `t_c` | `float` | 20.0 | 摄氏温度 |
| `p_pa` | `float` | 101325.0 | 绝对压力 |
| `roughness_mm` | `float \| None` | `None` | 覆盖材质粗糙度 |

#### 关键行为

- 同时要求风量 > 0、形状合法、吸附方式合法。
- 要求 `v_mps` 与 `rm_pam` 恰好给出一个；给出时必须为正。
- 材质未命中时在 `_material_roughness` 内抛错；否则将毫米换算为米。
- 圆形按 `sqrt(4Q/πv)` 或 `solve_diameter_for_rm` 得到理论直径后取标称值。
- 矩形根据 a ≥ b 且 a/b ≤ 4 构建候选组合，并按面积或当量直径排序。
- 最终附加壁厚、长宽比、空气状态点、设置快照及警告信息。

#### 返回值要点

`size_duct` 返回的顶层字段包括：

| 字段 | 含义 |
|---|---|
| `shape` | `"round"` 或 `"rect"` |
| `target` | 输入的 Q、v 或 Rm |
| `selected` | 包含 `label`、几何量、v、Re、λ、Rm、壁厚、长宽比 |
| `candidates` | 上下相邻规格 |
| `air` | 空气物性字典 |
| `settings` | 原始材质、粗糙度、压力等级、吸附方式、K 温、压力 |
| `warnings` | 工程建议，如长宽比过大、Rm 偏高、吸附后速度偏离大 |
| `source` | 计算依据来源说明 |

```mermaid
flowchart TD
    Enter["收到 q_m3s、shape、v 或 Rm"] --> Validate["校验必填、正值、吸附方式"]
    Validate --> Air["读取空气密度与运动粘度"]
    Air --> Shape{"圆形？"}
    Shape -->|是| RoundTarget["求理论直径"]
    Shape -->|否| RectPairs["生成 a≥b 且 a/b≤4 的组合"]
    RoundTarget --> Snap["规格吸附"]
    RectPairs --> RectRank["按面积或当量直径排序"]
    RectRank --> Snap
    Snap --> Geometry["圆形或矩形几何与阻力计算"]
    Geometry --> Wall["查压力等级壁厚表"]
    Wall --> Warn["收集长宽比、Rm、速度偏差警告"]
    Warn --> Return["返回 selected、candidates、air、settings"]
```

**图表来源**
- [backend/app/core/duct.py:78-200](file://backend/app/core/duct.py#L78-L200)

**章节来源**
- [backend/app/core/duct.py:36-200](file://backend/app/core/duct.py#L36-L200)
- [backend/tests/test_duct.py:34-61](file://backend/tests/test_duct.py#L34-L61)

### `duct_friction`：三量反查主入口

该函数分为矩形与圆形两条分支。

#### 矩形分支

- 要求 a_m、b_m 均有效。
- 计算面积、`dv_m`、`dl_m`。
- 在 Q、v、Rm 中至少给出一个；若 Q 与 v 同传，还检查两者是否自洽。
- Rm → v 时使用二分法，搜索范围 0.1~100 m/s，最多 120 次迭代。

#### 圆形分支

- 要求 d_m 单独存在，或 Q 与 v 同时存在。
- 累计非空已知量为 `known`，必须 ≥ 2，否则会报 `INPUT_PAIR_REQUIRED`。
- 每个分支都会做正值校验；`Q+Rm`、`v+Rm`、`d+Rm`、`Q+d`、`Q+v`、`v+d` 共六种已知组合。
- 三种 Rm 反查均采用二分法：`solve_diameter_for_rm` 针对 Q+Rm，`duct_friction` 内联匿名函数针对其余含 Rm 的情况。

```mermaid
classDiagram
    class 风管接口 {
        +size_duct(q_m3s, shape, v_mps, rm_pam, snap, material, pressure_class, t_c, p_pa, roughness_mm) dict
        +duct_friction(q_m3s, v_mps, d_m, rm_pam, shape, a_m, b_m, material, t_c, p_pa, roughness_mm) dict
    }
    class 流体力学原语 {
        +air_properties(t_c, p_pa) dict
        +darcy_weisbach(q_m3s, d_m, rho, nu, roughness_m) dict
        +friction_factor(re, rel_roughness) float
        +solve_diameter_for_rm(q_m3s, rm_target, rho, nu, roughness_m) float
    }
    class 数据集加载器 {
        +duct_materials() tuple
        +round_diameters_m() tuple
        +rect_sides_m() tuple
        +wall_thickness() tuple
        +recommended_velocity() tuple
    }
    class 校验与默认值 {
        +DEFAULTS dict
        +ERROR_CODES list
    }

    风管接口 --> 流体力学原语 : "依赖"
    风管接口 --> 数据集加载器 : "读取 CSV"
    风管接口 --> 校验与默认值 : "DomainError、require"
```

**图表来源**
- [backend/app/core/duct.py:103-200](file://backend/app/core/duct.py#L103-L200)
- [backend/app/core/duct.py:201-324](file://backend/app/core/duct.py#L201-L324)
- [backend/app/core/fluid.py:18-119](file://backend/app/core/fluid.py#L18-L119)
- [backend/app/core/dataset.py:20-50](file://backend/app/core/dataset.py#L20-L50)

**章节来源**
- [backend/app/core/duct.py:103-200](file://backend/app/core/duct.py#L103-L200)
- [backend/app/core/duct.py:201-324](file://backend/app/core/duct.py#L201-L324)
- [backend/tests/test_duct.py:62-104](file://backend/tests/test_duct.py#L62-L104)

### 公开 API 签名、返回值与错误码

| 函数 | 关键输入 | 主要返回值字段 | 业务用途 |
|---|---|---|---|
| `size_duct` | Q、shape、v 或 Rm、snap、material、pressure_class、t_c、p_pa、roughness_mm | `selected`、`candidates`、`settings`、`warnings`、`source` | 设计阶段按风速或比摩阻挑选标准规格 |
| `duct_friction` | Q/v/d/Rm，矩形需 a、b | `q_m3s`、`v_mps`、`d_m`、`a_m`、`b_m`、`rm_pam`、`re`、`lambda` | 校核已知三量的其余量，或反查缺失量 |

`size_duct` 的参数约束通过 `require` 统一校验；材质查找失败则由 `_material_roughness` 抛出带 `allowed` 清单的错误。`duct_friction` 的矩形分支还会检查 Q/v 自洽，并在已知数量不足时报错。

当前与风管直接相关的错误码包括：

| 错误码 | 触发位置 | 语义 |
|---|---|---|
| `FLOW_NONPOSITIVE` | `size_duct`、`darcy_weisbach`、`velocity_from_flow` | 流量必须大于 0 |
| `DUCT_SHAPE_INVALID` | `size_duct`、`duct_friction` | 形状必须是 round 或 rect |
| `SNAP_INVALID` | `size_duct` | 吸附方式必须是 up/down/nearest |
| `INPUT_PAIR_REQUIRED` | `size_duct`、`duct_friction` | 风速与比摩阻恰好选其一；三量需给两个 |
| `VELOCITY_NONPOSITIVE` | `size_duct`、`duct_friction` | 风速必须为正 |
| `RM_NONPOSITIVE` | `size_duct`、`solve_diameter_for_rm` | 比摩阻必须为正 |
| `DUCT_MATERIAL_UNKNOWN` | `_material_roughness` | 材质不在材质表内 |
| `DUCT_SERIES_EMPTY` | `size_duct` 矩形分支 | 无法构造满足纵横比限制的矩形组合 |
| `RE_INVALID` | `friction_factor` | Re 必须为正 |
| `DIAMETER_NONPOSITIVE` | `darcy_weisbach`、`duct_friction` | 管径必须为正 |
| `RECT_DIMENSIONS_REQUIRED` | `duct_friction` | 矩形需给出 a 与 b |
| `INPUT_REQUIRED` | `duct_friction` | 至少传入 Q、v、Rm 中一个 |
| `INPUT_CONFLICT` | `duct_friction` | Q、v 与截面不自洽 |
| `RM_TOO_LARGE`、`RM_TOO_SMALL` | `solve_diameter_for_rm` | 目标 Rm 超出可解范围 |
| `RM_OUT_OF_RANGE` | `duct_friction` | 含 Rm 的二分求解无解 |
| `DATA_FILE_MISSING`、`DATA_FILE_INVALID`、`DATA_FILE_EMPTY` | `dataset.load_csv` | CSV 缺失、列错误或为空 |

测试用例覆盖了 `FLOW_NONPOSITIVE`、`INPUT_PAIR_REQUIRED` 与 `DUCT_MATERIAL_UNKNOWN` 三类典型错误码，进一步说明这些代码并非仅占位。

**章节来源**
- [backend/app/core/duct.py:20-51](file://backend/app/core/duct.py#L20-L51)
- [backend/app/core/duct.py:122-165](file://backend/app/core/duct.py#L122-L165)
- [backend/app/core/duct.py:201-324](file://backend/app/core/duct.py#L201-L324)
- [backend/app/core/fluid.py:18-119](file://backend/app/core/fluid.py#L18-L119)
- [backend/tests/test_duct.py:91-104](file://backend/tests/test_duct.py#L91-L104)

### 数据源与 CSV 契约

#### `duct_materials.csv`

| 列名 | 含义 | 示例值 |
|---|---|---|
| `material` | 中文材质名称 | 镀锌钢板 |
| `roughness_mm` | 表面粗糙度毫米值 | 0.15 |

常见材质默认粗糙度为 0.15 mm；塑料为 0.01 mm；混凝土为 3.0 mm；砖砌为 5.0 mm。未知材质会抛出 `DUCT_MATERIAL_UNKNOWN`。

#### `recommended_velocity.csv`

| 列名 | 含义 |
|---|---|
| `category` | 系统类别，如 `duct`、`water`、`steam` |
| `label` | 设备或系统标签 |
| `min_mps` | 推荐最小流速 |
| `max_mps` | 推荐最大流速 |

该表不直接参与阻力计算，而是通过 `dataset.recommended_velocity()` 与 `metadata.meta()["recommended_velocity"]` 暴露给上层查询界面。风管类项包括主干管、支管、送风口、回风口、排风管、除尘管。

#### `duct_round_diameters.csv`

以 `diameter_mm` 声明标准圆管直径，经 `dataset.round_diameters_m()` 转为米制升序元组。当前系列从 100 mm 起至 4000 mm，共约 32 档。

#### `duct_rect_sides.csv`

以 `side_mm` 声明可用矩形边长，经 `dataset.rect_sides_m()` 转米制。`size_duct` 用笛卡尔积构造 `a ≥ b` 且纵横比不超过 4 的组合，再按目标面积或当量直径排序。

#### `duct_wall_thickness.csv`

| 列名 | 含义 |
|---|---|
| `shape` | `round` 或 `rect` |
| `pressure_class` | `low`、`medium`、`high` |
| `max_long_side_mm` | 该行适用的最大长边 |
| `thickness_mm` | 板材厚度 |

当长边未落入任何上限时，代码回退到表格末行；这相当于“取更严格那一格之后所有档的最小厚度”。

#### 默认粗糙度

`metadata.DEFAULTS["duct_roughness_mm"]` 默认为 0.15 mm；`duct.size_duct` 与 `duct.duct_friction` 均可通过 `roughness_mm` 局部覆盖。若未覆盖，则优先使用材质的 `roughness_mm`。

**章节来源**
- [backend/app/core/data/duct_materials.csv:1-8](file://backend/app/core/data/duct_materials.csv#L1-L8)
- [backend/app/core/data/recommended_velocity.csv:1-13](file://backend/app/core/data/recommended_velocity.csv#L1-L13)
- [backend/app/core/data/duct_round_diameters.csv:1-33](file://backend/app/core/data/duct_round_diameters.csv#L1-L33)
- [backend/app/core/data/duct_rect_sides.csv:1-17](file://backend/app/core/data/duct_rect_sides.csv#L1-L17)
- [backend/app/core/data/duct_wall_thickness.csv:1-31](file://backend/app/core/data/duct_wall_thickness.csv#L1-L31)
- [backend/app/core/dataset.py:20-50](file://backend/app/core/dataset.py#L20-L50)
- [backend/app/core/dataset.py:165-190](file://backend/app/core/dataset.py#L165-L190)
- [backend/app/core/metadata.py:60-80](file://backend/app/core/metadata.py#L60-L80)

### 校验数据 `docs/validation/duct.csv`

该表以横向对比方式验证阻力模型实现。每一行包含：

| 列名 | 含义 |
|---|---|
| `q_m3h` | 标准工况下的体积流量 m³/h |
| `d_mm` | 标准圆管直径 mm |
| `rm_calc_pam` | 本仓库实现中的 Rm |
| `rm_sj_pam` | 对照的 Swamee–Jain 显式式 Rm |
| `dev_pct` | 百分比偏差 |
| `source` | 对比例描述 |
| `page` | 参考页码 |

测试中通过手工案例断言达西–魏巴赫结果近似等于 `λ/d × ρv²/2`，并断言 Φ630、约 2.78 m³/s、1.2 kg/m³、ν≈15.06 µm²/s 条件下的 Rm 接近 1.2278 Pa/m。整体偏差多为负值，幅度在 −0.32%~−0.02% 之间，说明实现略保守且与显式经验公式保持较高一致性。

```mermaid
flowchart TD
    Target["q、d、ρ、ν、ε"] --> Implement["本仓库实现 Rm"]
    Target --> Reference["Swamee-Jain 对照 Rm"]
    Implement --> Dev["计算 dev_pct"]
    Reference --> Dev
    Dev --> Pass{"偏差是否在预期范围？"}
    Pass -->|是| OK["通过校准"]
    Pass -->|否| Investigate["检查 λ 迭代初值、范围或数据版本"]
```

**图表来源**
- [docs/validation/duct.csv:1-21](file://docs/validation/duct.csv#L1-L21)
- [backend/tests/test_duct.py:26-33](file://backend/tests/test_duct.py#L26-L33)

**章节来源**
- [docs/validation/duct.csv:1-21](file://docs/validation/duct.csv#L1-L21)
- [backend/tests/test_duct.py:26-33](file://backend/tests/test_duct.py#L26-L33)

## 依赖关系分析

```mermaid
graph TD
    A["duct.py"] --> B["fluid.py"]
    A --> C["dataset.py"]
    A --> D["errors.py"]
    E["metadata.py"] --> A
    C --> F["data/duct_materials.csv"]
    C --> G["data/duct_round_diameters.csv"]
    C --> H["data/duct_rect_sides.csv"]
    C --> I["data/duct_wall_thickness.csv"]
    E --> J["data/recommended_velocity.csv"]
```

**图表来源**
- [backend/app/core/duct.py:1-10](file://backend/app/core/duct.py#L1-L10)
- [backend/app/core/dataset.py:20-50](file://backend/app/core/dataset.py#L20-L50)
- [backend/app/core/metadata.py:100-140](file://backend/app/core/metadata.py#L100-L140)

依赖关系呈现清晰的单向分层：`duct.py` 消费 `fluid.py` 的物理模型与 `dataset.py` 的数据视图，并通过 `metadata.py` 暴露默认配置。`fluid.py` 不反向依赖 `duct.py`，因此循环导入风险低。

| 组件 | 被依赖次数 | 耦合特点 |
|---|---:|---|
| `fluid.py` | 高 | 纯计算模型，无领域副作用 |
| `dataset.py` | 高 | 只读工程数据缓存，列名校验集中 |
| `duct.py` | 低 | 业务编排，持有较多形参 |
| `metadata.py` | 中 | 配置与文档化输出 |

**章节来源**
- [backend/app/core/duct.py:1-10](file://backend/app/core/duct.py#L1-L10)
- [backend/app/core/dataset.py:20-50](file://backend/app/core/dataset.py#L20-L50)
- [backend/app/core/fluid.py:1-20](file://backend/app/core/fluid.py#L1-L20)

## 性能考虑

1. **规格表与材料表一次性加载**。`dataset.load_csv` 使用 LRU 缓存，`data_version` 也受缓存保护，启动后重复读取不会反复解析磁盘。
2. **空气物性按需调用**。每次 `size_duct` 或 `duct_friction` 都会调用 `air_properties`，未加模块级缓存；但单次 CPU 成本仅为若干算术运算，影响较小。
3. **Colebrook 迭代有上限**。`friction_factor` 最多迭代 80 次，提前收敛则早退出；层流分支直接返回 64/Re，避免无意义迭代。
4. **Rm 反查的二分步数可控**。`solve_diameter_for_rm` 与 `duct_friction` 内联二分均在 120 步以内，且达到 1e-7 m 宽度即提前结束。
5. **候选集固定**。`size_duct` 的矩形候选最多取前 4 个，圆形固定取选中上下相邻 3 个，避免全列表扫描。
6. **CSV 读取不可变元组**。`load_csv` 返回 `tuple`，后续计算不会产生共享可变数据结构带来的意外修改。

建议在极高吞吐批处理场景中考虑缓存近期空气物性 `(t_c, p_pa)`，并对多次调用同一 `(t_c, p_pa)` 的场景减少重复计算。

[本节为通用指导，不直接分析具体代码行]

## 故障排查指南

| 现象 | 可能原因 | 处理建议 |
|---|---|---|
| 抛出 `FLOW_NONPOSIVE` | Q 小于或等于 0 | 确认单位是否为 m³/s |
| 抛出 `INPUT_PAIR_REQUIRED` | `size_duct` 同时未给 v 与 Rm，或给了两者；矩形外圆形分支已知量少于 2 | 明确选择风速或比摩阻方案 |
| 抛出 `DUCT_MATERIAL_UNKNOWN` | 材质名称不在材质表 | 改为镀锌钢板、普通钢板、不锈钢板、铝板、塑料、混凝土或砖砌 |
| 抛出 `DUCT_SERIES_EMPTY` | 矩形边长序列无法构造 a ≥ b 且纵横比 ≤ 4 的组合 | 检查 `duct_rect_sides.csv` |
| 抛出 `RM_TOO_LARGE`、`RM_TOO_SMALL` | 目标 Rm 在 0.02~5.0 m 范围内也无法满足 | 调整 Rm、Q 或放宽求解范围 |
| 抛出 `RM_OUT_OF_RANGE` | 含 Rm 的其他二分组合无解 | 检查 v、d 与 Rm 是否物理共存 |
| 抛出 `INPUT_CONFLICT` | 矩形的 Q 与 v 不一致 | 以面积自洽为准，修正其中一个输入 |
| 吸附后偏差较大 | 目标直径接近两档标准规格边界 | 改用 `nearest`，或调整目标风速/比摩阻 |
| 实际风速偏离目标 | 标准管径为离散档 | 这是吸附的自然结果，查看 `warnings` 中的风速偏差提醒 |

调试时可优先打印以下字段：`target`、`selected.label`、`selected.v_mps`、`selected.rm_pam`、`selected.aspect_ratio`、`settings.t_k`、`warnings`。

**章节来源**
- [backend/app/core/duct.py:20-51](file://backend/app/core/duct.py#L20-L51)
- [backend/app/core/duct.py:122-200](file://backend/app/core/duct.py#L122-L200)
- [backend/app/core/duct.py:201-324](file://backend/app/core/duct.py#L201-L324)
- [backend/tests/test_duct.py:91-104](file://backend/tests/test_duct.py#L91-L104)

## 结论

风管模块在“标准规格 + 物理模型 + 经验壁厚表”三层结构中实现了完整的风管设计闭环：先用 Darcy–Weisbach 与 Colebrook–White 建模，再用标准直径/侧边进行规格吸附，最后以 GB 50243 风格表给出壁厚压力分级。模块的关键价值不在于自行发明新公式，而在于把物理模型、规范系列表和默认值封装成可直接被 API 调用的稳定函数。

在实际工程中，使用者应特别关注三点：一是明确选择 `v_mps` 还是 `rm_pam`；二是理解吸附后实际值与目标值是近似而非精确；三是根据介质温度与气压修正空气物性，因为 Rm 与 Re 都随密度和运动粘度变化。

[本节为总结性内容，不直接分析具体代码行]

## 附录

### 符号说明

| 符号 | 含义 | SI 单位 |
|---|---|---:|
| Q | 体积流量 | m³/s |
| v | 断面平均流速 | m/s |
| d | 圆管当量直径 | m |
| a、b | 矩形长短边 | m |
| Dv | 流速当量直径 | m |
| Dl | 阻力当量直径 | m |
| Rm | 比摩阻 | Pa/m |
| ρ | 空气密度 | kg/m³ |
| ν | 运动粘度 | m²/s |
| ε | 表面粗糙度 | m |
| λ | 沿程阻力系数 | 无量纲 |
| Re | 雷诺数 | 无量纲 |

### 推荐速览

- 快速选型：使用 `size_duct`，优先填 Q 与 v 或 Q 与 Rm。
- 校核计算：使用 `duct_friction`，圆形选两个已知量即可。
- 查看默认：通过 `metadata.meta()["defaults"]` 获取 `duct_roughness_mm`、`duct_air_t_c`、`duct_air_t_k`。
- 查看物料与系列：通过 `metadata.meta()["duct"]` 获取材质、形状、吸附方式、压力等级、标准直径与侧边。
- 比对基准：参考 `docs/validation/duct.csv` 中的 Rm 偏差行，评估模块结果。

[本节为汇总性附录，不再细分章节来源]