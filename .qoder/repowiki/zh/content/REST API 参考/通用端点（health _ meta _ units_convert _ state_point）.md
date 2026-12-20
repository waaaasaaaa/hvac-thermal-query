# 通用端点（health / meta / units/convert / state/point）

<cite>
**本文档引用的文件**
- [routes.py](file://backend/app/api/v1/routes.py)
- [schemas.py](file://backend/app/api/v1/schemas.py)
- [metadata.py](file://backend/app/core/metadata.py)
- [state.py](file://backend/app/core/state.py)
- [coolprop_rt.py](file://backend/app/core/coolprop_rt.py)
- [errors.py](file://backend/app/core/errors.py)
- [dataset.py](file://backend/app/core/dataset.py)
- [refrigerant.py](file://backend/app/core/refrigerant.py)
- [moist_air.py](file://backend/app/core/moist_air.py)
- [test_api.py](file://backend/tests/test_api.py)
- [api.js](file://frontend/js/api.js)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构定位](#项目结构定位)
3. [通用端点总览](#通用端点总览)
4. [健康检查 GET /health](#健康检查-get-health)
5. [元数据 GET /meta](#元数据-get-meta)
6. [单位换算 POST /units/convert](#单位换算-post-unitsconvert)
7. [状态点 POST /state/point](#状态点-post-statepoint)
8. [依赖关系分析](#依赖关系分析)
9. [性能考量](#性能考量)
10. [故障排查指南](#故障排查指南)
11. [小结](#小结)

## 引言

本节聚焦后端「通用端点」，即 `health`、`meta`、`units/convert` 与 `state/point` 四个最基础、最轻量的 REST 接口。它们不实现具体工程公式（如风管选型、制冷循环），只做三件事：**探针**（是否存活）、**公告板**（前端启动时必须拉取的字典数据）与**统一入口**（把 SI 基本单位的请求分发给湿空气、干空气、制冷剂、水、蒸汽五类物性计算）。

这四个端点共同的特点：

- 路由定义在 `backend/app/api/v1/routes.py`，仅负责参数校验与调用内核模块；
- 请求体模型定义在 `backend/app/api/v1/schemas.py`（Pydantic）；
- 业务语义封装在 `backend/app/core/*.py` 中；
- 返回体一律由 `_with_meta(payload)` 包装，自动带上 `versions` 字段（应用版本、数据版本、CoolProp 版本、Python 版本）。

前端通过 `frontend/js/api.js` 中的 `api.health()` / `api.meta()` / `api.post('/units/convert', ...)` / `api.post('/state/point', ...)` 调用。

**章节来源**
- [routes.py:1-200](file://backend/app/api/v1/routes.py#L1-L200)
- [schemas.py:1-200](file://backend/app/api/v1/schemas.py#L1-L200)

## 项目结构定位

```mermaid
graph TB
    subgraph "前端"
        ApiJs["frontend/js/api.js<br/>http 客户端"]
    end

    subgraph "FastAPI 路由层"
        Routes["app/api/v1/routes.py<br/>Router + 五个 with_meta 包装"]
        Schemas["app/api/v1/schemas.py<br/>UnitConvertRequest<br/>StatePointRequest"]
    end

    subgraph "核心内核 app/core"
        MetaCore["core/metadata.py<br/>health/meta/convert/目录"]
        StateCore["core/state.py<br/>state_point 分发器"]
        CoolPropRT["core/coolprop_rt.py<br/>延迟加载 CoolProp"]
        Errors["core/errors.py<br/>DomainError"]
        Dataset["core/dataset.py<br/>CSV/JSON 数据加载"]
        MoistAir["core/moist_air.py<br/>ASHRAE 湿空气"]
        Refrigerant["core/refrigerant.py<br/>CoolProp 制冷剂"]
    end

    subgraph "数据文件 core/data"
        VersionJson["version.json"]
        UnitCsv["unit_conversions.csv"]
        RefrigCsv["refrigerants.csv"]
    end

    ApiJs --> Routes
    Routes --> Schemas
    Routes --> MetaCore
    Routes --> StateCore
    StateCore --> MoistAir
    StateCore --> Refrigerant
    StateCore --> CoolPropRT
    MetaCore --> Dataset
    MetaCore --> CoolPropRT
    MetaCore --> RefrigCsv
    MetaCore --> UnitCsv
    MetaCore --> VersionJson
```

**图示来源**
- [routes.py:1-200](file://backend/app/api/v1/routes.py#L1-L200)
- [state.py:1-200](file://backend/app/core/state.py#L1-L200)
- [metadata.py:1-247](file://backend/app/core/metadata.py#L1-L247)
- [coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)

**章节来源**
- [routes.py:1-200](file://backend/app/api/v1/routes.py#L1-L200)
- [dataset.py:1-200](file://backend/app/core/dataset.py#L1-L200)

## 通用端点总览

| 端点 | 方法 | 路径 | 主要职责 | 典型错误码 |
| --- | --- | --- | --- | --- |
| 健康检查 | GET | `/api/v1/health` | 返回应用名、版本与数据版本 | 无业务错误 |
| 元数据 | GET | `/api/v1/meta` | 返回单位表、工质清单、默认参数、排风罩/管件目录等 | 无业务错误 |
| 单位换算 | POST | `/api/v1/units/convert` | 按物理量维度做单位换算 | `UNIT_QUANTITY_UNKNOWN`、`UNIT_UNKNOWN` |
| 状态点 | POST | `/api/v1/state/point` | 按介质+两参求全部状态量 | `MEDIUM_UNKNOWN`、`PARAM_DUPLICATE`、`PARAM_COMBINATION_UNSUPPORTED`、`TWO_PHASE_AMBIGUOUS`、`STATE_UNSOLVABLE` |

所有响应均被 `_with_meta` 包裹，因此每个响应体都会包含一个 `versions` 对象：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `app` | string | 应用名 `"暖通热力参数查询"` |
| `data` | string | 工程数据版本号（来自 `version.json` 的 `data_version`） |
| `coolprop` | string | CoolProp 包版本号（优先走 `importlib.metadata`，回退到导入模块） |
| `python` | string | Python 运行时版本 |

**章节来源**
- [routes.py:15-200](file://backend/app/api/v1/routes.py#L15-L200)
- [metadata.py:74-86](file://backend/app/core/metadata.py#L74-L86)
- [coolprop_rt.py:60-84](file://backend/app/core/coolprop_rt.py#L60-L84)

## 健康检查 GET /health

### 语义

`GET /api/v1/health` 是一个极简的健康探针（health probe）。它不调用任何可能失败的计算逻辑，只读取静态应用名与动态版本信息，用于容器编排平台或部署巡检任务判断服务是否存活、以及当前部署的镜像与数据版本是什么。

返回体由 `metadata.health()` 生成，其内部先调 `metadata.versions()`，后者再分别取：

- `APP_VERSION`（常量 `"2.1.0"`），
- `dataset.data_version()`（从 `core/data/version.json` 读取 `data_version`），
- `coolprop_rt.version()`（读包元数据，不触发 `CoolProp` 导入），
- `platform.python_version()`。

### Request Schema

本端点无请求体，仅需一个 `GET` 请求。

### Response Schema

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `status` | string | 是 | 固定为 `"ok"` |
| `app` | string | 是 | 应用名 `"暖通热力参数查询"` |
| `versions` | object | 是 | 见上一节的四键对象 |

### 典型请求与响应

请求示例：

```
GET /api/v1/health
```

期望响应（值随部署变化）：

```json
{
  "status": "ok",
  "app": "暖通热力参数查询",
  "versions": {
    "app": "2.1.0",
    "data": "<数据版本号>",
    "coolprop": "<CoolProp 版本>",
    "python": "<Python 版本>"
  }
}
```

### 部署巡检中的用法

- **存活探测（liveness probe）**：周期轮询 `/api/v1/health`，HTTP 200 且 `status == "ok"` 表示进程仍在运行。
- **就绪探测（readiness probe）**：除存活外，可额外要求 `versions.data` 非空，以确认工程数据已加载成功。
- **变更审计**：巡检脚本记录每次调用的 `versions.app` 与 `versions.data`，发现差异时触发告警或二次校验。

### 错误场景

- 该端点本身不会因业务原因抛错；但若 `version.json` 缺少 `data_version` 字段，`dataset.data_version()` 会抛出 `DATA_VERSION_MISSING`（`code = "DATA_VERSION_MISSING"`，`detail` 中含缺失字段名），此时探针将返回 HTTP 422，运维需据此恢复数据文件。

**章节来源**
- [routes.py:22-24](file://backend/app/api/v1/routes.py#L22-L24)
- [metadata.py:11-14](file://backend/app/core/metadata.py#L11-L14)
- [metadata.py:74-86](file://backend/app/core/metadata.py#L74-L86)
- [dataset.py:55-72](file://backend/app/core/dataset.py#L55-L72)
- [test_api.py:20-28](file://backend/tests/test_api.py#L20-L28)

## 元数据 GET /meta

### 语义

`GET /api/v1/meta` 是前端「唯一来源的单位换算表、工质清单、规格系列、默认参数、排风罩目录与风管管件目录」。前端启动时应立即调用一次并缓存，后续所有下拉框、枚举校验都以此为准，从而避免前端硬编码这些字典导致的版本漂移。

`meta()` 函数返回一个字典，顶层键及其语义如下：

| 顶层键 | 含义 |
| --- | --- |
| `app` | `{"name": "暖通热力参数查询", "version": "2.1.0"}` |
| `versions` | 同 `/health` 的版本四件套 |
| `units` | 按物理量分组，供单位选择器展示 |
| `fluids` | 制冷剂清单（含可选的临界参数） |
| `reference_states` | 制冷剂焓熵基准集合 |
| `media` | 支持的介质与各自允许的参数对 |
| `duct` | 风管材料、断面形状、取值模式、压力等级、圆管直径、矩形边长、壁厚说明 |
| `pipes` | 水管材料与规格系列、用途枚举 |
| `recommended_velocity` | 推荐流速区间 |
| `exhaust_hoods` | 08K106 排气罩目录 |
| `duct_fittings` | 《通风工程》附录5 风道管件目录 |
| `defaults` | 系统级默认参数 |
| `sources` | 各物性库数据来源说明 |

### `units` 字段结构

`units` 是以物理量短键为键的嵌套字典。构造过程遍历 `dataset.unit_conversions()`，只保留 `QUANTITY_LABELS` 中登记的物理量，并补齐 `label`、`default`、`units` 三个字段。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `quantity` | string | 物理量短键（如 `pressure`、`flow_volume`、`thermal_conductivity`） |
| `label` | string | 中文标签（如 `压力`、`体积流量`、`导热系数`） |
| `default` | string \| null | 该物理量的默认单位（取自 `DEFAULT_UNITS`，无默认则 `null`） |
| `units` | array | 该物理量支持的单位明细 |

`units.units[]` 每项为：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `unit` | string | 单位符号（换算键，如 `kPa`、`m3/h`） |
| `symbol` | string | 显示符号 |
| `scale` | number | 乘到 SI 值的缩放系数 |
| `offset` | number | 偏移量（处理 ℃ ↔ K 这类非线性换算） |
| `note` | string | 附注 |

换算由 `metadata.convert()` 实现：先把源单位乘以 `scale` 加 `offset` 得到 SI 值，再除以目标单位的 `scale` 并减去其 `offset`。因此 `offset` 只在涉及温度偏移的物理量上生效（如 `temperature`、`temperature_difference` 使用 `C` 时 offset 为 `273.15` 量级）。

### `refrigerants`（实际返回键 `fluids`）结构

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `fluid` | string | 是 | 工质编号，如 `R410A` |
| `name` | string | 是 | 中文名 |
| `family` | string | 是 | 所属家族 |
| `t_critical_k` | number \| 缺失 | 条件 | 临界温度（预热完成后可用） |
| `p_critical_pa` | number \| 缺失 | 条件 | 临界压力 |
| `t_min_k` | number \| 缺失 | 条件 | 最低适用温度 |
| `t_triple_k` | number \| 缺失 | 条件 | 三相点温度 |
| `ptriple_pa` | number \| 缺失 | 条件 | 三相点压力 |
| `molar_mass_kgmol` | number \| 缺失 | 条件 | 摩尔质量 |

冷启动时 `coolprop_rt.ready()` 返回 `false`，因此 `fluids` 中不含物性库字段，避免首屏阻塞 CoolProp 导入；首次访问状态点或预热线程完成后才会补全。单个工质的临界参数若不可获取（例如未知工质），会以空 `{}` 跳过而非阻断整个列表。

### `duct_specs`（实际返回键 `pipes.series`）结构

规范类水管规格聚合于 `pipes.series`，外层还有 `pipes.materials` 与 `pipes.usage`：

| 外层键 | 类型 | 说明 |
| --- | --- | --- |
| `pipes.materials` | string[] | 材质名数组，如 `焊接钢管` |
| `pipes.series` | dict[string → array] | 按材质归组的规格列表 |
| `pipes.usage` | array[object] | 用途枚举：`chilled` 冷冻水、`cooled` 冷却水、`hot` 热水 |

`series[材质][i]` 的条目结构：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `label` | string | 公称口径标签，如 `DN65` |
| `dn` | string | DN 编号 |
| `id_mm` | number | 内径（mm） |
| `od_mm` | number | 外径（mm） |
| `wall_mm` | number | 壁厚（mm） |

`recommended_velocity` 每一项含 `category`、`label`、`min_mps`、`max_mps`。

### `default_params`（实际返回键 `defaults`）结构

| 键 | 类型 | 默认值 | 含义 |
| --- | --- | --- | --- |
| `p_atm_pa` | float | 101325.0 | 标准大气压（Pa） |
| `duct_roughness_mm` | float | 0.15 | 风管当量粗糙度（mm） |
| `duct_air_t_c` | float | 20.0 | 默认干空气温度（℃） |
| `duct_air_t_k` | float | 293.15 | 同上开尔文 |
| `pipe_roughness_mm` | float | 0.2 | 水管粗糙度（mm） |
| `fan_efficiency` | float | 0.70 | 风机效率 |
| `pump_efficiency` | float | 0.70 | 水泵效率 |
| `motor_margin_small` | float | 1.15 | 小电机裕量 |
| `motor_margin_large` | float | 1.30 | 大电机裕量 |
| `anticondensation_margin_k` | float | 0.5 | 防凝露裕量（K） |
| `rt_us_kw` | float | 3.517 | 1 RT 折算 kW |

### `exhaust_hoods`（08K106 排气罩目录）结构

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `hood_id` | string | 08K106 排气罩编号，下游 `LocalResistanceRequest.hood_id` 的取值来源 |
| `category` | string | 类别 |
| `name` | string | 名称 |
| `spec` | string | 规格 |
| `basis` | string | 基准项 |
| `v_basis_min_mps` | number \| null | 推荐风速下限（m/s） |
| `v_basis_max_mps` | number \| null | 推荐风速上限（m/s） |
| `page` | string | 页码 |
| `note` | string | 备注 |

### `duct_fittings`（《通风工程》附录5 风道管件目录）结构

该目录是**下游 `LocalResistanceRequest.fitting_id` 的权威来源**——请求中填入的 `fitting_id` 必须出现在该目录中，否则数据层校验会直接报错。

顶层每个条目代表 `(fitting_id, spec)` 这一组：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `fitting_id` | string | 管件编号，必须属 67 项预定义集合 |
| `category` | string | 分类 |
| `name` | string | 名称 |
| `spec` | string \| null | 规格串；无规格时 `null` |
| `basis` | string | 基准 |
| `page` | string | 页码 |
| `note` | string | 注释 |
| `params` | array | 参数轴数组 |
| `zeta` | number \| null | 直列值局部阻力系数（曲线图条目为空） |
| `entries` | array | 参数化行（ζ 非空时才存在） |

`params[axis]`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `name` | string | 参数名，如 `h_d0` |
| `values` | array[number \| string] | 升序去重后的取值；数值在前，∞/范围等标签串在后 |

`entries[i]`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `params` | object | 该行的参数键值映射，如 `{"h_d0": 0.5}` |
| `zeta` | number | 该行对应的局部阻力系数 |

注意：同一组内的参数轴顺序必须一致（校验阶段断言），且重复的参数组合会被拒绝。仅 `elbow_round_square_curve` 一项允许 `zeta` 为空（纯查曲线图条目）。

### `media`（介质与参数对目录）

由 `state.media_catalog()` 生成，形如：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `medium` | string | 介质短键 |
| `label` | string | 中文标签 |
| `pairs` | array[array[string]] | 允许的独立参数对 |

各介质的 `pairs` 集合决定了哪些 `pair` 能通过校验：

- `moist_air`：`[t, tw], [t, tdp], [t, rh], [t, w], [t, h], [t, pv], [tw, tdp], [tw, rh], [tw, w], [tw, h], [tw, pv], [tdp, rh], [tdp, h], [rh, w], [rh, h], [rh, pv], [w, h], [h, pv]`
- `air`：`[p, t], [p, h], [p, s]`（不提供 `t+h`/`t+s`，因为干空气近理想气体，这两个几乎只随温度变化）
- `refrigerant`：`[p,t], [p,h], [p,s], [p,x], [t,x], [t,h], [t,s]`
- `water`：`[p,t], [p,h]`
- `steam`：`[p,t], [p,h], [p,x], [t,x]`

### 典型请求与响应

请求示例（省略 URL 前缀）：

```
GET /api/v1/meta
```

响应示意（节选关键结构）：

```json
{
  "app": {"name": "暖通热力参数查询", "version": "2.1.0"},
  "versions": {...},
  "units": {
    "pressure": {
      "quantity": "pressure",
      "label": "压力",
      "default": "kPa",
      "units": [
        {"unit": "Pa", "symbol": "Pa", "scale": 1.0, "offset": 0, "note": ""},
        {"unit": "kPa", "symbol": "kPa", "scale": 1e-3, "offset": 0, "note": ""}
      ]
    },
    "temperature": {
      "quantity": "temperature",
      "label": "温度",
      "default": "C",
      "units": [...]
    }
  },
  "fluids": [
    {"fluid": "R410A", "name": "R410A", "family": "HFC"}
  ],
  "reference_states": [{"name": "IIR", "description": "IIR：0 ℃ 饱和液 h = 200 kJ/kg、s = 1 kJ/(kg·K)"}],
  "media": [
    {"medium": "moist_air", "label": "湿空气", "pairs": [["t","tw"],["t","tdp"], ...]},
    {"medium": "air", "label": "干空气", "pairs": [["p","t"],["p","h"],["p","s"]]},
    {"medium": "refrigerant", "label": "制冷剂", "pairs": [["p","t"],["p","h"],["p","s"],["p","x"],["t","x"],["t","h"],["t","s"]]},
    {"medium": "water", "label": "水", "pairs": [["p","t"],["p","h"]]},
    {"medium": "steam", "label": "水蒸气", "pairs": [["p","t"],["p","h"],["p","x"],["t","x"]]}
  ],
  "duct": {
    "materials": ["镀锌钢板"],
    "shapes": [{"shape": "round", "label": "圆形"}, {"shape": "rect", "label": "矩形"}],
    "snap_modes": [{"mode": "up"}, {"mode": "down"}, {"mode": "nearest"}],
    "pressure_classes": [{"key": "low"}, {"key": "medium"}, {"key": "high"}],
    "round_diameters_mm": [...],
    "rect_sides_mm": [...],
    "wall_thickness_note": "..."
  },
  "pipes": {
    "materials": ["焊接钢管"],
    "series": {"焊接钢管": [{"label":"DN65","dn":"65","id_mm":..., "od_mm":...}]},
    "usage": [{"key":"chilled"},{"key":"cooled"},{"key":"hot"}]
  },
  "recommended_velocity": [...],
  "exhaust_hoods": [...],
  "duct_fittings": [...],
  "defaults": {"p_atm_pa":101325.0, "duct_roughness_mm":0.15, ...},
  "sources": [
    "制冷剂：CoolProp 8.1.0（REFPROP/ASHRAE 数据源）",
    "水 / 水蒸气：IAPWS-IF97",
    "湿空气：ASHRAE Fundamentals 模型 + Hyland-Wexler",
    "干空气：CoolProp Air（Lemmon 状态方程 + Lemmon & Jacobsen 输运关联式）",
    "风管 / 水管：Darcy-Weisbach + Colebrook-White"
  ]
}
```

测试用例验证了：`len(fluids) == 10`、`"pressure" in units`、`units["pressure"]["units"]` 非空、`duct.round_diameters_mm` 存在、`defaults.p_atm_pa == 101325`、`media` 中存在 `medium == "air"`，以及 `dynamic_viscosity`、`kinematic_viscosity`、`thermal_conductivity` 三项也有单位表。

**章节来源**
- [routes.py:26-28](file://backend/app/api/v1/routes.py#L26-L28)
- [metadata.py:88-124](file://backend/app/core/metadata.py#L88-L124)
- [metadata.py:126-247](file://backend/app/core/metadata.py#L126-L247)
- [dataset.py:150-381](file://backend/app/core/dataset.py#L150-L381)
- [state.py:14-30](file://backend/app/core/state.py#L14-L30)
- [test_api.py:30-39](file://backend/tests/test_api.py#L30-L39)

## 单位换算 POST /units/convert

### 语义

`POST /api/v1/units/convert` 是**前端唯一的单位换算来源**。所有换算（含状态点内部所需的温度换算）统一走这条路径，保证单位表与换算逻辑只有一处真相。

请求体使用 Pydantic 模型 `UnitConvertRequest`，校验后立即转交给 `metadata.convert()` 做换算。

### Request Schema

| 字段 | 类型 | 必填 | 取值约束 | 说明 |
| --- | --- | --- | --- | --- |
| `value` | number(float) | 是 | 任意实数 | 待换算的数值 |
| `quantity` | string | 是 | 必须在 `META.units` 的键集合内 | 物理量短键 |
| `from_unit` | string | 是 | 必须出现在对应 `quantity` 的 `units[].unit` 中 | 源单位符号 |
| `to_unit` | string | 是 | 必须出现在对应 `quantity` 的 `units[].unit` 中 | 目标单位符号 |

可用物理量短键由 `QUANTITY_LABELS` 与 CSV 中出现的 `quantity` 共同决定，包括：`pressure`、`temperature`、`temperature_difference`、`energy_specific`、`entropy_specific`、`percent`、`fraction`、`power`、`flow_volume`、`velocity`、`length`、`mass_flow`、`humidity_ratio`、`resistance_per_length`、`volume`、`area`、`density`、`dynamic_viscosity`、`kinematic_viscosity`、`thermal_conductivity`。

### Response Schema

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `value` | number(float) | 是 | 换算结果 |
| `quantity` | string | 是 | 回显原物理量 |
| `from_unit` | string | 是 | 回显源单位 |
| `to_unit` | string | 是 | 回显目标单位 |
| `versions` | object | 是 | 版本四件套（由 `_with_meta` 追加） |

### 换算算法要点

`metadata.convert()` 的逻辑为：

1. 查出 `units` 表，若 `quantity` 不在其中 → `UNIT_QUANTITY_UNKNOWN`，并附带 `allowed` 列表；
2. 将 `from_unit`/`to_unit` 在 `units[].unit` 中索引查找，任一缺失 → `UNIT_UNKNOWN`，并附带 `allowed` 列表；
3. `si = value * src.scale + src.offset`；
4. `result = (si - dst.offset) / dst.scale`。

### 典型换算用例

| 序号 | quantity | from_unit | to_unit | value | 预期 value |
| --- | --- | --- | --- | --- | --- |
| 1 | `power` | `RT` | `kW` | 1.0 | ≈ 3.51685 |
| 2 | `dynamic_viscosity` | `cP` | `Pa*s` | 1.0 | 0.001 |
| 3 | `dynamic_viscosity` | `uPa*s` | `Pa*s` | 1.0 | 0.000001 |
| 4 | `kinematic_viscosity` | `m2/h` | `mm2/s` | 1.0 | 1e6/3600 |
| 5 | `thermal_conductivity` | `kcal/(h*m*C)` | `W/(m*K)` | 1.0 | 1.163 |

> 说明：需求中提到 m³/h → m³/s、℃ → K、kPa → Pa 等用例，均属于上述物理量集合（`flow_volume`、`temperature`、`pressure`）的范围换算，可直接使用相同的字段语义调用；其中温度类换算的精度受 `offset` 影响。

测试用例还验证了功率、运动粘度、动力粘度的换算精度误差在可接受范围内。

### 错误场景

| 场景 | 错误码 | 表现 |
| --- | --- | --- |
| `quantity` 未登记 | `UNIT_QUANTITY_UNKNOWN` | message 含 `"未知物理量：..."`，detail 带 `allowed` 列表 |
| `from_unit` 不在该物理量下 | `UNIT_UNKNOWN` | message 含 `"不支持单位：..."` 与单位符号，detail 带 `allowed` |
| `to_unit` 不在该物理量下 | `UNIT_UNKNOWN` | 同上 |
| 数值非法（如非数字） | 422 | Pydantic 校验失败，`code` 为 FastAPI 的校验错误码 |

**章节来源**
- [routes.py:30-35](file://backend/app/api/v1/routes.py#L30-L35)
- [schemas.py:14-19](file://backend/app/api/v1/schemas.py#L14-L19)
- [metadata.py:88-124](file://backend/app/core/metadata.py#L88-L124)
- [test_api.py:41-57](file://backend/tests/test_api.py#L41-L57)

## 状态点 POST /state/point

### 语义

`POST /api/v1/state/point` 是**通用状态点计算（FR-101）的统一入口**，支持五种介质：湿空气、干空气、制冷剂、水、水蒸气。其工作方式是把 SI 单位下的两个独立参数交由介质专用子函数求解，并把结果一并返回完整状态。

请求体为 `StatePointRequest`。`values` 中的值一律采用 SI 单位：温度 K、压力 Pa、比焓 J/kg、比熵 J/(kg·K)、含湿量 kg/kg、相对湿度 %、干度无量纲。这是 API-02 的硬性约定——**温度必须传入开尔文**，否则会算出完全错误的结果。

### Request Schema

| 字段 | 类型 | 必填 | 默认值 | 取值约束 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `medium` | string(enum) | 是 | — | `moist_air` / `air` / `refrigerant` / `water` / `steam` | 介质 |
| `pair` | tuple[string, string] | 是 | — | 必须是该介质 `media[].pairs` 中的一对 | 两个独立参数短键 |
| `values` | object | 是 | — | 键必须匹配 `pair` 的两个短键 | 参数值（SI） |
| `fluid` | string \| null | 条件 | `null` | 仅在 `medium=refrigerant` 时有效 | 工质编号，必须出现在 `META.fluids` |
| `reference` | string | 否 | `IIR` | `IIR` / `ASHRAE` / `NBP` / `DEFAULT` | 制冷剂焓熵基准 |
| `p_atm_pa` | float | 否 | 101325.0 | — | 湿空气/其他需要的大气压 |

### 关键约束

1. **`medium` 五值枚举**：`moist_air`、`air`、`refrigerant`、`water`、`steam`。非法值抛出 `MEDIUM_UNKNOWN`，detail 带 `allowed`。
2. **`pair` 必须独立**：`state_point` 会要求两个键不同（`PARAM_DUPLICATE`）；随后分派到 `MEDIA[medium].pairs` 校验组合合法性。
3. **湿空气的温度参数**：`t`、`tw`、`tdp` 在传给 `moist_air.state_point()` 前会减 273.15 转换为摄氏度，因此**输入仍必须是开尔文**。
4. **`p_atm_pa` 的作用域**：它只在 `medium=moist_air` 时真正传递给湿空气计算（作为 `p_pa`），其余介质忽略。
5. **`fluid` 的作用域**：只有在 `medium=refrigerant` 时才传下去，且必须已在 `META.fluids` 中出现，否则报 `FLUID_UNKNOWN`（detail 带 `allowed` 列表）。
6. **`reference` 的作用域**：制冷剂状态下，它控制比焓/比熵的零点基准；其他介质忽略。

### 制冷剂 `reference` 的影响

`reference` 决定比焓 h 与比熵 s 的参考零点。`refrigerant._shift()` 会返回相对 IIR 基准的偏移 `(Δh, Δs)`，并在输出中以 `reference.name` 与 `reference.description` 回显。可用的基准有四个：

| reference | 描述 |
| --- | --- |
| `IIR` | 0 ℃ 饱和液 h = 200 kJ/kg、s = 1 kJ/(kg·K) |
| `ASHRAE` | -40 ℃ 饱和液 h = 0、s = 0 |
| `NBP` | 正常沸点饱和液 h = 0、s = 0 |
| `DEFAULT` | 物性库默认基准（CoolProp 内置） |

若传入未知值，抛出 `REFERENCE_UNKNOWN`，detail 带 `allowed`。切换基准时，h 与 s 整体平移而其它物性不变，因此同一状态在不同 `reference` 下得到的 h 不同但相位、温度、密度一致。

### 典型请求体示例

**（1）湿空气两参（t, rh）→ 全部状态量**

```json
{
  "medium": "moist_air",
  "pair": ["t", "rh"],
  "values": {"t": 293.15, "rh": 50},
  "p_atm_pa": 101325.0
}
```

验证点：`w_kgkg ≈ 0.0072617`、`t_k == 293.15`、响应携带 `versions`。

**（2）R410A 饱和/过热状态（p, t）**

```json
{
  "medium": "refrigerant",
  "fluid": "R410A",
  "pair": ["p", "t"],
  "values": {"p": 800000, "t": 278.15},
  "reference": "IIR"
}
```

验证点：`medium == "refrigerant"`、`phase` 非空、`h_jkg > 0`。注意：若 p、t 同时落在泡点与露点之间（两相区），会返回 `TWO_PHASE_AMBIGUOUS`，建议改用 `p+x` 或 `p+h`。

**（3）水的状态点（p, t）**

```json
{
  "medium": "water",
  "pair": ["p", "t"],
  "values": {"p": 101325, "t": 293.15}
}
```

**（4）水蒸气（p, t）**

```json
{
  "medium": "steam",
  "pair": ["p", "t"],
  "values": {"p": 1000000, "t": 473.15}
}
```

验证点：`h_jkg > 2.7e6`。

**（5）干空气（p, h）**

```json
{
  "medium": "air",
  "pair": ["p", "h"],
  "values": {"p": 101325, "h": 20117.76}
}
```

验证点：`t_k ≈ 293.15`、`rho_kgm3 ≈ 1.204`、`pr` 在 0.70~0.72 之间、`reference.name` 以 `"0 ℃"` 开头、`source` 存在。

### 响应 Schema（通用）

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `medium` | string | 是 | 介质 |
| `p_pa` | number | 按介质 | 绝对压力（Pa） |
| `t_k` | number | 按介质 | 温度（K） |
| `h_jkg` | number | 按介质 | 比焓（J/kg） |
| `s_jkgk` | number | 按介质 | 比熵（J/(kg·K)） |
| `v_m3kg` | number | 按介质 | 比容（m³/kg） |
| `rho_kgm3` | number | 按介质 | 密度（kg/m³） |
| `cp_jkgk` | number | 制冷剂/干空气 | 定压比热容 |
| `x` | number | 两相/水蒸气 | 干度 |
| `phase` | string | 按介质 | 相位名称（过冷液、过热汽、超临界气体、超临界液体、两相、临界点） |
| `fluid` | string | 制冷剂 | 工质编号 |
| `fluid_name` | string | 制冷剂 | 工质中文名 |
| `reference` | object | 制冷剂 | `{"name": "...", "description": "..."}` |
| `warnings` | array | 近临界时 | 接近临界时的警告 |
| `source` | string | 有 | 数据来源字符串 |
| `versions` | object | 是 | 版本四件套 |

### 错误场景速查

| 场景 | 错误码 | 消息要点 |
| --- | --- | --- |
| `medium` 非法 | `MEDIUM_UNKNOWN` | `"未知介质：..."`，detail 带 `allowed` |
| `pair` 两项相同 | `PARAM_DUPLICATE` | `"请选择两个不同的状态参数"` |
| 参数对不在允许集合 | `PARAM_COMBINATION_UNSUPPORTED` | `"不支持参数对 X+Y"`，detail 带 `allowed` |
| 干空气用 `t+h` 或 `t+s` | `PARAM_REDUNDANT` | `"与 组合不能确定干空气压力"`，detail 带 `pair` 与 `allowed` |
| 制冷剂 `fluid` 未注册 | `FLUID_UNKNOWN` | `"不支持的工质：..."`，detail 带 `allowed` |
| `reference` 非法 | `REFERENCE_UNKNOWN` | `"未知焓基准：..."`，detail 带 `allowed` |
| p、t 落入两相区 | `TWO_PHASE_AMBIGUOUS` | `"该压力与温度落在两相区……请改用“压力 + 干度”或“压力 + 比焓”组合"`，detail 带 `p_pa`、`t_k`、`p_bubble_pa`、`p_dew_pa` |
| 状态无法求解 | `STATE_UNSOLVABLE` | `"该参数组合在工质适用域内无解"`，detail 带原始错误 |
| 传入温度未转为 K（误用 ℃） | 无专属错误码，结果为荒谬值 | 如 20 ℃ 写成 `20` 而不是 `293.15`，状态点求解可能进入不适用区域 |

### 分派流程图

```mermaid
flowchart TD
    Start(["进入 state_point"]) --> CheckMedium{"medium 是否在 MEDIA 中"}
    CheckMedium -->|否| ErrMedium["抛出 MEDIUM_UNKNOWN"]
    CheckMedium -->|是| Branch{"按 medium 分派"}

    Branch -->|moist_air| MaConv["t/tw/tdp 值 -273.15 转℃"]
    MaConv --> MaCall["moist_air.state_point(pair, a, b, p_pa=p_atm_pa)"]
    MaCall --> RetMa(["返回湿空气结果"])

    Branch -->|air| AirCall["_air_state(pair, values)"]
    AirCall -->|p+t| DaPt["dry_air.state_pt"]
    AirCall -->|p+h| DaPh["dry_air.state_ph"]
    AirCall -->|p+s| DaPs["dry_air.state_ps"]
    AirCall -->|t+h 或 t+s| ErrRedundant["抛出 PARAM_REDUNDANT"]
    AirCall --> RetAir(["返回干空气结果"])

    Branch -->|refrigerant| RefCall["_refrigerant_state(fluid, pair, values, reference)"]
    RefCall -->|p+x 或 t+x| TwoPhase["refrigerant.two_phase(x, ...)"]
    RefCall -->|p+t| PTPhase{"p,t 是否落在两相区"}
    PTPhase -->|是| ErrAmbig["抛出 TWO_PHASE_AMBIGUOUS"]
    PTPhase -->|否| PropsCall["CoolProp.PropsSI 求 v/h/s/cp/phase"]
    PropsCall --> RetRef(["返回制冷剂结果"])

    Branch -->|water| WaterCall["_water_state"]
    WaterCall -->|p+t| SteamPt["steam.state_pt"]
    WaterCall -->|p+h| SteamPh["steam.state_ph"]
    WaterCall -->|t+x| SteamTx1["steam.state_tx(t,x)"]
    WaterCall -->|p+x| SteamTx2["steam.tsat(p) -> steam.state_tx"]
    WaterCall --> RetWater(["返回水/水蒸气结果"])
```

**图示来源**
- [state.py:1-200](file://backend/app/core/state.py#L1-L200)
- [state.py:200-215](file://backend/app/core/state.py#L200-L215)
- [refrigerant.py:41-80](file://backend/app/core/refrigerant.py#L41-L80)

**章节来源**
- [routes.py:37-44](file://backend/app/api/v1/routes.py#L37-L44)
- [schemas.py:21-29](file://backend/app/api/v1/schemas.py#L21-L29)
- [state.py:1-200](file://backend/app/core/state.py#L1-L200)
- [state.py:200-215](file://backend/app/core/state.py#L200-L215)
- [refrigerant.py:1-80](file://backend/app/core/refrigerant.py#L1-L80)
- [moist_air.py:1-80](file://backend/app/core/moist_air.py#L1-L80)
- [errors.py:1-28](file://backend/app/core/errors.py#L1-L28)
- [test_api.py:59-120](file://backend/tests/test_api.py#L59-L120)

## 依赖关系分析

```mermaid
classDiagram
    class UnitConvertRequest {
        +float value
        +string quantity
        +string from_unit
        +string to_unit
    }

    class StatePointRequest {
        +string medium
        +tuple pair
        +dict values
        +string fluid
        +string reference
        +float p_atm_pa
    }

    class MetadataCore {
        +health() dict
        +meta() dict
        +convert(value,quantity,from,to) float
        +versions() dict
        +units() dict
    }

    class StateCore {
        +state_point(medium,pair,values,p_atm_pa,fluid,reference) dict
        +media_catalog() list
    }

    class MoistAirCore {
        +state_point(pair,a,b,p_pa) dict
    }

    class RefrigerantCore {
        +fluids() tuple
        +fluid_info(fluid) dict
        +two_phase(...) dict
    }

    class CoolPropRT {
        +start() void
        +ready() bool
        +ensure() module
        +version() string
        CP module
    }

    class LocalResistanceRequest {
        +string fitting
        +string medium
        +string hood_id
        +string fitting_id
        +string fitting_spec
        +dict fitting_params
    }

    StateCore --> MoistAirCore : "调度"
    StateCore --> RefrigerantCore : "调度"
    StateCore --> CoolPropRT : "间接通过"
    MetadataCore --> CoolPropRT : "延迟读取版本"
    MetadataCore --> RefrigerantCore : "取 fluids"
    LocalResistanceRequest ..|> StatePointRequest : "同源目录引用"
    StatePointRequest <.. LocalResistanceRequest : "媒体目录来源于 META"
```

**图示来源**
- [schemas.py:14-29](file://backend/app/api/v1/schemas.py#L14-L29)
- [schemas.py:114-160](file://backend/app/api/v1/schemas.py#L114-L160)
- [metadata.py:88-124](file://backend/app/core/metadata.py#L88-L124)
- [state.py:1-30](file://backend/app/core/state.py#L1-L30)
- [coolprop_rt.py:60-84](file://backend/app/core/coolprop_rt.py#L60-L84)

`LocalResistanceRequest.fitting_id` 与 `hood_id` 都通过字段描述文字指明取值来源：前者取自 `GET /meta` 的 `duct_fittings` 目录，后者取自 `GET /meta` 的 `exhaust_hoods` 目录。这是一个典型的**目录驱动下游**设计——上游的 `meta` 是事实源，下游的请求必须与之对齐。

**章节来源**
- [schemas.py:114-160](file://backend/app/api/v1/schemas.py#L114-L160)
- [dataset.py:240-330](file://backend/app/core/dataset.py#L240-L330)

## 性能考量

- **`/health` 与 `/meta` 都不应触发重量开销。** `meta()` 中有一个刻意的保护：只有 `coolprop_rt.ready()` 为真时才向 `fluids` 注入临界参数，避免首屏请求阻塞 CoolProp 导入。这符合 `coolprop_rt` 模块文档中「前置约束：`/meta`、`/health` 不得触发本模块加载」的要求。
- **CoolProp 延迟加载。** `coolprop_rt.version()` 优先走 `importlib.metadata` 读取包元数据，只有在回退路径才真正导入模块，从而让健康/元数据探针保持极快。
- **`/state/point` 按需加载。** 只有进入 `medium=refrigerant` 分支时才会调用 `_check_fluid` 与 CoolProp 物性函数；`water`/`steam` 走 IAPWS-IF97，不依赖 CoolProp。
- **CSV/JSON 数据经 `@lru_cache(maxsize=1)` 缓存。** `dataset.unit_conversions()`、`dataset.refrigerants()`、`dataset.duct_fittings()` 等都只解析一次，后续调用零 IO。
- **`/meta` 中 `fluids` 逐条尝试 `refrigerant.fluid_info`**，单个失败以空对象继续，不会因为某个工质缺失导致整个元数据失败。

**章节来源**
- [metadata.py:143-163](file://backend/app/core/metadata.py#L143-L163)
- [coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)
- [dataset.py:150-170](file://backend/app/core/dataset.py#L150-L170)

## 故障排查指南

| 现象 | 排查方向 | 相关位置 |
| --- | --- | --- |
| `/api/v1/health` 返回 422 | 检查 `core/data/version.json` 是否存在且含 `data_version` 字段 | `dataset.py:55-72` |
| `/api/v1/meta` 中 `fluids` 无临界参数 | 属正常行为（尚未预热）；等待预热线程或下次请求后重试 | `metadata.py:143-163` |
| 单位换算返回 `UNIT_QUANTITY_UNKNOWN` | 确认 `quantity` 存在于 `META.units` 的键集合；参考 `QUANTITY_LABELS` | `metadata.py:88-124` |
| 单位换算返回 `UNIT_UNKNOWN` | 核对 `from_unit`/`to_unit` 拼写与大小写是否与 `units[].unit` 完全一致 | `metadata.py:106-118` |
| 状态点返回 `MEDIUM_UNKNOWN` | 检查 `medium` 是否为五个合法值之一 | `state.py:200` |
| 状态点返回 `PARAM_REDUNDANT` | 干空气不要传 `t+h` 或 `t+s`，改用 `p+t` / `p+h` / `p+s` | `state.py:155-171` |
| 状态点返回 `PARAM_COMBINATION_UNSUPPORTED` | 查看 `META.media` 中该介质允许的 `pairs` 列表 | `state.py:30` |
| 状态点返回 `TWO_PHASE_AMBIGUOUS` | 把参数对改为 `p+x` 或 `p+h` | `state.py:80-115` |
| 制冷剂返回 `FLUID_UNKNOWN` | 核对 `fluid` 是否出现在 `META.fluids` | `refrigerant.py:41-55` |
| 制冷剂返回 `REFERENCE_UNKNOWN` | 检查 `reference` 是否为 `IIR`/`ASHRAE`/`NBP`/`DEFAULT` | `refrigerant.py:64-70` |
| 结果明显异常 | 确认 `values` 里的温度传入的是开尔文而非摄氏度 | `schemas.py:21-29` |
| 局部阻力报错 | 确认 `fitting_id` 在 `META.duct_fittings` 中，`hood_id` 在 `META.exhaust_hoods` 中 | `dataset.py:240-330` |

错误统一通过 `DomainError(code, message, detail)` 抛出，并由上层框架转换为 HTTP 422 响应体 `{"code": ..., "message": ..., "detail": ...}`。前端在 `api.js` 中将其包装为 `ApiError(status, payload)`，便于 UI 呈现。

**章节来源**
- [errors.py:1-28](file://backend/app/core/errors.py#L1-L28)
- [api.js:1-40](file://frontend/js/api.js#L1-L40)
- [state.py:140-200](file://backend/app/core/state.py#L140-L200)
- [refrigerant.py:41-70](file://backend/app/core/refrigerant.py#L41-L70)

## 小结

- `GET /api/v1/health` 是最轻的存活探针，返回 `status="ok"` 与四键 `versions`，适合 liveness/readiness 探测与变更审计。
- `GET /api/v1/meta` 是前端唯一的字典数据源，涵盖 `units`、`fluids`、`duct_specs`、`default_params`、`exhaust_hoods`、`duct_fittings`、`media`、`pipes`、`recommended_velocity` 等；下游（如 `LocalResistanceRequest.fitting_id`、`hood_id`）必须从这些目录取值，保证上下游枚举一致。
- `POST /api/v1/units/convert` 以 `value/quantity/from_unit/to_unit` 四字段完成基于 `scale`/`offset` 的单位换算，覆盖 20 余种物理量。
- `POST /api/v1/state/point` 以 `medium(5)/pair(values)/fluid/reference/p_atm_pa` 五要素统一接入五种介质，严格限定 `pair` 独立性、介质适配范围与温度单位（K），并通过 `reference` 控制制冷剂 h/s 基准。

**章节来源**
- [routes.py:1-200](file://backend/app/api/v1/routes.py#L1-L200)
- [schemas.py:1-200](file://backend/app/api/v1/schemas.py#L1-L200)
- [state.py:1-215](file://backend/app/core/state.py#L1-L215)
- [metadata.py:1-247](file://backend/app/core/metadata.py#L1-L247)