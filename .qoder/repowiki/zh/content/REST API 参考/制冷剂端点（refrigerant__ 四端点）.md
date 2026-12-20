# 制冷剂端点（refrigerant/* 四端点）

<cite>
**本文档引用的文件**
- [backend/app/api/v1/schemas.py](file://backend/app/api/v1/schemas.py)
- [backend/app/api/v1/routes.py](file://backend/app/api/v1/routes.py)
- [backend/app/core/refrigerant.py](file://backend/app/core/refrigerant.py)
- [backend/app/core/errors.py](file://backend/app/core/errors.py)
- [backend/tests/test_refrigerant.py](file://backend/tests/test_refrigerant.py)
- [docs/contracts/openapi-v1.json](file://docs/contracts/openapi-v1.json)
</cite>

## 目录

1. [接口概览与单位约定](#接口概览与单位约定)
2. [请求模型与约束](#请求模型与约束)
3. [POST /refrigerant/saturation：饱和性质查询](#post-refrigerantsaturation饱和性质查询)
4. [POST /refrigerant/superheated：过热蒸汽状态](#post-refrigerantsuperheated过热蒸汽状态)
5. [POST /refrigerant/two_phase：两相区状态](#post-refrigeranttwo_phase两相区状态)
6. [POST /refrigerant/pt_table：饱和 P-T 对照表](#post-refrigerantpt_table饱和-p-t-对照表)
7. [Reference 参数对焓值基准的影响](#reference-参数对焓值基准的影响)
8. [典型请求体与响应样例](#典型请求体与响应样例)
9. [错误码与故障排查](#错误码与故障排查)
10. [性能与使用建议](#性能与使用建议)

## 接口概览与单位约定

制冷剂模块对外提供四个 POST 端点，分别对应 FR-201～FR-204：

| 端点 | 用途 | 内核函数 | 主要输入 | 主要输出 |
|---|---|---|---|---|
| `/api/v1/refrigerant/saturation` | 给定温度或压力求饱和泡点、露点及液汽物性 | `saturation_at_temperature`、`saturation_at_pressure` | `fluid`、`by`、`value`、`reference` | `t_bubble_k`、`t_dew_k`、`p_bubble_pa`、`p_dew_pa`、密度、比容、焓、熵、潜热等 |
| `/api/v1/refrigerant/superheated` | 给定压力与温度求过热蒸汽物性 | `superheated` | `fluid`、`p_pa`、`t_k`、`reference` | 比容、密度、比焓、比熵、定压/定容热容、相区名称等 |
| `/api/v1/refrigerant/two_phase` | 在两相区由干度或比焓确定状态并插值得到全部属性 | `two_phase` | `fluid`、`p_pa` 或 `t_k`、`h_jkg` 或 `x`、`reference` | 比容、密度、比焓、比熵、干度、参考饱和信息 |
| `/api/v1/refrigerant/pt_table` | 按温度或压力步进生成饱和 P-T 对照表 | `pt_table` | `fluid`、`by`、`start`、`end`、`step`、`reference` | `rows` 列表中的每条饱和线记录 |

所有制冷剂相关 API 的请求字段均采用 SI 基本单位：温度为 K，压力为 Pa，比焓为 J/kg，密度为 kg/m³，比容为 m³/kg。这一点在路由层的统一校验以及 Pydantic 模型的描述字段中共同约束；API 契约文档也声明入参出参一律使用 SI 基本单位。

```mermaid
flowchart LR
    Client["调用方"] --> Routes["FastAPI 路由层<br/>只负责校验与转调"]
    Routes --> Schemas["Pydantic 请求模型"]
    Routes --> Core["refrigerant 内核函数"]
    Core --> CP["CoolProp PropsSI 实时计算"]
    Core --> Errors["DomainError 领域错误"]
    Core --> Dataset["内置工质清单"]
    Routes --> Response["返回数据 + versions"]
```

**图示来源**
- [backend/app/api/v1/routes.py:61-95](file://backend/app/api/v1/routes.py#L61-L95)
- [backend/app/api/v1/schemas.py:49-83](file://backend/app/api/v1/schemas.py#L49-L83)
- [backend/app/core/refrigerant.py:1-340](file://backend/app/core/refrigerant.py#L1-L340)

路由层不实现物理公式，仅将已校验的请求模型字段转发给内核；内核也不向 FastAPI 直接抛出异常，而是抛出领域错误，供上层统一转换为标准失败响应。因此制冷剂端点的行为边界由三层共同决定：Pydantic 模型、路由转发和内核计算。

**章节来源**
- [backend/app/api/v1/routes.py:61-95](file://backend/app/api/v1/routes.py#L61-L95)
- [backend/app/api/v1/schemas.py:49-83](file://backend/app/api/v1/schemas.py#L49-L83)
- [backend/app/core/refrigerant.py:1-12](file://backend/app/core/refrigerant.py#L1-L12)
- [backend/app/core/errors.py:1-28](file://backend/app/core/errors.py#L1-L28)

## 请求模型与约束

四个端点对应的请求模型均定义在同一个 Pydantic 模型文件中。公共字段包括：

| 字段 | 类型 | 是否必填 | 含义 |
|---|---|---|---|
| `fluid` | `str` | 是 | 工质代号，例如 `R410A`、`R134a`、`R22` |
| `reference` | `str` | 否，默认 `IIR` | 比焓与比熵的零点基准；影响 h、s 数值，不影响差值与相态判断 |
| `by` | `"temperature"` 或 `"pressure"` | 饱和与对照表必填 | 控制输入量纲与计算方向 |
| `value` | `float` | 饱和端点必填 | 由 `by` 决定单位：温度时单位为 K，压力时为 Pa |
| `p_pa` | `float` | 过热端点必填；两相与对照表可选 | 绝对压力，Pa |
| `t_k` | `float` | 两相端点可选 | 绝对温度，K |
| `h_jkg` | `float` | 两相端点可选 | 比焓，J/kg |
| `x` | `float` | 两相端点可选 | 干度，取值 [0, 1] |
| `start`、`end`、`step` | `float` | 对照表必填 | 区间起止与正步长 |

其中 `RefrigerantTwoPhaseRequest` 的关键约束并非“必须同时给出”，而是采用以下语义：`p_pa` 或 `t_k` 至少一个存在；若给出了 `p_pa`，则通过该压力下的泡点与露点进行校验；随后根据是否传入 `x`、是否传入 `h_jkg` 分别处理。若两个都没有，会报错；若同时传入 `x` 和 `h_jkg`，则优先以 `x` 确定干度。

**章节来源**
- [backend/app/api/v1/schemas.py:49-83](file://backend/app/api/v1/schemas.py#L49-L83)
- [backend/app/api/v1/routes.py:86-95](file://backend/app/api/v1/routes.py#L86-L95)

## POST /refrigerant/saturation：饱和性质查询

### 请求结构

端点接收 `RefrigerantSaturationRequest`，字段语义如下：

| 字段 | 含义 | 单位或取值 |
|---|---|---|
| `fluid` | 工质代号 | 字符串 |
| `by` | 输入类型 | `"temperature"` 或 `"pressure"` |
| `value` | 自变量 | `by="temperature"` 时为开尔文；`by="pressure"` 时为帕斯卡 |
| `reference` | 焓、熵零点基准 | 默认 `IIR` |

当 `by="temperature"` 时，内核执行 `saturation_at_temperature`，先校验温度处于三相点附近下限与临界温度之间，再分别求解饱和压力、泡点/露点温度、密度、比容、焓、熵；当 `by="pressure"` 时执行 `saturation_at_pressure`，同样完成压力到温度的反查与饱和性质填充。两者最终都通过 `_sat_payload` 生成统一响应载荷。

### 返回值字段说明

响应主体包含一组饱和性质键，常用字段的含义为：

| 字段 | 含义 | 典型取值范围 |
|---|---|---|
| `t_bubble_k` | 泡点温度 | 不低于工质适用下限，低于临界温度 |
| `t_dew_k` | 露点温度 | 非共沸混合物通常为大于等于泡点温度 |
| `p_bubble_pa` | 泡点压力 | 三相点附近下限与临界压力之间 |
| `p_dew_pa` | 露点压力 | 同压情况下两端相等 |
| `rho_f_kgm3` | 饱和液体密度 | 典型几十至数百 kg/m³ |
| `rho_g_kgm3` | 饱和蒸气密度 | 通常远小于液体密度 |
| `v_f_m3kg`、`v_g_m3kg` | 液体与气体比容 | 分别为密度的倒数 |
| `h_f_jkg`、`h_g_jkg` | 饱和液与饱和气比焓 | 取决于 `reference` |
| `latent_heat_jkg` | 汽化潜热 | 随温度升高而下降，临界点趋于零 |
| `temperature_glide_k` | 温度滑移 | 纯质近似为零，非共沸混合物可明显大于零 |

对于 `Psat`、`Tsat`、`vl`、`vg`、`hl`、`hg`、`hfg`、`x` 这类习惯写法，当前接口的更准确映射是：

- `Psat` 对应 `p_bubble_pa` 与 `p_dew_pa`；
- `Tsat` 对应 `t_bubble_k` 与 `t_dew_k`；
- `vl`、`vg` 对应 `v_f_m3kg`、`v_g_m3kg`；
- `hl`、`hg` 对应 `h_f_jkg`、`h_g_jkg`；
- `hfg` 对应 `latent_heat_jkg`；
- `x` 在此端点并不作为结果，因为它本身就是饱和线上的任意一点；若要区分液体侧与气体侧，应改用两相区端点或直接取 `x=0`、`x=1` 对应的结果。

此外，当温度接近临界温度 2 K 以内时，响应中会附加精度提示；当 `t_dew_k` 与 `t_bubble_k` 差值超过 0.5 K 时，会在 `warnings` 中提示混合物存在温度滑移。

```mermaid
flowchart TD
    Start["收到饱和请求"] --> ByCheck{"by 是 temperature 还是 pressure"}
    ByCheck -->|temperature| TempFlow["校验温度范围<br/>查找 T→P、Q=0/1"]
    ByCheck -->|pressure| PresFlow["校验压力范围<br/>查找 P→Q=0/1 温度"]
    TempFlow --> Payload["_sat_payload 填充性质"]
    PresFlow --> Payload
    Payload --> GlideCheck{"露点与泡点差值大于阈值？"}
    GlideCheck -->|是| WarnGlide["添加滑移警告"]
    GlideCheck -->|否| CriticalCheck{"接近临界温度？"}
    WarnGlide --> CriticalCheck
    CriticalCheck -->|是| WarnCritical["添加近临界警告"]
    CriticalCheck -->|否| Return["返回饱和性质载荷"]
    WarnCritical --> Return
```

**图示来源**
- [backend/app/core/refrigerant.py:213-280](file://backend/app/core/refrigerant.py#L213-L280)

### 取值范围约束

温度必须不低于工质最低适用温度，且严格低于临界温度；否则内核会拒绝求饱和性质。压力也必须高于三相点附近下限，并严格低于临界压力。这些约束来自统一的工作域检查，错误编码分别是：

| 错误码 | 触发条件 | 用户指引 |
|---|---|---|
| `T_BELOW_TRIPLE` | 温度低于工质适用范围下界 | 提高温度 |
| `T_ABOVE_CRITICAL` | 达到或超过临界温度 | 饱和线不存在，请按超临界状态处理 |
| `P_BELOW_MIN` | 压力低于三相点附近下限 | 提高压力 |
| `P_ABOVE_CRITICAL` | 达到或超过临界压力 | 不存在汽液两相区 |
| `FLUID_UNKNOWN` | `fluid` 不在内置清单 | 通过元数据清单确认可用工质 |

**章节来源**
- [backend/app/core/refrigerant.py:213-280](file://backend/app/core/refrigerant.py#L213-L280)
- [backend/app/core/refrigerant.py:135-171](file://backend/app/core/refrigerant.py#L135-L171)
- [backend/tests/test_refrigerant.py:20-66](file://backend/tests/test_refrigerant.py#L20-L66)

## POST /refrigerant/superheated：过热蒸汽状态

### 请求结构与过热度关系

`RefrigerantSuperheatedRequest` 要求 `fluid`、`p_pa`、`t_k`，可选 `reference`。计算时内核首先获取该压力下的饱和温度 `tsat`；若给定温度小于或等于饱和温度，则直接拒绝，因为过热蒸汽的温度必须严格高于同压饱和温度。

这意味着“过热度”并不是独立输入，而是隐式计算的结果：

| 字段 | 含义 |
|---|---|
| `t_sat_k` | 该压力下饱和温度 |
| `superheat_k` | 过热度，即 `t_k - t_sat_k` |

响应中还包含比容 `v_m3kg`、密度 `rho_kgm3`、比焓 `h_jkg`、比熵 `s_jkgk`、定压热容 `cp_jkgk`、定容热容 `cv_jkgk` 以及 `phase` 相区名称。相区名称由状态判定得到，过热状态下通常映射为“过热汽”。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant Route as "saturation 路由"
    participant Kernel as "refrigerant.superheated"
    participant CP as "CoolProp PropsSI"
    Caller->>Route: POST superheated { fluid, p_pa, t_k }
    Route->>Kernel: 转发三个数值与 reference
    Kernel->>Kernel: _check_fluid 与 _check_p
    Kernel->>CP: 求 P, Q=0 下的 T
    CP-->>Kernel: tsat
    Kernel->>Kernel: 判断 t_k > tsat
    Kernel->>Kernel: 计算 v、h、s、cp、cv
    Kernel-->>Route: 返回过热状态载荷
    Route-->>Caller: JSON 响应
```

**图示来源**
- [backend/app/api/v1/routes.py:81-84](file://backend/app/api/v1/routes.py#L81-L84)
- [backend/app/core/refrigerant.py:213-243](file://backend/app/core/refrigerant.py#L213-L243)

### 相区判据与警告

如果温度不够高，错误码为 `SUPERHEAT_BELOW_SAT`，提示信息会同时给出给定温度和饱和温度，便于对比差距。若温度位于临界温度附近 2 K 之内，响应还会追加近临界警告；此时虽然仍可返回结果，但物性变化剧烈，数值精度可能下降。

**章节来源**
- [backend/app/core/refrigerant.py:213-243](file://backend/app/core/refrigerant.py#L213-L243)
- [backend/tests/test_refrigerant.py:68-80](file://backend/tests/test_refrigerant.py#L68-L80)

## POST /refrigerant/two_phase：两相区状态

### 四选一约束

`RefrigerantTwoPhaseRequest` 支持三种组合方式，其内部逻辑等价于“先选压力或温度，再选择干度或焓”。可以概括为下列有效输入形式：

| 输入组合 | 状态如何确定 |
|---|---|
| `p_pa` + `x` | 压力下的干度已知，线性插值得到全部两相属性 |
| `p_pa` + `h_jkg` | 由饱和液、饱和气焓反推干度 |
| `t_k` + `x` | 温度即泡点/露点温度，再通过干度计算 |
| `t_k` + `h_jkg` | 由温度求出饱和压力与饱和焓，再反推干度 |

需要特别强调的是，压力与温度并非真正的“四选一”中的任意一个；`p_pa` 与 `t_k` 至少需要一个，但两者的取值是自洽的饱和关系。真正起选择作用的是第二组：`x` 优先，其次是 `h_jkg`。

```mermaid
flowchart TD
    Entry["进入两相区计算"] --> Fluid["校验工质"]
    Fluid --> PairCheck{"p_pa 或 t_k 是否存在"}
    PairCheck -->|都不存在| ErrPair["INPUT_REQUIRED：请给定压力或温度"]
    PairCheck -->|存在| SelectPres{"p_pa 是否为 None"}
    SelectPres -->|非 None| CheckPres["校验压力范围"]
    SelectPres -->|None| CheckTemp["校验温度范围"]
    CheckPres --> SatPairs["由压力取得泡点与露点"]
    CheckTemp --> SatTemp["由温度取得饱和压力与饱和温度"]
    SatPairs --> XCheck{"是否给出 x"}
    SatTemp --> XCheck
    XCheck -->|x 存在| QualityRange["校验 0 ≤ x ≤ 1"]
    XCheck -->|未给出| HCheck{"是否给出 h_jkg"}
    HCheck -->|h 存在| HQuality["由 h 计算质量分数"]
    HCheck -->|都没有| ErrMissing["INPUT_REQUIRED：需给定 x 或 h"]
    QualityRange --> RangeCheck{"质量分数是否在 (0,1) 邻域内"}
    HQuality --> RangeCheck
    RangeCheck -->|否| ErrMismatch["PHASE_MISMATCH：状态不在两相区"]
    RangeCheck -->|是| Interp["按干度插值 v、rho、h、s"]
    Interp --> Warnings["叠加饱和警告与相区抖动提示"]
    Warnings --> Output["返回两相状态"]
```

**图示来源**
- [backend/app/core/refrigerant.py:245-303](file://backend/app/core/refrigerant.py#L245-L303)

### 相区判据与质量分数容差

干度显式约束为闭区间 `[0, 1]`。当通过比焓反推时，由于浮点误差，代码允许质量分数略超出精确范围，但在 `-1e-9` 到 `1+1e-9` 之外会抛错，错误码为 `PHASE_MISMATCH`。超出该邻域的焓被视为位于两相区外，此时应改用饱和端点或过热/过冷状态计算。

当质量分数小于 `1e-6` 时，系统会提示接近饱和液体；当大于 `1 - 1e-6` 时会提示接近饱和气体。这两处提示不是错误，而是提醒调用方：靠近相边界时相区判断更容易出现数值抖动。

**章节来源**
- [backend/app/core/refrigerant.py:245-303](file://backend/app/core/refrigerant.py#L245-L303)
- [backend/tests/test_refrigerant.py:76-80](file://backend/tests/test_refrigerant.py#L76-L80)

## POST /refrigerant/pt_table：饱和 P-T 对照表

### 请求结构与步长规则

`RefrigerantTableRequest` 的字段为 `fluid`、`by`、`start`、`end`、`step`、`reference`。步进过程遵循以下顺序：

1. 校验 `by` 必须是 `"temperature"` 或 `"pressure"`。
2. 校验 `step` 必须严格大于 0。
3. 校验 `end` 必须严格大于 `start`。
4. 用 `n = round((end - start) / step) + 1` 估算行数，并限制不超过 500 行。
5. 从 `start` 开始，以固定步长迭代生成每条饱和记录。

当 `by="temperature"` 时，`start`、`end`、`step` 的单位均为开尔文；当 `by="pressure"` 时，单位为帕。压力模式下的每条记录中，`p_bubble_pa`、`p_dew_pa`、`p_pa` 都填写当前压力，`t_bubble_k`、`t_dew_k` 则由平衡关系反算。温度模式下的每条记录中，`p_pa` 填写当前温度对应的泡点压力。

### 行数和边界处理

最大行数设为 500，因此步长过小会导致错误而非静默截断。测试覆盖表明：温度从 253.15 K 到 283.15 K、步长为 5 K 时，会得到 7 行；并且表中第一行的压力应小于最后一行的压力，从而体现单调递增的饱和曲线。

```mermaid
flowchart TD
    Start["收到对照表请求"] --> Direction{"by 的值"}
    Direction -->|不是温度或压力| ErrDir["TABLE_DIRECTION_INVALID"]
    Direction --> ValidDir{"步长大于 0？"}
    ValidDir -->|否| ErrStep["STEP_NONPOSITIVE：步长必须大于 0"]
    ValidDir --> StepOk{"end 大于 start？"}
    StepOk -->|否| ErrRange["RANGE_INVALID"]
    StepOk --> RangeOk["计算 n = roundΔ/step + 1"]
    RangeOk --> SizeCheck{"n 小于等于 500？"}
    SizeCheck -->|否| ErrTooLarge["TABLE_TOO_LARGE"]
    SizeCheck --> Iterate{"从 start 到 end 逐个步进"}
    Iterate --> ByTemp{"by 是否为 temperature"}
    ByTemp -->|是| TempCheck["逐点校验温度工作域"]
    ByTemp -->|否| PresCheck["逐点校验压力工作域"]
    TempCheck --> BuildRow["构造一条饱和行"]
    PresCheck --> BuildRow
    BuildRow --> Done["返回 rows 列表与 reference"]
```

**图示来源**
- [backend/app/core/refrigerant.py:305-340](file://backend/app/core/refrigerant.py#L305-L340)
- [backend/tests/test_refrigerant.py:83-88](file://backend/tests/test_refrigerant.py#L83-L88)

**章节来源**
- [backend/app/api/v1/schemas.py:76-83](file://backend/app/api/v1/schemas.py#L76-L83)
- [backend/app/api/v1/routes.py:97-102](file://backend/app/api/v1/routes.py#L97-L102)
- [backend/app/core/refrigerant.py:305-340](file://backend/app/core/refrigerant.py#L305-L340)

## Reference 参数对焓值基准的影响

制冷剂内核使用 CoolProp 的 Helmholtz 型多参数状态方程进行实时物性计算，并通过常量平移来切换基准。默认基准为 `IIR`，即 0 ℃ 饱和液的比焓 200 kJ/kg、比熵 1 kJ/(kg·K)。备选基准包括 `ASHRAE`、`NBP` 以及 CoolProp 内置默认基准。

关键性质有三点：

| 项目 | 行为 |
|---|---|
| 焓的绝对值 | 不同基准会相差固定常数 |
| 比焓差值 | 在不同基准间保持不变 |
| 相态与相平衡 | 完全不受基准影响 |
| 潜热 | 因是饱和汽与饱和液之差，基准无关 |
| 返回格式 | 响应始终带有 `reference.name` 与 `reference.description` |

测试覆盖了 `R134a` 的 IIR 基准：在 0 ℃ 时饱和液比焓约为 200 kJ/kg，比熵约为 1000 J/(kg·K)，汽化潜热与饱和气比焓也可用于验证。另一项测试证明 `ASHRAE` 与 `IIR` 的 `h_g - h_f` 差值一致，而 `h_f` 本身不同，这正是“整体平移、差值不变”的直接证据。

```mermaid
flowchart LR
    IIR["IIR 基准<br/>h=200 kJ/kg<br/>s=1 kJ/kg·K"] --> Shift["相对于 IIR 的 Δh、Δs"]
    ASHRAE["ASHRAE 基准"] --> Shift
    NBP["NBP 基准"] --> Shift
    DEFAULT["COOLPROP 默认"] --> Shift
    Shift --> State["相同状态点"]
    State --> H_abs["绝对比焓不同"]
    State --> H_diff["比焓差、潜热、干度不变"]
```

**图示来源**
- [backend/app/core/refrigerant.py:21-120](file://backend/app/core/refrigerant.py#L21-L120)
- [backend/tests/test_refrigerant.py:27-59](file://backend/tests/test_refrigerant.py#L27-L59)

**章节来源**
- [backend/app/core/refrigerant.py:1-120](file://backend/app/core/refrigerant.py#L1-L120)
- [backend/tests/test_refrigerant.py:27-59](file://backend/tests/test_refrigerant.py#L27-L59)

## 典型请求体与响应样例

下面示例展示 R410A 与 R134a 在四类端点上的常见用法。为保证可读性，此处只列出字段结构与实际数值含义；实际调用时应按 SI 单位提交。

### R410A 饱和性质

请求体可写成：

```json
{
  "fluid": "R410A",
  "by": "temperature",
  "value": 273.15,
  "reference": "IIR"
}
```

该请求表示“R410A 在 0 ℃ 附近”，注意 `value` 的单位是 K。若希望基于压力查询，可将 `by` 改为 `"pressure"`，并将 `value` 设置为 Pa。由于 R410A 是非共沸混合工质，响应中 `t_bubble_k` 与 `t_dew_k` 通常不相等，并在 `warnings` 中可能出现温度滑移提示。

### R134a 饱和性质与基准效果

R134a 更接近纯质，其 0 ℃ 饱和压力的测试结果期望在 292.8 kPa 左右，相对误差允许 1%。在 IIR 基准下，饱和液比焓应接近 200 kJ/kg，潜热与饱和气比焓可作为一致性校验参考。把 `reference` 改为 `"ASHRAE"` 后，`h_f_jkg` 不再等于 200 kJ/kg，但 `h_g_jkg - h_f_jkg` 应与 IIR 的结果基本一致。

### R134a 过热蒸汽

```json
{
  "fluid": "R134a",
  "p_pa": 500000,
  "t_k": 323.15,
  "reference": "IIR"
}
```

该请求给出绝对压力 500 kPa、温度 50 ℃。返回值中的 `t_sat_k` 为该压力下的饱和温度，`superheat_k` 为正数。若 `t_k` 不大于 `t_sat_k`，请求会被拒绝。

### R134a 两相区

```json
{
  "fluid": "R134a",
  "p_pa": 400000,
  "x": 0.3,
  "reference": "IIR"
}
```

该请求表示在 400 kPa、干度 0.3 的两相状态。返回值中的 `h_jkg` 应等于该压力下饱和液焓加上 0.3 倍潜热。若改为提交 `h_jkg = 100000`，且其低于饱和液焓，则应返回 `PHASE_MISMATCH`。

### R22 饱和 P-T 对照表

```json
{
  "fluid": "R22",
  "by": "temperature",
  "start": 253.15,
  "end": 283.15,
  "step": 5,
  "reference": "IIR"
}
```

该表预期产生 7 行，压力随温度单调上升。若步长过小导致行数超过 500，应改为增大 `step`。

```mermaid
sequenceDiagram
    participant Callers as "调用方"
    participant Api as "四端点路由"
    participant Schema as "Pydantic 模型"
    participant Ref as "制冷剂内核"
    participant Tests as "端到端测试"
    Callers->>Schema: 提交 fluid、by/value/p_pa/t_k/h_jkg/x/start/end/step
    Schema-->>Api: 校验通过
    Api->>Ref: 调用具体内核函数
    Ref-->>Api: 返回标准载荷
    Api-->>Callers: JSON
    Tests->>Ref: 重复同类数值组合
    Ref-->>Tests: 断言数值区间与错误码
```

**图示来源**
- [backend/app/api/v1/routes.py:61-102](file://backend/app/api/v1/routes.py#L61-L102)
- [backend/tests/test_refrigerant.py:1-90](file://backend/tests/test_refrigerant.py#L1-L90)

**章节来源**
- [backend/tests/test_refrigerant.py:1-90](file://backend/tests/test_refrigerant.py#L1-L90)
- [backend/app/core/refrigerant.py:213-340](file://backend/app/core/refrigerant.py#L213-L340)

## 错误码与故障排查

制冷剂端点的错误主要由内核抛出 `DomainError`，然后被统一序列化为含 `code`、`message`、`detail` 的失败响应。常用错误分类如下。

### 工质不在元数据清单

当 `fluid` 与内置工质清单不一致时，内核返回 `FLUID_UNKNOWN`，`detail.allowed` 中通常包含全部允许工质。排查方法是调用元数据接口查看真实可用工质名单，然后严格使用大小写一致的代号。

### 超临界区无法取饱和性质

饱和查询要求温度低于临界温度、压力低于临界压力。达到或超过临界值时，分别返回 `T_ABOVE_CRITICAL` 或 `P_ABOVE_CRITICAL`。这类错误意味着不存在明确的汽液分界线，调用方应改为过热/超临界状态计算或两相端点以外的其他计算路径。

### 温度与压力不自洽

在 `two_phase` 中，若通过 `h_jkg` 推导出的干度落在 `(−1e-9, 1+1e-9)` 之外，错误码为 `PHASE_MISMATCH`，提示该状态不在两相区内。这是最常见的“p-t-h 不自洽”场景：给出的压力对应的饱和温区域，其焓区间与输入不符，应回退到饱和表或过冷/过热计算。

在 `superheated` 中，若 `t_k <= t_sat_k`，返回 `SUPERHEAT_BELOW_SAT`，明确给出给定温度与饱和温度，便于定位差距。

### 对照表步长与范围不合法

`pt_table` 的错误依次为：

| 错误码 | 输入特征 | 处理方式 |
|---|---|---|
| `TABLE_DIRECTION_INVALID` | `by` 不是 `temperature` 或 `pressure` | 修改方向 |
| `STEP_NONPOSITIVE` | `step ≤ 0` | 改为正数 |
| `RANGE_INVALID` | `end ≤ start` | 交换起止值 |
| `TABLE_TOO_LARGE` | 行数大于 500 | 增大 `step` |

### 其他常见原因

| 现象 | 可能原因 | 建议操作 |
|---|---|---|
| 饱和温度或压力越界 | 输入位于三相点以下或接近临界点 | 提高温度或降低压力，避免临界区 |
| 两相结果不稳定 | 干度接近 0 或 1 | 接受相邻警告或扩大距离 |
| 非共沸混合物出现滑移提示 | 工质为 R410A 等混合配方 | 根据用途选择泡点或露点温度 |
| 比焓与干度冲突 | 给出的焓不在 `h_f` 与 `h_g` 之间 | 改用两相边界内的值或回到饱和查询 |

**章节来源**
- [backend/app/core/errors.py:1-28](file://backend/app/core/errors.py#L1-L28)
- [backend/app/core/refrigerant.py:70-120](file://backend/app/core/refrigerant.py#L70-L120)
- [backend/app/core/refrigerant.py:213-340](file://backend/app/core/refrigerant.py#L213-L340)
- [backend/tests/test_refrigerant.py:62-90](file://backend/tests/test_refrigerant.py#L62-L90)

## 性能与使用建议

四个端点都不读取预先生成的静态制冷剂物性表，而是在调用时通过 CoolProp 的 Helmholtz 多参数状态方程实时计算。这带来两项直接影响：

1. **CPU 占用较高**。单个状态点可能涉及多次物性库调用，`pt_table` 会把这种调用按行数循环，因此不宜一次性请求大量步长。
2. **基准切换有缓存收益**。相对 IIR 基准的焓、熵偏移只在首次遇到某工质与某个基准时计算，后续命中共享缓存。

使用建议如下：

| 场景 | 建议 |
|---|---|
| 批量 P-T 表 | 合理设置 `step`，使行数控制在 500 以内 |
| 仅需潜热或比焓差 | 基准切换不会改变差值，不必刻意比较绝对焓 |
| 混合工质 | 关注 `temperature_glide_k` 与 `warnings` 的滑移提示 |
| 接近临界区 | 谨慎解释高精度结果，必要时增大安全裕度 |
| 两相区结果不稳 | 尽量避免干度极端接近 0 或 1 |

**章节来源**
- [backend/app/core/refrigerant.py:1-12](file://backend/app/core/refrigerant.py#L1-L12)
- [backend/app/core/refrigerant.py:21-120](file://backend/app/core/refrigerant.py#L21-L120)
- [backend/app/core/refrigerant.py:305-340](file://backend/app/core/refrigerant.py#L305-L340)