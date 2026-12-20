# REST API 参考

<cite>
**本文引用的文件**
- [routes.py](file://backend/app/api/v1/routes.py)
- [schemas.py](file://backend/app/api/v1/schemas.py)
- [errors.py](file://backend/app/core/errors.py)
- [metadata.py](file://backend/app/core/metadata.py)
- [main.py](file://backend/app/main.py)
- [lifecycle.py](file://backend/app/lifecycle.py)
- [openapi-v1.json](file://docs/contracts/openapi-v1.json)
- [test_api.py](file://backend/tests/test_api.py)
- [test_lifecycle.py](file://backend/tests/test_lifecycle.py)
</cite>

## 目录
1. [统一协议](#统一协议)
2. [通用端点](#通用端点)
3. [状态点端点](#状态点端点)
4. [制冷剂端点](#制冷剂端点)
5. [风系统端点](#风系统端点)
6. [水系统端点](#水系统端点)
7. [局部阻力端点](#局部阻力端点)
8. [蒸汽端点](#蒸汽端点)
9. [制冷循环端点](#制冷循环端点)
10. [生命周期端点](#生命周期端点)
11. [Pydantic Schema 与 SSE 心跳、宽限期集成](#pydantic-schema-与-sse-心跳宽限期集成)
12. [契约消费实践](#契约消费实践)
13. [错误处理总览](#错误处理总览)

## 统一协议

所有 `/api/v1/*` 接口遵循统一的协议约定，便于前端统一解析。

- **请求方式**：除 `/health`、`/meta` 两个 GET 端点和 `lifecycle/stream`、`lifecycle`（GET）外，其余全部为 `POST`，且 `Content-Type: application/json`。
- **单位约定（API-02）**：所有输入输出数值一律使用 SI 基本单位：温度用 K、压力用 Pa、比焓用 J/kg、体积流量用 m³/s、质量流量用 kg/s。
- **成功响应格式**：每个业务方法返回的字典都会被 `_with_meta()` 自动附加 `versions` 字段（见下方 schema），因此**所有成功的 JSON 响应都带有 `versions`**。
- **失败响应格式**：异常被 `DomainError` 或 FastAPI 校验异常捕获后，统一返回 HTTP `422`，响应体为 `{code, message, detail}` 三字段结构；未处理的底层异常返回 `500` + `{code:"INTERNAL_ERROR", message, detail:null}`。
- **版本来源**：`versions` 由 `metadata.versions()` 生成，包含 `app`（应用版本）、`data`（工程数据版本）、`coolprop`（物性库版本）、`python`（Python 版本）。

下表给出三种典型响应骨架（以 state point 为例）。

| 场景 | HTTP 状态码 | 示例响应骨架 |
| --- | --- | --- |
| 计算成功 | `200` | `{ "t_k": ..., "p_pa": ..., "h_jkg": ..., "versions": { "app": "...", "data": "...", ... } }` |
| 参数非法 | `422` | `{ "code": "FLOW_NONPOSITIVE", "message": "...", "detail": [...] }` |
| 业务校验失败 | `422` | `{ "code": "DOMAIN_ERROR_CODE", "message": "...", "detail": {...} }` |
| 内部异常 | `500` | `{ "code": "INTERNAL_ERROR", "message": "程序内部错误：...", "detail": null }` |

**本节来源**
- [routes.py:1-30](file://backend/app/api/v1/routes.py#L1-L30)
- [main.py:75-120](file://backend/app/main.py#L75-L120)
- [metadata.py:110-130](file://backend/app/core/metadata.py#L110-L130)

## 通用端点

### GET /api/v1/health

存活与健康检查，返回应用名称与版本信息集合。

**请求**

无。

**响应 Schema**

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `status` | string | 固定为 `"ok"` |
| `app` | string | 应用显示名 |
| `versions` | object | `{ app, data, coolprop, python }` |

**示例响应**

```json
{
  "status": "ok",
  "app": "暖通热力参数查询",
  "versions": {
    "app": "2.1.0",
    "data": "2.1.0",
    "coolprop": "7.x",
    "python": "3.11.x"
  }
}
```

### GET /api/v1/meta

单位换算表、工质清单、规格系列与默认参数。冷启动时 CoolProp 预热未完成，`fluids` 中的物性详情会延迟填充，避免阻塞首屏。

**请求**

无。

**响应 Schema（节选关键字段）**

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `app.name` / `app.version` | string | 应用名与版本号 |
| `versions` | object | 同 `health` |
| `units` | object | 按 `quantity` 分组的 `{label, default, units[]}` |
| `fluids` | array | 工质列表（`fluid, name, family`，预热后含临界参数） |
| `reference_states` | object | 各介质零基点引用状态 |
| `defaults` | object | 默认参数（大气压、粗糙度、效率、裕量等） |
| `duct_materials` | array<string> | 风管材料枚举 |
| `pipe_specs` | object | 按材料分组的 `{label, dn, id_mm, od_mm, wall_mm}` |
| `exhaust_hoods` | array | 附录5 排气罩编号目录 |
| `duct_fittings` | array | 风管管件目录（含 zeta、params、entries） |

**注意**：`units` 中每个 `unit` 条目含 `unit`、`symbol`、`scale`、`offset`、`note` 五字段，供前端做线性换算。

**示例请求**

无。

### POST /api/v1/units/convert

单位换算，文档指定其为**前端唯一换算来源**。

**请求 Body（UnitConvertRequest）**

| 字段 | 必填 | 类型 | 取值范围 / 说明 |
| --- | --- | --- | --- |
| `value` | 是 | float | 待换算的数值 |
| `quantity` | 是 | string | 物理量标识，如 `pressure`、`temperature`、`energy_specific`、`velocity`、`length`、`mass_flow` 等（参见 QUANTITY_LABELS） |
| `from_unit` | 是 | string | 源单位符号（如 `kPa`、`C`） |
| `to_unit` | 是 | string | 目标单位符号（如 `bar`、`F`） |

**响应 Schema**

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `value` | float | 换算后的数值 |
| `quantity` | string | 回显物理量标识 |
| `from_unit` / `to_unit` | string | 回显换算方向 |
| `versions` | object | 统一附加 |

**典型请求体**

```json
{
  "value": 100,
  "quantity": "pressure",
  "from_unit": "kPa",
  "to_unit": "bar"
}
```

**本节来源**
- [routes.py:22-36](file://backend/app/api/v1/routes.py#L22-L36)
- [metadata.py:12-140](file://backend/app/core/metadata.py#L12-L140)

## 状态点端点

### POST /api/v1/state/point

通用状态点计算，是湿空气、干空气、制冷剂、水、蒸汽的统一入口（FR 对应由 `medium` 分发）。

**请求 Body（StatePointRequest）**

| 字段 | 必填 | 类型 | 取值范围 / 说明 |
| --- | --- | --- | --- |
| `medium` | 是 | enum | `"moist_air" \| "air" \| "refrigerant" \| "water" \| "steam"` |
| `pair` | 是 | tuple[str,str] | 两个独立参数的短键数组 |
| `values` | 是 | dict[str,float] | 值字典；温度 K、压力 Pa、比焓 J/kg、比熵 J/(kg·K)、含湿量 kg/kg、相对湿度 %、干度 `-` |
| `fluid` | 否 | string\|null | medium 为 refrigerant 时填写工质 |
| `reference` | 否 | string | 默认为 `"IIR"` |
| `p_atm_pa` | 否 | float | 标准大气压，默认 `101325.0` |

**响应 Schema**：结果对象 + 统一附加的 `versions`。

**典型请求体（湿空气，已知 t、rh）**

```json
{
  "medium": "moist_air",
  "pair": ["t", "rh"],
  "values": {"t": 293.15, "rh": 50},
  "p_atm_pa": 101325.0
}
```

### POST /api/v1/moistair/state

湿空气状态点专用入口（FR-3xx），对 `t`/`tw`/`tdp` 三个键自动执行 `−273.15` 做 K→℃ 转换后再交给内核。

**请求 Body（MoistAirStateRequest）**

| 字段 | 必填 | 类型 | 取值范围 |
| --- | --- | --- | --- |
| `pair` | 是 | tuple[str,str] | 任意两个独立参数的短键 |
| `values` | 是 | dict[str,float] | 同上 |
| `p_pa` | 否 | float | 静压，默认 `101325.0` |

**典型请求体**

```json
{
  "pair": ["t", "rh"],
  "values": {"t": 20, "rh": 60},
  "p_pa": 101325.0
}
```

### POST /api/v1/moistair/reverse

状态点反查（FR-302）：由比焓 `h_jkg` 与另一个参数求全部温度解。

**请求 Body（MoistAirReverseRequest）**

| 字段 | 必填 | 类型 | 取值范围 |
| --- | --- | --- | --- |
| `h_jkg` | 是 | float | 比焓 J/kg |
| `other` | 是 | enum | `"w" \| "rh" \| "tdp" \| "pv"` |
| `value` | 是 | float | 另一参数值；若 `other == "tdp"` 则自动 −273.15 |
| `p_pa` | 否 | float | 静压，默认 `101325.0` |

**响应 Schema**

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `solutions` | array<number> | 温度解列表（K） |
| `count` | int | 解个数 |
| `source` | string | 当前使用的源（`moist_air.SOURCE`） |
| `versions` | object | 统一附加 |

**典型请求体**

```json
{
  "h_jkg": 55000,
  "other": "rh",
  "value": 50,
  "p_pa": 101325.0
}
```

**本节来源**
- [routes.py:38-90](file://backend/app/api/v1/routes.py#L38-L90)
- [schemas.py:20-70](file://backend/app/api/v1/schemas.py#L20-L70)

## 制冷剂端点

### POST /api/v1/refrigerant/saturation

饱和性质（FR-201），支持按温度或压力查表。

**请求 Body（RefrigerantSaturationRequest）**

| 字段 | 必填 | 类型 | 取值范围 |
| --- | --- | --- | --- |
| `fluid` | 是 | string | 工质标识 |
| `by` | 是 | enum | `"temperature"` 或 `"pressure"` |
| `value` | 是 | float | by=temperature 为 K；by=pressure 为 Pa |
| `reference` | 否 | string | 默认为 `"IIR"` |

**典型请求体**

```json
{
  "fluid": "R134a",
  "by": "temperature",
  "value": 277.15
}
```

### POST /api/v1/refrigerant/superheated

过热蒸汽区（FR-202）。

**请求 Body（RefrigerantSuperheatedRequest）**

| 字段 | 必填 | 类型 | 取值范围 |
| --- | --- | --- | --- |
| `fluid` | 是 | string | 工质标识 |
| `p_pa` | 是 | float | 绝对压力 Pa |
| `t_k` | 是 | float | 绝对温度 K |
| `reference` | 否 | string | 默认为 `"IIR"` |

### POST /api/v1/refrigerant/two_phase

两相区求解（FR-203），四组输入任选其一确定状态。

**请求 Body（RefrigerantTwoPhaseRequest）**

| 字段 | 必填 | 类型 | 取值范围 |
| --- | --- | --- | --- |
| `fluid` | 是 | string | 工质标识 |
| `p_pa` | 否 | float\|null | 绝对压力 Pa |
| `t_k` | 否 | float\|null | 绝对温度 K |
| `h_jkg` | 否 | float\|null | 比焓 J/kg |
| `x` | 否 | float\|null | 干度，(0,1) |
| `reference` | 否 | string | 默认为 `"IIR"` |

**典型请求体**

```json
{
  "fluid": "R410A",
  "p_pa": 1013250,
  "t_k": 303.15
}
```

### POST /api/v1/refrigerant/pt_table

饱和 P-T 对照表（FR-204），生成连续表格。

**请求 Body（RefrigerantTableRequest）**

| 字段 | 必填 | 类型 | 取值范围 |
| --- | --- | --- | --- |
| `fluid` | 是 | string | 工质标识 |
| `by` | 是 | enum | `"temperature"` 或 `"pressure"` |
| `start` | 是 | float | 起始值（K 或 Pa） |
| `end` | 是 | float | 终止值 |
| `step` | 是 | float | 步长（>0） |
| `reference` | 否 | string | 默认为 `"IIR"` |

**典型请求体**

```json
{
  "fluid": "R22",
  "by": "temperature",
  "start": 230,
  "end": 300,
  "step": 5
}
```

**本节来源**
- [routes.py:92-130](file://backend/app/api/v1/routes.py#L92-L130)
- [schemas.py:72-105](file://backend/app/api/v1/schemas.py#L72-L105)

## 风系统端点

### POST /api/v1/duct/size

风管规格选型（FR-401），根据风量、形状、风速/比摩阻、压力等级等选择圆管/矩管尺寸。

**请求 Body（DuctSizeRequest）**

| 字段 | 必填 | 类型 | 默认值 | 取值范围 / 说明 |
| --- | --- | --- | --- | --- |
| `q_m3s` | 是 | float | — | 体积流量 m³/s |
| `shape` | 否 | enum | `"round"` | `"round"` 或 `"rect"` |
| `v_mps` | 否 | float\|null | — | 设计风速 m/s |
| `rm_pam` | 否 | float\|null | — | 比摩阻 Pa/m |
| `snap` | 否 | enum | `"up"` | `"up"` \| `"down"` \| `"nearest"` |
| `material` | 否 | string | `"镀锌钢板"` | 风管材料 |
| `pressure_class` | 否 | enum | `"medium"` | `"low"` \| `"medium"` \| `"high"` |
| `t_k` | 否 | float | `293.15` | 温度 K |
| `p_pa` | 否 | float | `101325.0` | 压力 Pa |
| `roughness_mm` | 否 | float\|null | — | 粗糙度 mm |

**典型请求体**

```json
{
  "q_m3s": 0.333,
  "shape": "round",
  "v_mps": 8,
  "material": "镀锌钢板",
  "pressure_class": "medium"
}
```

### POST /api/v1/duct/friction

风管比摩阻与三量反查（FR-402、FR-403），支持给定 Q/V/d/rm 中部分字段反求其余量。

**请求 Body（DuctFrictionRequest）**

| 字段 | 必填 | 类型 | 默认值 | 取值范围 / 说明 |
| --- | --- | --- | --- | --- |
| `q_m3s` | 否 | float\|null | — | 体积流量 m³/s |
| `v_mps` | 否 | float\|null | — | 流速 m/s |
| `d_m` | 否 | float\|null | — | 圆管直径 m |
| `rm_pam` | 否 | float\|null | — | 比摩阻 Pa/m |
| `shape` | 否 | enum | `"round"` | `"round"` 或 `"rect"` |
| `a_m` | 否 | float\|null | — | 矩形边 a |
| `b_m` | 否 | float\|null | — | 矩形边 b |
| `material` | 否 | string | `"镀锌钢板"` | 材料 |
| `t_k` | 否 | float | `293.15` | 温度 K |
| `p_pa` | 否 | float | `101325.0` | 压力 Pa |
| `roughness_mm` | 否 | float\|null | — | 粗糙度 |

**典型请求体**

```json
{
  "q_m3s": 0.333,
  "d_m": 0.2,
  "material": "镀锌钢板",
  "t_k": 293.15,
  "p_pa": 101325.0
}
```

**本节来源**
- [routes.py:132-152](file://backend/app/api/v1/routes.py#L132-L152)
- [schemas.py:107-146](file://backend/app/api/v1/schemas.py#L107-L146)

## 水系统端点

### POST /api/v1/water/flow

冷热量—水流量—温差换算（FR-502）。`q_kw`、`g_m3h`、`dt_k` 三者填一个即可推算其余，并可选附带平均温度 `t_mean_k` 用于修正密度与比热容。

**请求 Body（WaterFlowRequest）**

| 字段 | 必填 | 类型 | 默认值 | 取值范围 / 说明 |
| --- | --- | --- | --- | --- |
| `q_kw` | 否 | float\|null | — | 冷/热量 kW |
| `g_m3h` | 否 | float\|null | — | 体积流量 m³/h |
| `dt_k` | 否 | float\|null | — | 供回水温差 K |
| `t_mean_k` | 否 | float\|null | — | 平均温度 K（入参传 K，内部转 ℃） |
| `usage` | 否 | enum | `"chilled"` | `"chilled"` \| `"cooled"` \| `"hot"` |

**典型请求体**

```json
{
  "q_kw": 100,
  "dt_k": 5,
  "usage": "chilled"
}
```

### POST /api/v1/water/pipe

水管比摩阻与管径选型（FR-503），支持按流量+流速或流量+比摩阻两种方式。

**请求 Body（WaterPipeRequest）**

| 字段 | 必填 | 类型 | 默认值 | 取值范围 / 说明 |
| --- | --- | --- | --- | --- |
| `q_m3s` | 是 | float | — | 体积流量 m³/s |
| `material` | 否 | string | `"焊接钢管"` | 管材 |
| `v_mps` | 否 | float\|null | — | 流速 m/s |
| `rm_pam` | 否 | float\|null | — | 比摩阻 Pa/m |
| `usage` | 否 | enum | `"chilled"` | `"chilled"` \| `"cooled"` \| `"hot"` |
| `snap` | 否 | enum | `"up"` | `"up"` \| `"down"` \| `"nearest"` |
| `t_k` | 否 | float\|null | — | 温度 K（内部转 ℃） |

### GET /api/v1/water/properties

水物性便捷查询入口（P1），仅接受 URL query 参数。

**Query 参数**

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `t_c` | float | 是 | — | 温度 ℃ |
| `p_pa` | float | 否 | `101325.0` | 压力 Pa |

**典型请求**

```
GET /api/v1/water/properties?t_c=50&p_pa=101325
```

### POST /api/v1/water/properties

水物性（FR-501）POST 形态。

**请求 Body（WaterPropertiesRequest）**

| 字段 | 必填 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `t_c` | 是 | float | — | 温度 ℃ |
| `p_pa` | 否 | float | `101325.0` | 压力 Pa |

**本节来源**
- [routes.py:154-174](file://backend/app/api/v1/routes.py#L154-L174)
- [schemas.py:148-170](file://backend/app/api/v1/schemas.py#L148-L170)

## 局部阻力端点

### POST /api/v1/localresistance/solve

局部阻力计算（公式推导构件 + 08K106 排气罩 + 附录5 风道管件），通过 `fitting` 字段进行多分支分发。

**请求 Body（LocalResistanceRequest）核心字段**

| 字段 | 必填 | 类型 | 默认值 | 取值范围 / 说明 |
| --- | --- | --- | --- | --- |
| `fitting` | 是 | enum | — | `"sudden_expansion"`、`"sudden_contraction"`、`"gradual_expansion"`、`"gradual_contraction"`、`"custom"`、`"exhaust_hood"`、`"duct_fitting"` |
| `medium` | 否 | enum | `"air"` | `"air"` 或 `"water"` |
| `q_m3s` | 条件必填 | float\|null | — | 与 `v_mps` 二选一 |
| `v_mps` | 条件必填 | float\|null | — | 与 `q_m3s` 二选一 |
| `sigma` | 否 | float\|null | — | 突然缩小缩脉收缩系数 `(0,1]` |
| `k` | 条件必填 | float\|null | — | 渐扩/渐缩管系数 |
| `zeta` | 条件必填 | float\|null | — | custom 直接给定的局部阻力系数 |
| `ref_section` | 否 | enum | `"section1"` | `"section1"` 或 `"section2"` |
| `source_note` | 条件必填 | string\|null | — | custom 出处备注 |
| `rho_kgm3` | 否 | float\|null | — | 直接指定密度 |
| `hood_id` | 条件必填 | string\|null | — | exhaust_hood：08K106 编号 |
| `fitting_id` | 条件必填 | string\|null | — | duct_fitting：附件编号 |
| `fitting_spec` | 条件必填 | string\|null | — | 精确匹配的全串规格 |
| `fitting_params` | 条件必填 | dict\|null | — | 参数轴精确匹配不插值 |
| `d_m` / `a_m` / `b_m` | — | float\|null | — | exhaust_hood 基准断面几何 |
| `d1_m/a1_m/b1_m`、`d2_m/a2_m/b2_m` | — | float\|null | — | 两端断面 |
| `shape` / `shape1` / `shape2` | — | enum | `"round"` | `"round"` 或 `"rect"` |
| `t_k` | 否 | float | `293.15` | 温度 K |
| `p_pa` | 否 | float | `101325.0` | 压力 Pa |

**典型请求体（附录5 管件）**

```json
{
  "fitting": "duct_fitting",
  "medium": "air",
  "q_m3s": 0.5,
  "d_m": 0.25,
  "fitting_id": "tee",
  "fitting_spec": "No2（α=90°）",
  "ref_section": "section1",
  "p_pa": 101325.0
}
```

**典型请求体（自定义阻力系数）**

```json
{
  "fitting": "custom",
  "medium": "air",
  "v_mps": 6,
  "zeta": 1.2,
  "source_note": "手动取自样本手册",
  "t_k": 293.15,
  "p_pa": 101325.0
}
```

**本节来源**
- [routes.py:176-190](file://backend/app/api/v1/routes.py#L176-L190)
- [schemas.py:172-200](file://backend/app/api/v1/schemas.py#L172-L200)

## 蒸汽端点

### POST /api/v1/steam/saturation

饱和水蒸气表查询（FR-601，P1）。

**请求 Body（SteamSaturationRequest）**

| 字段 | 必填 | 类型 | 取值范围 |
| --- | --- | --- | --- |
| `by` | 是 | enum | `"temperature"` 或 `"pressure"` |
| `value` | 是 | float | by=temperature 为 K；by=pressure 为 Pa |

**典型请求体**

```json
{
  "by": "temperature",
  "value": 373.15
}
```

### POST /api/v1/steam/saturation_table

饱和水蒸气整表（FR-601），生成连续表格。

**请求 Body（SteamSaturationTableRequest）**

| 字段 | 必填 | 类型 | 取值范围 |
| --- | --- | --- | --- |
| `by` | 是 | enum | `"temperature"` 或 `"pressure"` |
| `start` | 是 | float | 起始值（K 或 Pa） |
| `end` | 是 | float | 终止值 |
| `step` | 是 | float | 步长（>0） |

**典型请求体**

```json
{
  "by": "pressure",
  "start": 101325,
  "end": 2000000,
  "step": 100000
}
```

### POST /api/v1/steam/state

水/水蒸气状态点，复用通用 state point 内核（medium=`"steam"`）。

**请求 Body（SteamStateRequest）**

| 字段 | 必填 | 类型 | 说明 |
| --- | --- | --- | --- |
| `pair` | 是 | tuple[str,str] | 两个独立参数的短键 |
| `values` | 是 | dict[str,float] | 参数值 |

**典型请求体**

```json
{
  "pair": ["p_pa", "t_k"],
  "values": {"p_pa": 101325, "t_k": 400}
}
```

**本节来源**
- [routes.py:192-206](file://backend/app/api/v1/routes.py#L192-L206)
- [schemas.py:202-212](file://backend/app/api/v1/schemas.py#L202-L212)

## 制冷循环端点

### POST /api/v1/cycle/solve

制冷循环求解（M8）：单级/双级/复叠模板 + 可选状态点指定。

**请求 Body（CycleSolveRequest）核心字段**

| 字段 | 必填 | 类型 | 默认值 | 取值范围 / 说明 |
| --- | --- | --- | --- | --- |
| `fluid` | 是 | string | — | 低温级工质 |
| `cycle` | 是 | enum | — | `"basic"`、`"superheat_subcool"`、`"regenerator"`、`"two_stage_complete"`、`"two_stage_incomplete"`、`"cascade"` |
| `t_evap_k` | 是 | float | — | 蒸发温度 K（按露点取蒸发压力） |
| `t_cond_k` | 是 | float | — | 冷凝温度 K（按泡点取冷凝压力） |
| `superheat_k` | 否 | float | `5.0` | 吸气过热度 K |
| `subcool_k` | 否 | float | `3.0` | 液体过冷度 K |
| `eta_isen` | 否 | float | `0.80` | 等熵效率 `(0,1]` |
| `eta_isen_hp` | 否 | float\|null | — | 高压级/高温级等熵效率，缺省同 `eta_isen` |
| `q_evap_kw` | 否 | float\|null | — | 制冷量 kW，给出后附各级质量流量与压缩机功率 |
| `overrides` | 否 | dict\|null | — | `{ t_suction_k / t_liquid_k / t_discharge_k: K }` |
| `reference` | 否 | string | `"IIR"` | 物性表引用 |
| `t_middle_k` | 否 | float\|null | — | 中间温度 K |
| `subcool_coil_k` | 否 | float\|null | — | 中间不完全冷却盘管出口过冷度 K |
| `approach_k` | 否 | float\|null | — | 复叠式冷凝蒸发器换热温差 K |
| `fluid_ht` | 否 | string\|null | — | 复叠式高温级工质 |

**典型请求体（单级）**

```json
{
  "fluid": "R134a",
  "cycle": "basic",
  "t_evap_k": 273.15,
  "t_cond_k": 313.15,
  "eta_isen": 0.80,
  "q_evap_kw": 10
}
```

**本节来源**
- [routes.py:208-220](file://backend/app/api/v1/routes.py#L208-L220)
- [schemas.py:214-225](file://backend/app/api/v1/schemas.py#L214-L225)
- [openapi-v1.json:900-1060](file://docs/contracts/openapi-v1.json#L900-L1060)

## 生命周期端点

生命周期机制用于在关闭最后一个页面后停止本地服务（浏览器崩溃则由连接超时兜底；刷新页面因宽限期不会误退出）。配置保存在 `%LOCALAPPDATA%\HVACThermoQuery\settings.json`，可通过环境变量 `HVAC_SETTINGS_PATH` 覆盖。

### GET /api/v1/lifecycle

读取当前页策略与在线页数。

**请求**

无。

**响应 Schema**

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `close_on_leave` | bool | 是否开启关页停服 |
| `pages` | int | 当前保持连接的页面数 |

**典型响应**

```json
{"close_on_leave": true, "pages": 1}
```

### POST /api/v1/lifecycle

设置“关闭页面后是否停止本地服务”。

**请求 Body（LifecyclePolicyRequest）**

| 字段 | 必填 | 类型 | 说明 |
| --- | --- | --- | --- |
| `close_on_leave` | 是 | bool | 关闭页面后自动停服开关 |

**响应 Schema**：同 `GET /lifecycle` 的 `status`。

**典型请求体**

```json
{"close_on_leave": false}
```

### POST /api/v1/lifecycle/leave

页面关闭通知（由浏览器 `sendBeacon` 调用），用于缩短检测延迟。

**Query 参数**

| 参数 | 类型 | 必填 | 长度限制 | 说明 |
| --- | --- | --- | --- | --- |
| `conn` | string | 是 | `[1, 64]` | 连接标识（SSE 同一 `conn`） |

**响应 Schema**

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `ok` | bool | 固定 `true` |

**典型请求**

```
POST /api/v1/lifecycle/leave?conn=page-a
```

### GET /api/v1/lifecycle/stream

SSE 页面存活连接，服务端每 `STREAM_PING_S` = 2.5 s 发送一次 ping，客户端据此判断连接是否存活。首次推送一条 `retry` 与 `connected` 事件作为握手确认；断线触发 `disconnect`。

**Query 参数**

| 参数 | 类型 | 必填 | 长度限制 | 说明 |
| --- | --- | --- | --- | --- |
| `conn` | string | 是 | `[1, 64]` | 连接标识 |

**响应头**

| 头部 | 值 | 说明 |
| --- | --- | --- |
| `media_type` | `text/event-stream` | SSE 流媒体 |
| `Cache-Control` | `no-cache, no-transform` | 禁止缓存与缓存转换 |
| `X-Accel-Buffering` | `no` | 代理层不缓冲 |

**事件序列（概念流程）**

```mermaid
sequenceDiagram
    participant FE as "前端页面"
    participant API as "FastAPI 路由"
    participant LC as "Lifecycle"
    participant CP as "CoolProp 物性库"

    FE->>API: GET /api/v1/lifecycle/stream?conn=page-a
    API->>LC: connect(conn)
    API-->>FE: "retry: 2000\\n\\n: connected\\n\\n"
    loop 每 2.5 秒
        API->>API: await request.is_disconnected()
        API->>CP: start()
        API-->>FE: ": ping\\n\\n"
    end
    FE--xAPI: 断开（浏览器关闭/网络中断）
    API->>LC: disconnect(conn)
```

**本节来源**
- [routes.py:202-224](file://backend/app/api/v1/routes.py#L202-L224)
- [lifecycle.py:1-161](file://backend/app/lifecycle.py#L1-L161)
- [test_lifecycle.py:1-56](file://backend/tests/test_lifecycle.py#L1-L56)

## Pydantic Schema 与 SSE 心跳、宽限期集成

### Pydantic 校验与 422 映射

所有请求模型均继承自 Pydantic `BaseModel`，并在 `Field(...)` 中使用 `gt`/`le`/`minLength`/`maxLength`/`enum` 完成参数约束。FastAPI 会在路由层先完成校验，失败抛出 `RequestValidationError`，再由 `main.py` 中的 `validation_error_handler` 统一转成 `HTTP 422` + `{ code:"VALIDATION_ERROR", message, detail }`。

领域层的 `DomainError` 会被 `domain_error_handler` 捕获，返回 `HTTP 422` + `{ code, message, detail }`，例如单位未知、流体为空、流速非正等。未预期的裸异常走 `unhandled_error_handler`，返回 `500` + `{ code:"INTERNAL_ERROR" }`。

### SSE 心跳与宽限期

生命周期模块定义了三条关键常量：

| 常量 | 值 | 含义 |
| --- | --- | --- |
| `GRACE_S` | `3.0` | 宽限期秒数：全连接断开后等待这么久才真正关闭服务，防刷新误杀 |
| `TICK_S` | `0.5` | 守护线程检查周期 |
| `STREAM_PING_S` | `2.5` | SSE 心跳间隔 |

运行时行为：

- `connect(conn)` 把该 `conn` 计数加一并清除空标记；重复 `connect`（SSE 重连）按计数累计而非叠加。
- `disconnect(conn)` 计数减一，归零时记录 `_empty_since = time.monotonic()`。
- `leave(conn)` 直接移除（`sendBeacon` 提前上报），不等 SSE 断开。
- `_watch` 守护线程每 `TICK_S` 扫描一次：若有连接就清 `_empty_since`；否则当 `_seen_page && close_on_leave` 成立且已空超 `GRACE_S` 时置位 `_stopping` 并回调 uvicorn 的 `should_exit`。

前端侧建议在 `beforeunload` 用 `navigator.sendBeacon("/api/v1/lifecycle/leave?conn=xxx", "")` 发一次离开通知，可大幅缩短等待时间。

**本节来源**
- [lifecycle.py:20-30](file://backend/app/lifecycle.py#L20-L30)
- [lifecycle.py:60-140](file://backend/app/lifecycle.py#L60-L140)
- [main.py:75-120](file://backend/app/main.py#L75-L120)
- [errors.py:1-28](file://backend/app/core/errors.py#L1-L28)

## 契约消费实践

`docs/contracts/openapi-v1.json` 由 FastAPI 在运行期自动导出，路径为 `/api/openapi.json`；测试中验证了它必须覆盖全部公开路由（包括 lifecycle 的三个地址）。前端可按以下步骤消费：

1. **启动时拉取契约**：`GET /api/openapi.json`，获得完整 OpenAPI 3.1 文档（`paths`、`components.schemas`、`info` 等）。
2. **校验覆盖率**：测试用例 `test_openapi_covers_all_routes` 断言以下路径必须在契约中出现——`/api/v1/health`、`/api/v1/meta`、`/api/v1/state/point`、`/api/v1/refrigerant/{saturation,superheated,two_phase,pt_table}`、`/api/v1/duct/{size,friction}`、`/api/v1/water/{flow,pipe}`、`/api/v1/steam/saturation`、`/api/v1/units/convert`、`/api/v1/lifecycle`、`/api/v1/lifecycle/stream`、`/api/v1/lifecycle/leave`。（注：`/api/v1/localresistance/solve` 与 `/api/v1/cycle/solve`、`/api/v1/moistair/{state,reverse}` 同样在路由中注册；契约应随之更新。）
3. **动态解析 Request 字段**：从 `#/components/schemas/<Name>Request` 的 `properties` 逐项读取 `type`、`enum`、`default`、`description`、`exclusiveMinimum`/`maximum` 等信息，渲染表单与校验提示，做到无需硬编码字段清单。
4. **按需加载物性库**：`/meta` 在 CoolProp 预热前会延迟填充 `fluids` 的物性详情，前端应先拿到元数据再决定是否发起预热；预热实际发生在 SSE 的首次心跳里（`coolprop_rt.start()`）。
5. **统一错误处理**：收到 `422` 时读取 `code` 展示中文 `message`，`detail` 可用于定位到具体字段。
6. **订阅生命周期的 `conn` 语义**：SSE 的 `conn` 同时是 `leave` 的唯一凭据，前后端必须一致（建议前端每次建立 SSE 时随机生成一段 ≤64 字符的 ID）。

**本节来源**
- [openapi-v1.json:1-12](file://docs/contracts/openapi-v1.json#L1-L12)
- [openapi-v1.json:1100-1906](file://docs/contracts/openapi-v1.json#L1100-L1906)
- [test_api.py:186-200](file://backend/tests/test_api.py#L186-L200)

## 错误处理总览

| 异常来源 | 触发条件 | HTTP 状态码 | 响应体 |
| --- | --- | --- | --- |
| DomainError | 业务校验失败（单位未知、流体为空、流速非正等） | `422` | `{ code, message, detail }` |
| RequestValidationError | Pydantic 字段类型/枚举/范围不合法 | `422` | `{ code:"VALIDATION_ERROR", message, detail: [ValidationErrors] }` |
| 未预期异常 | 未被捕获的 Python 异常 | `500` | `{ code:"INTERNAL_ERROR", message, detail:null }` |

其中 `DomainError.to_dict()` 固定输出 `{"code","message","detail"}` 三字段，`detail` 可为 `None` 或任意可 JSON 序列化的结构，方便前端按错误码分流展示。

**本节来源**
- [errors.py:1-28](file://backend/app/core/errors.py#L1-L28)
- [main.py:75-120](file://backend/app/main.py#L75-L120)