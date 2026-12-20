# 局部阻力模块（local_loss.py）

<cite>
**本文引用的文件**
- [local_loss.py](file://backend/app/core/local_loss.py)
- [duct_fittings.csv](file://backend/app/core/data/duct_fittings.csv)
- [dataset.py](file://backend/app/core/dataset.py)
- [errors.py](file://backend/app/core/errors.py)
- [schemas.py](file://backend/app/api/v1/schemas.py)
- [routes.py](file://backend/app/api/v1/routes.py)
- [test_local_loss.py](file://backend/tests/test_local_loss.py)
- [duct_fittings.csv](file://docs/validation/duct_fittings.csv)
</cite>

## 目录

1. [模块定位与输入输出契约](#模块定位与输入输出契约)
2. [适用流型与假设](#适用流型与假设)
3. [局部阻力系数 ζ 解析式汇总](#局部阻力系数-%CE%B6-解析式汇总)
4. [_solve 入口端点与总阻力 Σζ 计算](#_solve-入口端点与总阻力-%CE%A3%CE%B6-计算)
5. [附录5 风道管件目录聚合结构 _duct_fittings_catalog](#附录5-风道管件目录聚合结构-_duct_fittings_catalog)
6. [自定义构件接入方式与校验规则](#自定义构件接入方式与校验规则)
7. [参数轴精确匹配、不插值与 zeta=null 降级策略](#参数轴精确匹配不插值与-zetanull-降级策略)
8. [性能考量：67 个构件与 1708 行目录的预处理](#性能考量67-个构件与1708-行目录的预处理)
9. [API 序列化边界](#api-序列化边界)
10. [测试覆盖与复算锚点](#测试覆盖与复算锚点)
11. [常见问题排查](#常见问题排查)
12. [结论](#结论)

## 模块定位与输入输出契约

`local_loss.py` 是后端内核中的**局部阻力计算器**，承担“构件类型分派、几何断面无损校验、介质密度获取、ζ 计算、动压与损失输出”四类职责。它本身不暴露 HTTP，而是被 `/localresistance/solve` 路由调用；路由只负责 Pydantic 入参校验与返回值包装。

该模块统一支持三类来源：

| 来源 | `fitting` 取值 | ζ 数据来源 | 基准断面选择 |
|---|---:|---|---|
| 公式推导构件 | `sudden_expansion` / `sudden_contraction` / `gradual_expansion` / `gradual_contraction` | 内置解析式 | 扩类 = 断面1，缩类 = 断面2 |
| 自定义构件 | `custom` | 用户给定 `zeta` + `source_note` | 用户通过 `ref_section` 指定 |
| 图集构件 | `exhaust_hood` / `duct_fitting` | `core/data/exhaust_hoods.csv` / `core/data/duct_fittings.csv` | 由数据表 `basis` 或公式决定 |

所有物理量统一为 SI：长度 m，风速 m/s，体积流量 m³/s，压强 Pa，密度 kg/m³。局部阻力统一按 `Z = ζ·ρ·v²/2` 计算，其中 `v` 始终为**动压基准断面风速**，质量流量守恒形式为 `A₁·v₁ = A₂·v₂ = Q`。

**本节来源**
- [local_loss.py:1-32](file://backend/app/core/local_loss.py#L1-L32)
- [local_loss.py:281-316](file://backend/app/core/local_loss.py#L281-L316)
- [routes.py:139-163](file://backend/app/api/v1/routes.py#L139-L163)
- [schemas.py:135-183](file://backend/app/api/v1/schemas.py#L135-L183)

## 适用流型与假设

模块面向**室内通风空调系统常见的低速管流**，主要假设如下：

1. **不可压缩流体模型**。所有分支使用同一密度 ρ，未做可压缩修正；对空气采用 `core.fluid.air_properties(t_c, p_pa)` 的理想气体物性，对水采用 `core.water_pipe.water_properties(t_c, p_pa)` 的 IAPWS-IF97 模型。
2. **稳态定常流**。连续性方程 `Q = A·v` 在整个计算链中直接应用，不迭代压力。
3. **局部损失分离叠加**。每个构件独立返回 `zeta` 与 `loss_pa`；系统级总阻力按 `Σζ` 与各构件损失求和，本函数不做串联网络求解。
4. **折角较小、无严重流动分离**的经验公式仅对标准手册条件有效：突扩/突缩适用于断面面积突变、渐扩/渐缩需按 `K` 查手册（以扩张角为条件），排气罩需满足 08K106 推荐风速范围，风管管件必须完全匹配表列参数轴。
5. **密度来源可切换**。所有内置公式支路均遵循“用户显式指定 ρ 优先于介质物性”，并在 `fluid.rho_source` 中保留可审计溯源字段。

**本节来源**
- [local_loss.py:1-20](file://backend/app/core/local_loss.py#L1-L20)
- [local_loss.py:452-476](file://backend/app/core/local_loss.py#L452-L476)
- [errors.py:8-27](file://backend/app/core/errors.py#L8-L27)

## 局部阻力系数 ζ 解析式汇总

下表汇总模块内各公式构件的 ζ 解析式、适用范围、基准断面与依赖参数。模块在返回体中使用统一的 `formula` 字符串描述对应关系，便于前端直接展示。

| 构件 | ζ 解析式 | 适用条件与假设 | 动压基准断面 | 关键依赖 |
|---|---|---|---:|---|
| 突然扩大 | `(1 − A₁/A₂)²` | A₁ < A₂；上游小断面 → 下游大断面；忽略高阶项，基于动量守恒与连续方程推导 | 断面1（上游小断面） | 无 |
| 突然缩小 | `(1/σ − 1)²` | A₂ < A₁；σ 为缩脉收缩系数，锐缘经典经验常数默认 0.62 | 断面2（下游小断面） | σ ∈ (0, 1] |
| 渐扩管 | `K·(1 − A₁/A₂)²` | A₁ < A₂；公式形态为突扩式乘以系数 K | 断面1（上游小断面） | K > 0，按手册按扩张角取值 |
| 渐缩管 | `K·(1 − A₂/A₁)²` | A₂ < A₁；公式形态为突扩式乘以系数 K | 断面2（下游小断面） | K > 0，按手册按扩张角取值 |
| 自定义 | 用户给定 `zeta` | 不录表；数值由用户核对并标注出处 | 由 `ref_section` 指定 | `zeta ≥ 0`，`source_note` 非空 |

需要说明的是：**模块没有为弯头、三通、渐扩/渐缩单独建立独立的解析式函数**；这些构件的 ζ 来自附录5 数据表的数值，而不在内置公式路径内实现。只有“变径类”构件——突然扩大、突然缩小、渐扩、渐缩——使用解析式，其余如弯头、三通、矩形风帽、格栅、挡板等均走 `_duct_fitting` 数据路径。这一点在阅读源码时需重点区分，避免把“附录5 数值表”误认为“解析式”。

对于渐扩/渐缩管，代码分别处理两个方向：

- `gradual_expansion` 下：`zeta = k * (1.0 - a1/a2)**2`，文本为 `ζ = K·(1 − A₁/A₂)²`；
- `gradual_contraction` 下：`zeta = k * (1.0 - a2/a1)**2`，文本为 `ζ = K·(1 − A₂/A₁)²`。

当 `k=1` 时，渐扩/渐缩退化到对应突扩/突缩公式骨架，测试已明确断言这一恒等关系。

**本节来源**
- [local_loss.py:354-452](file://backend/app/core/local_loss.py#L354-L452)
- [test_local_loss.py:43-71](file://backend/tests/test_local_loss.py#L43-L71)

## _solve 入口端点与总阻力 Σζ 计算

`solve(fitting, ...)` 是内核唯一对外暴露的计算函数。其控制流可分为六个阶段：

```mermaid
flowchart TD
    Start(["进入 solve"]) --> ValidateFitting["校验 fitting ∈ FITTINGS"]
    ValidateFitting --> ValidateMedium["校验 medium ∈ {air, water}"]
    ValidateMedium --> Dispatch{"构件分派"}
    Dispatch -->|"exhaust_hood"| Hood["_solve_hood<br/>查 exhaust_hoods.csv"]
    Dispatch -->|"duct_fitting"| Fitting["_solve_duct_fitting<br/>查 duct_fittings.csv"]
    Dispatch -->|"公式/自定义"| Section["构造 section1/section2"]
    Section --> Direction{"扩类 or 缩类"}
    Direction -->|"expansion"| RequireA1A2["要求 A₁ < A₂"]
    Direction -->|"contraction"| RequireA2A1["要求 A₂ < A₁"]
    RequireA1A2 --> RefSection["确定 ref_section 与 ref_area"]
    RequireA2A1 --> RefSection
    RefSection --> InputMode{"q_m3s 与 v_mps<br/>恰好一个"}
    InputMode --> Calc["计算 zeta / sigma / k"]
    Calc --> Rho["选择用户 ρ 或介质物性"]
    Rho --> Dynamic["dynamic = ρ·v_ref²/2"]
    Dynamic --> Loss["loss_pa = zeta · dynamic"]
    Loss --> BuildResult["组装返回字典"]
    BuildResult --> End(["返回结果"])
```

### 入参与分流规则

`solve` 的入参分组很清晰：

| 参数组 | 用途 | 必填性 |
|---|---|---|
| `fitting` | 构件类型 | 必填且须 ∈ `FITTINGS` |
| `medium` | `air` 或 `water` | 必填 |
| `q_m3s` / `v_mps` | 体积流量或基准断面风速 | 两者恰好一个 |
| 断面1 参数 | `shape1`, `d1_m`, `a1_m`, `b1_m` | 公式/自定义构件必填 |
| 断面2 参数 | `shape2`, `d2_m`, `a2_m`, `b2_m` | 同上 |
| `sigma` | 突然缩小缩脉收缩系数 | 可选，默认为 0.62 |
| `k` | 渐扩/渐缩系数 | 渐扩/渐缩必填，无默认值 |
| `zeta` / `ref_section` / `source_note` | 自定义构件三件套 | `custom` 必填 |
| `hood_id` / `shape` / `d_m` / `a_m` / `b_m` | 排气罩专属 | `exhaust_hood` 相关 |
| `fitting_id` / `fitting_spec` / `fitting_params` | 附录5 管件专属 | `duct_fitting` 相关 |
| `rho_kgm3` / `t_c` / `p_pa` | 密度与状态点 | 可选 |

### 总阻力 Σζ 的语义

`solve` 单次只计算**一个构件**的损失，因此严格意义上不存在“一次返回 Σζ”；总阻力应理解为**调用方对多次 `solve` 结果的 `loss_pa` 之和**，或先累加 `zeta` 后再乘动压。模块在内部确实按 `loss = zeta * dynamic` 完成单件换算，并将 `zeta`、`dynamic_pressure_pa`、`loss_pa` 一并返回，便于上层做逐项加总与逐项归因分析。

```mermaid
sequenceDiagram
    participant Client as "调用方/前端"
    participant Route as "/localresistance/solve 路由"
    participant Core as "local_loss.solve"
    participant Data as "dataset.duct_fittings / exhaust_hoods"
    participant Fluid as "air_properties / water_properties"

    Client->>Route: POST 请求 LocalResistanceRequest
    Route->>Core: solve(fitting, medium, ...)
    alt exhaust_hood
        Core->>Data: exhaust_hoods()
        Data-->>Core: row 含 zeta/basis/page/note
    else duct_fitting
        Core->>Data: duct_fittings()
        Data-->>Core: rows 按 fitting_id/spec/params 筛选
    else 公式或 custom
        note over Core: 走内置公式或手填分支
    end
    Core->>Fluid: air_properties(t_c, p_pa) 或 user rho
    Fluid-->>Core: rho_kgm3
    Core->>Core: dynamic = ρ·v²/2; loss = ζ·dynamic
    Core-->>Route: {zeta, dynamic_pressure_pa, loss_pa, warnings}
    Route-->>Client: 包装 versions 后返回
```

**图示来源**
- [routes.py:139-163](file://backend/app/api/v1/routes.py#L139-L163)
- [local_loss.py:281-316](file://backend/app/core/local_loss.py#L281-L316)
- [local_loss.py:354-514](file://backend/app/core/local_loss.py#L354-L514)

**本节来源**
- [local_loss.py:281-316](file://backend/app/core/local_loss.py#L281-L316)
- [local_loss.py:318-514](file://backend/app/core/local_loss.py#L318-L514)
- [routes.py:139-163](file://backend/app/api/v1/routes.py#L139-L163)

## 附录5 风道管件目录聚合结构 _duct_fittings_catalog

项目实际使用的聚合对象并非 `_duct_fittings_catalog` 这个名字，而是 `dataset.duct_fittings()` 返回的 `tuple[dict, ...]`；同时存在 `_DUCT_FITTING_IDS`、`_DUCT_FITTING_SPECS`、`_DUCT_FITTING_PAGE_RANGE`、`_DUCT_FITTING_CURVE_IDS` 等静态约束。以下用“目录行结构”说明各字段的含义。

### 每行展开后的字段语义

| 字段 | 类型 | 含义与限制 |
|---|---:|---|
| `fitting_id` | `str` | 67 项附录5 idTable 之一；启动校验不允许增删改拼写 |
| `category` | `str` | 大类，如“风帽”、“弯头”、“三通”、“调节阀”等，用于目录分组 |
| `name` | `str` | 原文名称，如“伞形风帽（管边尖锐）”、“带扩散管的伞形风帽” |
| `spec` | `str` | 规格全串，如“进风”、“排风”、“No2（α=90°）”、“矩形管”；空串表示无规格行 |
| `param1_name` / `param2_name` / `param3_name` | `str` | 参数轴名，为空则该轴被丢弃 |
| `param1_value` / `param2_value` / `param3_value` | `float\|str` | 经 `_duct_fitting_param` 解析：空→`None`，有限小数→`float`，`∞`/范围标签→保留原字符串 |
| `zeta` | `float\|None` | 局部阻力系数；**为 `None` 表示原文未给出 ζ，只能人工按图查曲线** |
| `basis` | `str` | 动压基准断面描述，如“图内所示速度 v₀（图中标注于 D₀ 管内断面）” |
| `page` | `str` | 书页码，必须落在 `[363, 377]` |
| `note` | `str` | 附加说明，如“ζ印刷为一位小数0.7，照录” |

### params 的结构要点

目录不会把 3 个参数展平成并列列名，而是拼接为 `params` 元组：

- `params` 的元素为 `(参数名, 值)` 序列；
- `param1_name` 为空则跳过第1轴，以此类推；
- `param{i}_value` 的解析结果决定匹配模式：`float` 参与精确匹配，字符串只进入 `/meta` 目录展示，不参与查询；
- 组内 `params` 的**轴顺序必须一致**，否则 `validate()` 报“参数轴不一致”。

### zeta=null 的规则

规则非常明确：**只有 `elbow_round_square_curve`（条目11）允许 `zeta` 为空**，这是曲线图条目。其余任何 `zeta` 为空都会触发：

```
DATA_FILE_INVALID : duct_fittings.csv 第 N 行：fitting_id=xxx 的 ζ 为空（附录5 中仅曲线图条目 elbow_round_square_curve 允许）
```

运行期如果仍走到查询阶段遇到 `zeta=None`，会抛：

```
DUCT_FITTING_ZETA_MISSING : 管件 xxx 在《通风工程》附录5 第 N 页未给局部阻力系数 ζ（...）；原文未给 ζ 仅可人工查图，如已知 ζ 可改用 custom 构件手填
```

即：**目录导入期与 API 查询期两层保护**，前者保证数据集合法，后者保证业务层得到中文可操作提示。

### “无参数行给 zeta”的行为

当一行 `params` 为空序列（无 `param*_name`）时：

- 该行的 `allowed_by_axis` 为空，不会要求任何 `fitting_params`；
- 命中判定退化为“在该 `fitting_id/spec` 组内找到 `params` 为空的那一行”；
- 这正好支撑 `duct_fittings.csv` 里许多**零参数行直接给出 ζ** 的情况，例如部分风帽的极限值行。

需要注意的是，这种“无参数行 + zeta”不能表达“曲线图需人工查图”，因为 `zeta=None` 会被上述保护拦截。若某条记录确实是曲线图且无可用 ζ 数字，目前只能通过注释或外部文档提示用户改用 `custom` 手填。

**本节来源**
- [dataset.py:220-302](file://backend/app/core/dataset.py#L220-L302)
- [dataset.py:304-381](file://backend/app/core/dataset.py#L304-L381)
- [local_loss.py:201-316](file://backend/app/core/local_loss.py#L201-L316)
- [duct_fittings.csv:1-50](file://backend/app/core/data/duct_fittings.csv#L1-L50)

## 自定义构件接入方式与校验规则

`custom` 是“公式以外的兜底通道”，用于承载手册表中没有现成公式、但已有 ζ 值的构件。它的接入成本最低，但校验最严：

| 校验项 | 错误码 | 行为 |
|---|---:|---|
| 缺失 `zeta` | `CUSTOM_ZETA_REQUIRED` | 终止，提示必须给定局部阻力系数 |
| `zeta < 0` | `CUSTOM_ZETA_INVALID` | 终止，提示 ζ 不能为负 |
| 缺失 `source_note` 或空白 | `CUSTOM_SOURCE_REQUIRED` | 终止，提示必填出处备注 |
| 未指定 `ref_section` | 回退为 `section1`，无需报错 | 用户可显式传 `section2` |
| `ref_section` 非法 | `REF_SECTION_INVALID` | 终止，只接受 `section1` / `section2` |
| 提供 `sigma` / `k` / 额外 `zeta` | 静默警告 | 对 `custom` 无效，写入 `warnings` 并忽略 |
| 密度指定 | 提示未使用物性模型 | 同其他分支，记录 `rho_source = "用户指定"` |

成功时的行为特点：

- `zeta` 原样透出；
- `zeta_source` 固定为 `NOTE_USER` 即“用户数据，未核对”；
- `source_note` 透传给前端，建议存放“教材表号 / 手册名称 / 作者”；
- `warnings` 追加一条“ζ 与动压基准断面为用户数据，未核对（{source_note}）”；
- `formula` 改为“ζ 为用户直接给定（出处：{source_note}）”；
- `ref_description` 显式写出“断面1（用户指定基准断面）”或“断面2（用户指定基准断面）”。

由于 `ref_section` 影响 `ref_area`，从而反向决定 `q = v_ref * ref_area` 与另一断面的风速，同一个 ζ 配不同的基准断面会得到相同的 `loss_pa`、但不同的 `section1.v_mps` / `section2.v_mps`。这一点在测试 `test_custom_anchor` 中被显式验证。

**本节来源**
- [local_loss.py:434-452](file://backend/app/core/local_loss.py#L434-L452)
- [local_loss.py:318-352](file://backend/app/core/local_loss.py#L318-L352)
- [test_local_loss.py:33-42](file://backend/tests/test_local_loss.py#L33-L42)
- [schemas.py:162-182](file://backend/app/api/v1/schemas.py#L162-L182)

## 参数轴精确匹配、不插值与 zeta=null 降级策略

### 规格轴过滤

对同一 `fitting_id`，若有多个不同 `spec`（例如“进风”“排风”“圆形”“矩形管”“No2（α=90°）”），则：

1. 收集所有去重后的 `spec` 列表；
2. 若调用方未传 `fitting_spec`，且 `spec_options` 非空，则报错 `DUCT_FITTING_PARAM_MISSING` 并列出全部可选值；
3. 若传了 `fitting_spec`，必须在去重集合中精确存在，否则报错 `DUCT_FITTING_PARAM_UNKNOWN` 并列出可选值。

未传 `fitting_spec` 时，`spec` 被设为空串，只匹配“无规格行”。

### 参数轴构建

组内每一行的 `param*_name` 按出现顺序收集为 `axes`；对每个轴，分别建两类桶：

- `allowed_by_axis[name]`：所有为 `float` 的表列值，排序去重；
- `labels_by_axis[name]`：所有为非 `float` 的原字符串，作为“仅可人工查表”的标签。

### 三阶段失败策略

```mermaid
flowchart TD
    Start(["进入 _solve_duct_fitting 参数校验"]) --> Extra["检查 fitting_params 中是否包含不在 axes 中的键"]
    Extra -->|"是"| Warn["加入 warnings 忽略多余参数"]
    Extra -->|"否"| NoWarn["无多余参数"]
    Warn --> CheckAxis["逐轴检查：是否缺轴"]
    NoWarn --> CheckAxis
    CheckAxis --> Missing{"缺少参数轴？"}
    Missing -->|"是"| ErrorParamMissing["抛出 DUCT_FITTING_PARAM_MISSING"]
    Missing -->|"否"| RangeCheck["逐轴检查：是否在允许浮点值内"]
    RangeCheck --> OutOfRange{"超出容差 1e-6？"}
    OutOfRange -->|"是"| ErrorParamUnknown["抛出 DUCT_FITTING_PARAM_UNKNOWN"]
    OutOfRange -->|"否"| HitMatch["遍历 group 精确匹配全部 float 参数"]
    HitMatch --> Found{"命中完整组合？"}
    Found -->|"否"| ErrorCombo["抛出 DUCT_FITTING_PARAM_UNKNOWN<br/>不插值"]
    Found -->|"是"| GetZeta["取 hit.zeta"]
    GetZeta --> NullZeta{"zeta 是否为 None？"}
    NullZeta -->|"是"| ErrorZeta["抛出 DUCT_FITTING_ZETA_MISSING<br/>提示改用 custom"]
    NullZeta -->|"否"| UseFlow["继续风量/风速与密度计算"]
    UseFlow --> Return(["返回 duct_fitting 结果"])
```

### 不插值的设计理由

代码常量 `_PARAM_TOL = 1e-6` 用于浮点比较，而非线性插值。理由有三：

1. 附录5 多数表格源自试验图表读数，相邻格之间不是光滑数学函数；
2. 工程中更强调“保守选择靠近的整格”和“人工查源”，自动插值反而可能掩盖读图误差；
3. API 契约希望“输什么表，就查什么表”，失败信息可直接引用原文页码与图注。

因此，**参数缺失、轴外值、组合在图中为“—”或未印数，统一走报错路径，不降级、不复用邻近格**——这也是本章标题强调的“降级策略：无，只有受控失败并附带 `detail.allowed` 与 `detail.labels`，由调用方转译为“请更换为表列值”或“请手工查图”。

**本节来源**
- [local_loss.py:201-316](file://backend/app/core/local_loss.py#L201-L316)
- [dataset.py:220-302](file://backend/app/core/dataset.py#L220-L302)

## 性能考量：67 个构件与 1708 行目录的预处理

目录规模很小：67 个构件编号、1709 行数据。每次 API 请求都做一次 CSV 扫描并不构成瓶颈，但模块仍然采用了**三层缓存 + 一次性校验**的策略：

| 层次 | 机制 | 效果 |
|---|---|---|
| 加载层 | `load_csv` 用 `threading.Lock` + 返回 `tuple[dict, ...]` | 线程安全、不可变、避免重复 IO |
| 转换层 | `duct_fittings()` / `exhaust_hoods()` / `data_version()` 等统一挂 `@lru_cache(maxsize=1)` | 进程内第一次读取后常驻内存 |
| 校验层 | `validate()` 在一次遍历中做 id 集、spec 枚举、页码范围、组内轴一致性、重复组合、曲线图 ζ 空的六项检查 | 启动时报错，运行时不再重复判重 |

此外：

- `dataset.data_version()` 用 `maxsize=1` 缓存，避免每次读 JSON；
- `duct_materials`、`wall_thickness`、`recommended_velocity`、`pipe_specs`、`unit_conversions`、`refrigerants` 同样 `maxsize=1`；
- `_DUCT_FITTING_IDS` 等约束是模块级元组，`_DUCT_FITTING_CURVE_IDS` 为 set，查找均为 O(1)；
- `dict.fromkeys(...)` 去重保持插入顺序，适合生成错误提示中的可选值列表；
- 查询路径上的 `next((r for r in rows if ...), None)` 是小表线性扫描，1708 行在现代 CPU 上远低于 1 ms；
- 若后续扩大到数万行，可将 `duct_fittings()` 的中间结果转为 `{fitting_id: [...]}` 索引，`_solve_duct_fitting` 的第一次查找变为 O(1)，再对组内做轴匹配即可。当前版本并未实现该优化，属于**可读性与复杂度平衡下的有意选择**。

**本节来源**
- [dataset.py:33-72](file://backend/app/core/dataset.py#L33-L72)
- [dataset.py:74-155](file://backend/app/core/dataset.py#L74-L155)
- [dataset.py:220-302](file://backend/app/core/dataset.py#L220-L302)
- [dataset.py:304-381](file://backend/app/core/dataset.py#L304-L381)

## API 序列化边界

`LocalResistanceRequest` 用 Pydantic 做第一批强制约束，随后路由把所有字段原样转发给 `local_loss.solve`。需要注意几个容易被忽视的细节：

1. **温度单位**。请求里 `t_k` 是开尔文，路由调用前减 273.15 传入 `t_c`；响应里的 `fluid.t_c` 是摄氏度。
2. **`fitting_params` 是原始 dict**。Pydantic 不做 schema 校验，键名合法性交由 `_solve_duct_fitting` 的 axis 白名单检测。
3. **`fitting_spec` 是自由字符串**，不是 Pydantic `Literal`，因此多规格构件的空值处理发生在内核而不是 API 层。
4. **`ref_section` 默认 `section1`**；对于非 `custom` 构件会被内核重写，属于“可忽略参数”的典型情况。
5. **`warnings` 总是数组**。即使没有任何警告也返回空数组，前端不必做空判断。

路由本身不捕获 `DomainError`，错误通常由全局异常处理器转换为 HTTP 4xx，并通过 `code` / `message` / `detail` 返回。`DomainError.to_dict` 是统一的字典化格式。

**本节来源**
- [schemas.py:135-183](file://backend/app/api/v1/schemas.py#L135-L183)
- [routes.py:139-163](file://backend/app/api/v1/routes.py#L139-L163)
- [errors.py:8-27](file://backend/app/core/errors.py#L8-L27)

## 测试覆盖与复算锚点

`test_local_loss.py` 覆盖了公式层的典型场景，可视为模块行为的稳定锚点：

| 测试用例 | 断言要点 |
|---|---|
| `test_sudden_expansion_anchor` | A₁/A₂ = 0.5 → ζ = 0.25；ρ = 1.2、v₁ = 5 → Z = 3.75 Pa |
| `test_custom_anchor` | ζ = 1.5、v = 5 → Z = 22.5 Pa；换基准断面反推另一断面风速 |
| `test_sudden_contraction_sigma_anchor` | σ = 0.62 → ζ = (1/0.62 − 1)²，`sigma_note` 与 `zeta_source` 含“经验常数” |
| `test_sudden_contraction_sigma_one_gives_zero_loss` | σ = 1.0 → ζ = 0、loss = 0 |
| `test_gradual_expansion_k1_equals_sudden_expansion` | k = 1 与突扩结果一致 |
| `test_gradual_contraction_k1_formula_identity` | k = 1 → ζ = (1 − A₂/A₁)² |
| `test_flow_and_velocity_inputs_consistent` | q+断面 与 v 两种方式结果一致 |
| `test_air_medium_rho_from_air_properties` | ρ 来自 `air_properties(30℃)` |
| `test_water_medium_rho_from_water_pipe` | water 介质 ρ 来自 IF97，`rho_source` 含 “IF97” |
| `test_k_required_for_gradual` | 渐扩/渐缩缺 K 报 `K_REQUIRED` |
| `test_k_nonpositive_invalid` | k ≤ 0 报 `K_INVALID` |
| `test_sigma_out_of_range` | σ ∉ (0, 1] 报 `SIGMA_OUT_OF_RANGE` |
| `test_nonpositive_dimensions` | 直径或边长非正报 `DIMENSION_NONPOSITIVE` |
| `test_area_order_invalid` | A₁ ≥ A₂（扩类）或 A₂ ≥ A₁（缩类）报 `AREA_ORDER_INVALID` |
| `test_custom_requires_zeta_and_source` | 缺 zeta/source 报对应错误 |

数据复算方面，`docs/validation/duct_fittings.csv` 提供一组跨路径锚点，格式为：

| 列 | 含义 |
|---|---|
| `fitting_id` | 目标构件编号 |
| `spec` | 规格串，与 `fitting_spec` 对应 |
| `params` | 参数串，形如 `h_d0=0.5`、`f1_f2=0.5`、`alpha_deg=70` |
| `v_mps` | 基准断面风速 |
| `zeta_calc` | `local_loss.solve` 复算的 ζ |
| `zeta_catalog` | `duct_fittings.csv` 表列 ζ |
| `loss_pa_rho1.2` | ζ × 1.2 × v²/2 |
| `source` | 出处说明 |
| `page` | 书页码 |

这些行覆盖：风帽、渐缩、突扩、突缩、矩形弯头、Z 形弯头、合流三通、多孔板、调节阀、板式风口等，是理解“哪些走公式、哪些走附录5 表”的最佳参照。注意 `test_local_loss.py` 明确“只做公式层，不录表”，而 `docs/validation/` 才承担附录5 的全量对齐，二者互补。

**本节来源**
- [test_local_loss.py:1-200](file://backend/tests/test_local_loss.py#L1-L200)
- [duct_fittings.csv:1-15](file://docs/validation/duct_fittings.csv#L1-L15)

## 常见问题排查

### Q1：zeta 为什么是 null？

**原因一（数据集层面）**：该行对应的附录5 条目是曲线图条目，只有 `elbow_round_square_curve` 被允许 `zeta` 为空，否则 `validate()` 会在启动时报错。若你在开发阶段看到这条错误，说明 `duct_fittings.csv` 中有不属于曲线图的空 ζ。

**原因二（查询层面）**：如果启动期通过了，但仍出现 `DUCT_FITTING_ZETA_MISSING`，说明你查到了 `params` 完全匹配、但那一行 `zeta` 为 `None`。处理方式是：

1. 确认原文确实是曲线图；
2. 如需程序计算，补充 ζ 数值到 CSV，或改用 `custom` 手动填入并写明出处；
3. 如只需要人类报告，可在上层捕获 `DUCT_FITTING_ZETA_MISSING` 并输出 `page`、`basis`、`note`。

### Q2：参数不在表里、怎么办？

`fitting_params` 中的轴或取值若无法精确匹配（容差 1e-6），抛出 `DUCT_FITTING_PARAM_UNKNOWN`，且 `detail` 中包含：

- `fitting_id`
- `param` 或 `params`（整组）
- `value`（单轴）
- `allowed`（该轴的表列 float 值）
- 该轴为标签列时还会带 `labels`

正确做法是：**不要自行插值，改用 `allowed` 中最接近的表列值**。若是范围标签或 ∞ 类条目，则只能人工查图，或通过 `custom` 手填。

### Q3：为什么传入 fitting_spec 还是报错“有多个规格需给定”？

因为该 `fitting_id` 的行里出现了多个不同的 `spec`，且你传的 `fitting_spec` 没有在去重后的集合里。错误信息里的 `spec_allowed` 列出全部可选项；若确实想匹配“无规格”的那一行，就**不要传 `fitting_spec`**。

### Q4：传入 sigma 但报“无效”，或传入 k 却静默生效？

- 只有 `sudden_contraction` 接受 `sigma`；对其他构件传入 sigma 会被静默忽略并写入 warnings。
- 只有 `gradual_expansion` / `gradual_contraction` 需要 `k`；对它们不传 `k` 会报 `K_REQUIRED`，传了非正值报 `K_INVALID`。
- `custom` 接收 `sigma`、`k`、`zeta` 时会静默忽略 sigma/k，只真正使用 zeta。

### Q5：如何快速定位问题？

| 现象 | 先看哪个字段 | 下一步 |
|---|---|---|
| `DOMAIN_ERROR` | `error.code` | 对照 `errors.py` 的 `require` 调用位置 |
| `DUCT_FITTING_PARAM_MISSING` | `detail.required` | 补全 `fitting_params` |
| `DUCT_FITTING_PARAM_UNKNOWN` | `detail.allowed` | 换成表列值 |
| `DUCT_FITTING_ZETA_MISSING` | `page`、`basis`、`note` | 改用 `custom` |
| `AREA_ORDER_INVALID` | `area1_m2`、`area2_m2` | 交换断面1/断面2 |
| `INPUT_PAIR_REQUIRED` | 同时传了 `q_m3s` 与 `v_mps` | 只留一个 |
| `FLOW_NONPOSITIVE` / `VELOCITY_NONPOSITIVE` / `RHO_NONPOSITIVE` | 对应负值 | 改为正值 |
| `CUSTOM_SOURCE_REQUIRED` | `source_note` | 填写非空出处 |
| 返回 `warnings` 不为空 | `warnings[i]` | 多数是可忽略的“参数未生效”提示 |

**本节来源**
- [local_loss.py:201-316](file://backend/app/core/local_loss.py#L201-L316)
- [local_loss.py:318-514](file://backend/app/core/local_loss.py#L318-L514)
- [errors.py:1-28](file://backend/app/core/errors.py#L1-L28)

## 结论

`local_loss.py` 的职责边界很清晰：**公式推导构件提供解析式，图集构件提供受保护的表列值，`custom` 提供可审计的手填通道**。三者在 `solve` 中收敛到统一输出模型，所有分支最终都回到 `loss_pa = ζ·ρ·v²/2`。

理解这个模块的三个关键点可以显著降低后续维护成本：

1. **只有“变径类”四构件走解析式**；弯头、三通、风口、阀门等的 ζ 一律来自 `duct_fittings.csv`，不应在 `local_loss.py` 中增加解析式。
2. **附录5 不支持插值**。`_PARAM_TOL = 1e-6` 只用于“相等判断”，匹配失败时优先通过错误信息引导调用方修正为表列值，或在无 ζ 时用 `custom` 手填。
3. **目录质量由启动期校验保证**。`validate()` 一次性完成 67 项 id、规格枚举、页码范围、组内轴一致性、重复组合、曲线图 ζ 空白的全部检查，使运行时查询只关心业务语义。

对扩展而言，最直接的路径是：新增一张附件图集时，仿照 `duct_fittings.csv` 的 14 列格式扩展，更新 `_DUCT_FITTING_IDS` 与校验逻辑，保持 `validate()` 的断言风格不变；若构件有自身解析式，则在 `solve` 中新增 `elif fitting == "xxx":` 分支，并在 `FITTINGS`、路由与 schema 中同步注册，确保 `error_detail.allowed`、`warnings`、`fluid`、`formula`、`source` 等字段与既有结构保持一致。