# 局部阻力端点（localresistance/solve）

<cite>
**本文引用的文件**   
- [routes.py](file://backend/app/api/v1/routes.py)
- [schemas.py](file://backend/app/api/v1/schemas.py)
- [local_loss.py](file://backend/app/core/local_loss.py)
- [metadata.py](file://backend/app/core/metadata.py)
- [test_local_loss.py](file://backend/tests/test_local_loss.py)
</cite>

## 目录

1. [接口定位与职责边界](#接口定位与职责边界)
2. [请求模型 LocalResistanceRequest](#请求模型-localresistancerequest)
3. [fitting 七类取值及必填字段总览](#fitting-七类取值及必填字段总览)
4. [通用规则：断面输入、基准动压、介质与密度](#通用规则断面输入基准动压介质与密度)
5. [公式构件：突然扩大、突然缩小、渐扩、渐缩、自定义](#公式构件突然扩大突然缩小渐扩渐缩自定义)
6. [排气罩 fitting=exhaust_hood](#排气罩-fittingexhaust_hood)
7. [附录5 风管管件 fitting=duct_fitting](#附录5-风管管件-fittingduct_fitting)
8. [完整请求体与响应样例](#完整请求体与响应样例)
9. [依赖关系](#依赖关系)
10. [常见问题排查](#常见问题排查)
11. [结论](#结论)

## 接口定位与职责边界

`POST /localresistance/solve` 是「局部阻力」计算的统一 HTTP 入口，路由定义在 `routes.py` 的 `local_resistance_solve`。它只做四件事：接收 JSON 请求、交给 `LocalResistanceRequest` 做字段校验、映射到内核函数 `local_loss.solve`、再用 FastAPI 的 `_with_meta` 挂上版本信息后返回。所有公式、数据查表与误差判断都在核心模块 `backend/app/core/local_loss.py` 中实现，路由层不写物理公式。

返回值统一包含三部分：

| 部分 | 说明 |
| --- | --- |
| 构件元信息 | `fitting`、`fitting_label`、`medium`、`zeta_source` 或数据来源行 |
| 动压与流量 | `q_m3s`、基准风速 `v_ref_mps`、断面积与流速、`dynamic_pressure_pa` |
| 结果 | `zeta`、`loss_pa`、`formula`、`warnings`、`source` 及断面几何 |

所有数值单位遵循 SI 约定：m、m/s、m³/s、Pa、kg/m³。

**本节来源**   
- [routes.py:155-172](file://backend/app/api/v1/routes.py#L155-L172)
- [local_loss.py:1-20](file://backend/app/core/local_loss.py#L1-L20)

```mermaid
flowchart TD
    Client["HTTP 客户端"] --> Router["FastAPI 路由<br/>/localresistance/solve"]
    Router --> Schema["LocalResistanceRequest<br/>Pydantic 字段校验"]
    Schema --> Kernel["core.local_loss.solve"]
    Kernel --> Formula["公式构件：突扩 / 突缩 / 渐扩 / 渐缩 / custom"]
    Kernel --> Hood["排气罩 08K106：hood_id → exhaust_hoods.csv"]
    Kernel --> Table["附录5 风管管件：fitting_id + spec + params"]
    Kernel --> Fluid["介质密度：rho_kgm3 优先，否则 air/water"]
    Formula --> Response["ζ、ΔP、基准动压、源码标注"]
    Hood --> Response
    Table --> Response
    Fluid --> Response
```

**图表来源**   
- [routes.py:155-172](file://backend/app/api/v1/routes.py#L155-L172)
- [local_loss.py:290-375](file://backend/app/core/local_loss.py#L290-L375)

## 请求模型 LocalResistanceRequest

`LocalResistanceRequest` 是当前接口契约中字段最多的请求模型。为避免误填，应按部件类型分组理解。

### 基础选择字段

| 字段 | 类型 | 默认值 | 含义 |
| --- | --- | --- | --- |
| `fitting` | 枚举 | — | 构件类型，决定后续字段分组 |
| `medium` | `air` / `water` | `air` | 非 `custom` 之外的公式构件按此查询物性；`exhaust_hood` 与 `duct_fitting` 强校验为 `air` |
| `q_m3s` | 浮点数或空 | `None` | 体积流量 m³/s |
| `v_mps` | 浮点数或空 | `None` | 动压基准断面风速 m/s |
| `t_k` | 浮点数 | `293.15` | 物性温度 K |
| `p_pa` | 浮点数 | `101325.0` | 绝对压力 Pa |
| `rho_kgm3` | 浮点数或空 | `None` | 直接指定密度时跳过介质物性计算 |

`q_m3s` 与 `v_mps` 必须恰好给出一个；当给定 `q_m3s` 时，基准动压由基准断面积换算基准断面风速，再算动压。

**本节来源**   
- [schemas.py:107-182](file://backend/app/api/v1/schemas.py#L107-L182)
- [local_loss.py:437-460](file://backend/app/core/local_loss.py#L437-L460)

### 形状与尺寸前缀

| 参数组 | 用途 | 圆形必填 | 矩形必填 |
| --- | --- | --- | --- |
| `shape` / `d_m` / `a_m` / `b_m` | 排气罩和风管管件的基准断面 | `d_m > 0` | `a_m, b_m > 0` |
| `shape1` / `d1_m` / `a1_m` / `b1_m` | 公式构件上游断面 | `d1_m` | `a1_m, b1_m` |
| `shape2` / `d2_m` / `a2_m` / `b2_m` | 公式构件下游断面 | `d2_m` | `a2_m, b2_m` |

对于渐扩/渐缩双断面输入，前端应把同一形状的 `d` 或 `a/b` 成对传入；任一形状下缺少对应尺寸会报 `SECTION_DIMENSIONS_REQUIRED`。

**本节来源**   
- [schemas.py:118-178](file://backend/app/api/v1/schemas.py#L118-L178)
- [local_loss.py:44-76](file://backend/app/core/local_loss.py#L44-L76)

### fitting 专属字段

| 部件类型 | 关键参数 | 必填 |
| --- | --- | --- |
| 突然扩大 / 突然缩小 | `shape1`、`shape2` 及其尺寸；突缩可选 `sigma` | 至少一对断面尺寸，突缩还需流量或速度 |
| 渐扩 / 渐缩 | `k` | 是 |
| `custom` | `zeta`、`ref_section`、`source_note` | 三者均必填 |
| `exhaust_hood` | `hood_id`；加一组基准断面 | 是 |
| `duct_fitting` | `fitting_id`；多规格时需要 `fitting_spec`；需要 `fitting_params` | 是 |

**本节来源**   
- [schemas.py:110-182](file://backend/app/api/v1/schemas.py#L110-L182)
- [local_loss.py:376-436](file://backend/app/core/local_loss.py#L376-L436)

## fitting 七类取值及必填字段总览

`FITTINGS` 将英文标识映射为中文构件标签：

| `fitting` | 中文标签 | ζ 来源 | 是否要求双断面 |
| --- | --- | --- | --- |
| `sudden_expansion` | 突然扩大 | `(1 − A₁/A₂)²` | 是 |
| `sudden_contraction` | 突然缩小 | `(1/σ − 1)²` | 是 |
| `gradual_expansion` | 渐扩管 | `K·(1 − A₁/A₂)²` | 是 |
| `gradual_contraction` | 渐缩管 | `K·(1 − A₂/A₁)²` | 是 |
| `custom` | 自定义构件 | 用户填写 | 否 |
| `exhaust_hood` | 排气罩（08K106） | 数据集 | 否 |
| `duct_fitting` | 风道管件（附录5 查表） | 表格 | 否 |

**本节来源**   
- [local_loss.py:21-32](file://backend/app/core/local_loss.py#L21-L32)
- [local_loss.py:376-390](file://backend/app/core/local_loss.py#L376-L390)

## 通用规则：断面输入、基准动压、介质与密度

### 基准断面规则

基准断面不是固定取 section1 或 section2，而是由 `fitting` 决定：

| fitting | ref_section | 基准描述 |
| --- | --- | --- |
| `sudden_expansion` | `section1` | 上游小断面 |
| `sudden_contraction` | `section2` | 下游小断面 |
| `gradual_expansion` | `section1` | 上游小断面 |
| `gradual_contraction` | `section2` | 下游小断面 |
| `custom` | 由 `ref_section` 显式指定 | `section1` 或 `section2` |

`custom` 若不传 `ref_section`，后端不会擅自改用上游或下游；相反，只有形参保留默认值 `section1`，业务上仍须显式传入以表达“用户已选择”。

**本节来源**   
- [local_loss.py:395-407](file://backend/app/core/local_loss.py#L395-L407)
- [local_loss.py:490-500](file://backend/app/core/local_loss.py#L490-L500)

### 动压与局部阻力公式

核心统一使用：

1. 连续性：A₁·v₁ = A₂·v₂ = Q。
2. 基准动压：ΔP = ρ·v²/2，其中 v 为基准断面风速。
3. 局部阻力：Z = ζ·ΔP。

返回字段 `dynamic_pressure_pa`、`loss_pa` 即这两个值的体现。

**本节来源**   
- [local_loss.py:4-8](file://backend/app/core/local_loss.py#L4-L8)
- [local_loss.py:475-488](file://backend/app/core/local_loss.py#L475-L488)

### rho_kgm3 与 medium 的作用

| 情形 | 密度来源 |
| --- | --- |
| 提供 `rho_kgm3` | 直接使用；校验其大于 0，并生成警告提示未使用介质物性模型 |
| `medium` 为 `air` | 调用空气物性模型得到 ρ |
| `medium` 为 `water` | 调用水物性模型得到 ρ |
| `exhaust_hood` / `duct_fitting` | 始终要求 `medium` 为 `air`；也可覆盖 `rho_kgm3` |

因此 `rho_kgm3` 可以绕过整个介质物性查询流程；若只想用空气密度却不关心温度压力，直接传入即可。

**本节来源**   
- [local_loss.py:41-58](file://backend/app/core/local_loss.py#L41-L58)
- [local_loss.py:520-535](file://backend/app/core/local_loss.py#L520-L535)

## 公式构件：突然扩大、突然缩小、渐扩、渐缩、自定义

### 方向约束

| 类别 | 断面积约束 | 违反时错误码 |
| --- | --- | --- |
| 突然扩大 / 渐扩 | A₁ < A₂ | `AREA_ORDER_INVALID` |
| 突然缩小 / 渐缩 | A₂ < A₁ | `AREA_ORDER_INVALID` |
| 自定义 | 无方向限制 | — |

`local_loss.py` 先完成两个断面几何校验，再检查大小关系。

**本节来源**   
- [local_loss.py:408-416](file://backend/app/core/local_loss.py#L408-L416)

### ζ 取值逻辑

| fitting | ζ 计算方式 | 附加参数 |
| --- | --- | --- |
| 突然扩大 | (1 − A₁/A₂)² | 无 |
| 突然缩小 | (1/σ − 1)² | σ 缺省 0.62 |
| 渐扩 | K·(1 − A₁/A₂)² | K 必填且大于 0 |
| 渐缩 | K·(1 − A₂/A₁)² | K 必填且大于 0 |
| 自定义 | 原样使用 | zeta ≥ 0、source_note 必填 |

测试用例覆盖了 K = 1 时渐扩/渐缩等价于突扩/突缩的关系，以及 σ = 0.62 的精确锚点。

**本节来源**   
- [local_loss.py:418-456](file://backend/app/core/local_loss.py#L418-L456)
- [test_local_loss.py:50-115](file://backend/tests/test_local_loss.py#L50-L115)

### 多余参数的警告策略

如果同时给出不属于当前分支的参数，后端不报错，只记录警告：

| 多余参数 | 生效分支外的警告语义 |
| --- | --- |
| `sigma` | 对突然扩大、渐扩、渐缩、自定义无效 |
| `k` | 仅渐扩、渐缩有效 |
| `zeta` | 仅 custom 有效 |

**本节来源**   
- [local_loss.py:400-407](file://backend/app/core/local_loss.py#L400-L407)

## 排气罩 fitting=exhaust_hood

### hood_id 取值来源

`hood_id` 来自 `/api/v1/meta` 响应的 `exhaust_hoods` 目录，不是任意编号。`LocalResistanceRequest.hood_id` 的字段说明明确指出该值应在 GET `/meta` 的 `exhaust_hoods` 目录中选取。

### 基准断面的互斥约定

`exhaust_hood` 通过 `shape` 与 `d_m`、`a_m`、`b_m` 表达一个基准断面：

- 圆形：`shape=round`，必填 `d_m`，`a_m`、`b_m` 不使用。
- 矩形：`shape=rect`，必填 `a_m`、`b_m`，`d_m` 不使用。

后端 `_section` 对圆形只判 `d_m`，对矩形要求 `a_m`、`b_m` 同时存在。文档目标中的“二选一”应理解为：**圆形用 d_m，矩形用 a_m 与 b_m 这一组边长**。二者不能混用。

### q_m3s 与 v_mps 的二选一

排气罩同样要求 `q_m3s` 与 `v_mps` 只能给出一个。给出 `q_m3s` 时由基准断面积反推基准断面风速；给出 `v_mps` 时不计算 Q。

### 推荐风速范围

08K106 中每条排气罩可带 `v_basis_min_mps` 与 `v_basis_max_mps`。超限时不会失败，只会放入 `warnings`。这是设计上的安全降级：手册数据不足时仍返回 ζ，但明确提示设计风速可能不合理。

**本节来源**   
- [schemas.py:113-119](file://backend/app/api/v1/schemas.py#L113-L119)
- [local_loss.py:78-170](file://backend/app/core/local_loss.py#L78-L170)

```mermaid
sequenceDiagram
    participant Client as "调用方"
    participant Route as "/localresistance/solve"
    participant Core as "core.local_loss.solve"
    participant Hood as "_solve_hood"
    participant Data as "dataset.exhaust_hoods"
    participant Air as "air_properties"

    Client->>Route: POST 请求体（fitting=exhaust_hood）
    Route->>Core: 解包 LocalResistanceRequest
    Core->>Hood: 转发 hood_id、基准断面、rho_kgm3、t_c、p_pa
    Hood->>Data: 按 hood_id 检索
    Data-->>Hood: 单条排气罩记录
    Hood->>Hood: 校验流量与风速恰好一个
    Hood->>Air: 未指定 rho 时查空气密度
    Air-->>Hood: rho_kgm3
    Hood->>Hood: 计算基准动压与 ΔP
    Hood-->>Client: ζ、基准动压、ΔP 与推荐风速提示
```

**图表来源**   
- [local_loss.py:78-170](file://backend/app/core/local_loss.py#L78-L170)
- [routes.py:155-172](file://backend/app/api/v1/routes.py#L155-L172)

## 附录5 风管管件 fitting=duct_fitting

### fitting_id 与 fitting_spec

后端首先按 `fitting_id` 找到所有行：

1. 未匹配则报 `DUCT_FITTING_UNKNOWN`。
2. 若该 `fitting_id` 下存在多个不同 `spec`，`fitting_spec` 不能为空，必须从目录所列可选值中选一个。
3. 为空时仅允许 `spec` 列本身为空的那一行。
4. `fitting_spec` 不匹配时报 `DUCT_FITTING_PARAM_UNKNOWN`，并返回可选值。

### fitting_params 不插值语义

`fitting_params` 是一个字符串键到浮点数的映射，例如表示“轴名 h_d0 取值 0.5”。后端执行以下流程：

1. 扫描选定分组的所有行，收集每个参数轴的名称。
2. 对每个轴分别累计有限 float 作为“允许值”，字符串值作为“标签列”。
3. 对每个必需参数轴逐一遍历：缺少时报 `DUCT_FITTING_PARAM_MISSING`。
4. 对每个传入值与允许值逐轴比较，容差为 1e-6。超出容差则报 `DUCT_FITTING_PARAM_UNKNOWN`。
5. 在整个分组内按全部轴精确匹配找到一行；找不到则报“表中无该参数组合”，即使各参数单独合法也不插值。

这意味着 **params 是“查表定位器”**，不是插值输入表。用户只能选表格里已有的数值。

### params 标签列的用途

当某个轴的表列值是字符串而非浮点数时，它不会进入允许值匹配列表，只能通过目录文案说明该轴只能人工查表。`_duct_axis_text` 会把数值允许值与标签串合并输出，帮助前端区分哪些参数可以在表单下拉中选择，哪些必须手动对照图纸。

**本节来源**   
- [local_loss.py:190-242](file://backend/app/core/local_loss.py#L190-L242)
- [local_loss.py:244-330](file://backend/app/core/local_loss.py#L244-L330)
- [metadata.py:114-162](file://backend/app/core/metadata.py#L114-L162)

### duct_fitting 返回字段的独特之处

除了通用的 ζ 与 ΔP，`duct_fitting` 还会返回：

| 返回字段 | 意义 |
| --- | --- |
| `fitting_id` | 原始构件编号 |
| `category`、`name`、`spec`、`basis`、`page` | 数据来源行维度 |
| `params` | user 输入值与表格实际命中值的配对 |
| `zeta_source` | 标注为“《通风工程》附录5 表列值” |
| `source` | 含书名、附录和页码 |

**本节来源**   
- [local_loss.py:330-390](file://backend/app/core/local_loss.py#L330-L390)

```mermaid
flowchart TD
    Start["收到 duct_fitting 请求"] --> FitId["按 fitting_id 筛选行"]
    FitId --> Found{"找到该行？"}
    Found -- "否" --> Unknown["DUCT_FITTING_UNKNOWN"]
    Found -- "是" --> SpecCheck{"有除 null 外的规格？"}
    SpecCheck -- "是" --> SpecMust["fitting_spec 必填"]
    SpecCheck -- "否" --> UseEmpty["允许无规格行"]
    SpecMust --> SpecMatch{"fitting_spec 存在？"}
    SpecMatch -- "否" --> Unknown
    SpecMatch -- "是" --> Axes["收集该分组参数轴"]
    Axes --> Missing{"所有轴都给了吗？"}
    Missing -- "否" --> ParamMissing["DUCT_FITTING_PARAM_MISSING"]
    Missing -- "是" --> Tolerant{"逐个值 1e-6 精确匹配？"}
    Tolerant -- "否" --> ParamUnknown["DUCT_FITTING_PARAM_UNKNOWN"]
    Tolerant -- "是" --> RowMatch{"整行完全命中？"}
    RowMatch -- "否" --> NoHit["无该参数组合，不插值"]
    RowMatch -- "是" --> Zeta["读取表格 zeta"]
    Zeta --> Dynamic["根据基准断面计算动压"]
    Dynamic --> Result["返回 ζ、ΔP 与附件信息"]
```

**图表来源**   
- [local_loss.py:244-390](file://backend/app/core/local_loss.py#L244-L390)

## 完整请求体与响应样例

### 示例一：变径（截面扩大）

本示例演示突然扩大与渐扩两种输入方式，共同点是 `q_m3s` 与 `v_mps` 二选一，并以基准断面速度计算动压。

#### 输入要点

| 项 | 说明 |
| --- | --- |
| `fitting` | `sudden_expansion` 或 `gradual_expansion` |
| `shape1` / `shape2` | 通常同为 `round` |
| `d1_m` / `d2_m` | 圆管直径，扩大时为上游小、下游大 |
| `q_m3s` | 例如 `1.0`，单位为 m³/s |
| `rho_kgm3` | 可直接填 `1.2`，跳过空气物性查询 |
| `gradual_expansion` | 还需 `k`，例如 `1.0` |

#### 预期响应要点

| 返回键 | 期望值 |
| --- | --- |
| `fitting` | `sudden_expansion` 或 `gradual_expansion` |
| `ref_section` | `section1` |
| `zeta` | 突扩约 `0.25`；`gradual_expansion` 在 `k=1.0` 时应与之一致 |
| `dynamic_pressure_pa` | ρ·v₁²/2 |
| `loss_pa` | ζ × dynamic_pressure_pa |
| `section1.v_mps` | Q/A₁ |
| `section2.v_mps` | Q/A₂ |
| `formula` | 含 `(1 − A₁/A₂)²` 或 `K·(1 − A₁/A₂)²` |

#### 等效测试参考

`test_sudden_expansion_anchor` 与 `test_gradual_expansion_k1_equals_sudden_expansion` 给出了相同的直径比例、相同 ζ 和损失值的断言路径。

**本节来源**   
- [local_loss.py:418-434](file://backend/app/core/local_loss.py#L418-L434)
- [test_local_loss.py:36-52](file://backend/tests/test_local_loss.py#L36-L52)

### 示例二：排风罩（08K106）

#### 输入要点

| 项 | 说明 |
| --- | --- |
| `fitting` | `exhaust_hood` |
| `hood_id` | 取自 `GET /api/v1/meta` 的 `exhaust_hoods` |
| `shape` | `round` 或 `rect` |
| 基准尺寸 | 圆形给 `d_m`；矩形给 `a_m` 与 `b_m` |
| `q_m3s` | 或改为 `v_mps` |
| `medium` | 应为 `air`，其他值会拒绝 |

#### 预期响应要点

| 返回键 | 说明 |
| --- | --- |
| `hood_id` | 原始编号 |
| `name`、`category`、`basis`、`page` | 取自 08K106 数据行 |
| `v_mps` | 由 Q 除以基准面积，或直接返回输入的 `v_mps` |
| `dynamic_pressure_pa` | 使用该行 ζ 前的动压 |
| `loss_pa` | ζ × dynamic_pressure_pa |
| `warnings` | 包含推荐风速超限提示时使用 |
| `fluid.rho_source` | `用户指定` 或 `core.fluid.air_properties（理想气体）` |

如果 `hood_id` 不存在，错误消息中包含 `allowed` 列表；如果某号没有录入 ζ，错误消息提示改用 `custom` 手写。

**本节来源**   
- [local_loss.py:78-170](file://backend/app/core/local_loss.py#L78-L170)

### 示例三：附录5 风管管件

#### 输入要点

| 项 | 说明 |
| --- | --- |
| `fitting` | `duct_fitting` |
| `fitting_id` | 取自 `/api/v1/meta` 的 `duct_fittings` |
| `fitting_spec` | 若有多个规格必须写明 |
| `fitting_params` | 键为轴名、值为表格已有浮点数 |
| `shape`、`d_m`、`a_m`、`b_m` | 同排气罩的基准断面 |
| `q_m3s` | 或 `v_mps` |

#### 预期响应要点

| 返回键 | 说明 |
| --- | --- |
| `fitting_id`、`spec`、`basis`、`page` | 数据来源行属性 |
| `params.user` | 用户输入的轴值 |
| `params.table` | 精确命中的表格值 |
| `zeta` | 该行表格 ζ |
| `dynamic_pressure_pa` | 基准断面动压 |
| `loss_pa` | ζ × 基准动压 |
| `warnings` | 额外传入的 `fitting_params` 键会被标记为忽略 |
| `source` | 文件名、附录与页码 |

**本节来源**   
- [local_loss.py:244-390](file://backend/app/core/local_loss.py#L244-L390)

## 依赖关系

局部阻力端点涉及三个层次的依赖：

| 层次 | 文件 | 责任 |
| --- | --- | --- |
| API 契约层 | `schemas.py` | 定义 `LocalResistanceRequest` 与 7 种 `fitting` 枚举 |
| HTTP 路由层 | `routes.py` | 绑定 `/localresistance/solve`，翻译 `t_k - 273.15` |
| 核心计算层 | `local_loss.py` | 断面校验、折返公式、08K106 与附录5 查表 |
| 数据与物性层 | `dataset.py`、`fluid.py`、`water_pipe.py` | 表格、空气密度、水密度 |
| 元数据目录 | `metadata.py` | `duct_fittings` 聚合、`params` 与 `labels` 文案 |
| 行为验证层 | `test_local_loss.py` | 锚点值、K 恒等、错误分支 |

```mermaid
graph LR
    Routes["app.api.v1.routes"] --> Schemas["app.api.v1.schemas"]
    Routes --> Loss["app.core.local_loss"]
    Loss --> Dataset["app.core.dataset"]
    Loss --> Fluid["app.core.fluid"]
    Loss --> Water["app.core.water_pipe"]
    Loss --> Meta["app.core.metadata"]
    Tests["backend.tests.test_local_loss"] --> Loss
    Tests --> Routes
```

**图表来源**   
- [routes.py:1-15](file://backend/app/api/v1/routes.py#L1-L15)
- [local_loss.py:1-22](file://backend/app/core/local_loss.py#L1-L22)

**本节来源**   
- [routes.py:155-172](file://backend/app/api/v1/routes.py#L155-L172)
- [schemas.py:107-182](file://backend/app/api/v1/schemas.py#L107-L182)
- [local_loss.py:21-22](file://backend/app/core/local_loss.py#L21-L22)

## 常见问题排查

### 1. fitting_id 与 fitting_spec 同时缺省或冲突

| 现象 | 原因 | 处理方式 |
| --- | --- | --- |
| `DUCT_FITTING_UNKNOWN` | `fitting_id` 不在附录5 数据中 | 从 `/api/v1/meta` 的 `duct_fittings` 重拷，注意大小写 |
| `DUCT_FITTING_PARAM_MISSING` | 该编号有多行 `spec`，但未传 `fitting_spec` | 查看 `spec_allowed` 并填入具体规格字符串 |
| `DUCT_FITTING_PARAM_UNKNOWN`（规格分支） | `fitting_spec` 不是该编号下的可用规格 | 对比返回的 `spec_allowed` |

特别注意：`fitting_spec=None` 是合法输入，只有在同一 `fitting_id` 下确实存在多个不同规格时才强制必填。

**本节来源**   
- [local_loss.py:201-234](file://backend/app/core/local_loss.py#L201-L234)

### 2. fitting_params 无精确匹配行

这是最常见也最容易误解的一点：后端不会插值，而是逐轴比较后整行查找。

| 错误消息含义 | 解决方法 |
| --- | --- |
| “需给定参数 h_d0…” | 补全参数轴 |
| “参数 h_d0=0.5 不在附录5 表列值中” | 允许值在错误细节里，注意精度不要超过 1e-6 |
| “表中无该参数组合……不插值” | 四个参数各自合法但组合不存在，说明该行在原文对应格为“—”或空白 |

遇到最后一个错误时，正确做法不是改小误差，而是更换已存在的参数组合，或者改用 `custom` 回填经验 ζ。

**本节来源**   
- [local_loss.py:235-290](file://backend/app/core/local_loss.py#L235-L290)

### 3. 形状与尺寸字段不足

| 场景 | 错误码 | 修正 |
| --- | --- | --- |
| 圆形 shape 但没给 `d_m` | `SECTION_DIMENSIONS_REQUIRED` | 填 `d_m` |
| 圆形 `d_m ≤ 0` | `DIMENSION_NONPOSITIVE` | 填正数 |
| 矩形缺 `a_m` 或 `b_m` | `SECTION_DIMENSIONS_REQUIRED` | 成对填边长 |
| 矩形边长不合法 | `DIMENSION_NONPOSITIVE` | 确保都为正 |
| 突扩却 A₁ ≥ A₂ | `AREA_ORDER_INVALID` | 调成上游更小 |
| 突缩却 A₂ ≥ A₁ | `AREA_ORDER_INVALID` | 下游面积必须小于上游 |
| 只给 `q_m3s` 又只给 `v_mps`，或都没给 | `INPUT_PAIR_REQUIRED` | 二选一 |

**本节来源**   
- [local_loss.py:44-76](file://backend/app/core/local_loss.py#L44-L76)
- [local_loss.py:395-416](file://backend/app/core/local_loss.py#L395-L416)
- [local_loss.py:437-450](file://backend/app/core/local_loss.py#L437-L450)

### 4. custom 必填字段缺失

`custom` 必须同时满足三项：

1. `zeta` 不为空。
2. `zeta >= 0`。
3. `source_note` 非空字符串。

其中第 3 项连纯空白都不通过，这会触发 `CUSTOM_SOURCE_REQUIRED`。此外，如果忘了显式传 `ref_section`，代码层面会保留 `section1`，但仍建议前端强制传值以避免歧义。

**本节来源**   
- [local_loss.py:443-456](file://backend/app/core/local_loss.py#L443-L456)
- [test_local_loss.py:175-200](file://backend/tests/test_local_loss.py#L175-L200)

### 5. 排风罩或风管件用了 water

`exhaust_hood` 和 `duct_fitting` 都会直接判断 `medium == "air"`，传 `water` 会立即拒绝。它们的设计前提是“周围空气密度”，如果需要用水做局部阻力介质，应改用 `sudden_expansion`、`sudden_contraction`、`gradual_expansion`、`gradual_contraction` 或 `custom`，并将 `medium` 设为 `water`。

**本节来源**   
- [local_loss.py:85-90](file://backend/app/core/local_loss.py#L85-L90)
- [local_loss.py:265-270](file://backend/app/core/local_loss.py#L265-L270)

## 结论

`POST /localresistance/solve` 把三类差异很大的局部阻力来源收敛到一个统一接口：

- 公式构件给出确定解析表达式，要求正确的断面大小顺序。
- `exhaust_hood` 依赖 `hood_id`，基准断面按形状与尺寸前缀二选一建模，并在推荐风速越界时只告警不阻断。
- `duct_fitting` 依赖 `fitting_id`、`fitting_spec` 和 `fitting_params` 三要素，采用严格精确匹配，绝不插值。

对所有分支而言，接口对外提供的最小确定性输出都是同一个三元组：**局部阻力系数 ζ、基准动压、局部阻力 ΔP**。其余返回字段用于追溯数据来源、展示基准断面以及解释误差处理。

维护与对接时的优先级建议：

1. 优先用 `/api/v1/meta` 的 `exhaust_hoods`、`duct_fittings` 获取真实编号与规格集合，不要硬编码。
2. 给 `duct_fitting` 传参前先确认所有参数轴都已填满，并确认该参数组合存在于表格中。
3. 使用 `rho_kgm3` 能显著降低首屏启动和首次调用时对 CoolProp 的路径依赖；但 `exhaust_hood`、`duct_fitting` 仍以 `air` 作为介质约束。
4. 前端不要把 `warnings` 显示成错误：排风罩风速上下限告警、多余参数忽略和用户数据未核对，都应作为补充信息呈现。
5. 调试失败请求时，优先看错误码：`DUCT_FITTING_PARAM_MISSING` 和 `DUCT_FITTING_PARAM_UNKNOWN` 的区别在于“有没有这个参数轴”与“参数轴不在表里”。

[无需来源；本节总结前述实现结论]