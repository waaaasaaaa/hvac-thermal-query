# 通用状态点分发（state.py）

<cite>
**本文档引用的文件**
- [backend/app/core/state.py](file://backend/app/core/state.py)
- [backend/app/core/moist_air.py](file://backend/app/core/moist_air.py)
- [backend/app/core/refrigerant.py](file://backend/app/core/refrigerant.py)
- [backend/app/core/steam.py](file://backend/app/core/steam.py)
- [backend/app/core/dry_air.py](file://backend/app/core/dry_air.py)
- [backend/app/core/errors.py](file://backend/app/core/errors.py)
- [backend/app/api/v1/schemas.py](file://backend/app/api/v1/schemas.py)
- [backend/app/api/v1/routes.py](file://backend/app/api/v1/routes.py)
</cite>

## 目录
1. [引言](#引言)
2. [模块定位与依赖结构](#模块定位与依赖结构)
3. [介质目录与参数对约定](#介质目录与参数对约定)
4. [统一入口 state_point 的完整签名](#统一入口-state_point-的完整签名)
5. [分支路由详解](#分支路由详解)
6. [常见 DomainError 触发条件](#常见-domainerror-触发条件)
7. [返回值结构与字段对照](#返回值结构与字段对照)
8. [典型 JSON 调用示例](#典型-json-调用示例)
9. [常见问题排查](#常见问题排查)
10. [小结](#小结)

## 引言

`backend/app/core/state.py` 是本项目「通用状态点」能力（FR-101）的统一分发层。它不直接实现热力学求解，而是做三件事：

- 用 `MEDIA` 字典集中声明 **湿空气、干空气、制冷剂、水、蒸汽** 五种介质各自允许的 **短键 + SI 单位** 组合；
- 将前端请求中的 `medium`、`pair`、`values`、`fluid`、`reference`、`p_atm_pa` 校验并分派到对应子模块；
- 返回结构化的状态点结果，使上游 API `/state/point` 只需一层包装即可对外暴露。

本章节兼顾概念讲解与实现细节：**初学者**可先理解“选定一种介质 → 选两个独立参数 → 得到全部状态属性”的流程；**专家读者**可重点关注两相区唯一性校验、焓熵基准偏移、近理想气体约束及错误码设计。

**本节不分析具体源文件，故不提供来源引用。**

## 模块定位与依赖结构

`state.py` 处于核心内核层，向上被 FastAPI 路由消费，向下依赖四种物性子模块和公共错误定义。

```mermaid
graph TB
    Routes["FastAPI 路由<br/>routes.py"] --> StatePoint["状态点分发层<br/>state.py"]
    StatePoint --> MediaCatalog["media_catalog()<br/>介质能力清单"]
    StatePoint --> AirState["_air_state()<br/>dry_air.py"]
    StatePoint --> MoistAir["moist_air.state_point()<br/>moist_air.py"]
    StatePoint --> RefState["_refrigerant_state()<br/>refrigerant.py"]
    StatePoint --> WaterState["_water_state()<br/>steam.py"]
    AirState --> DryAir["dry_air.py"]
    RefState --> CoolPropRT["coolprop_rt.py"]
    WaterState --> SteamModule["steam.py"]
    AllErrors["errors.py<br/>DomainError / require"] -.-> StatePoint
    AllErrors -.-> AirState
    AllErrors -.-> RefState
    AllErrors -.-> WaterState
```

**图表来源**
- [backend/app/core/state.py:1-20](file://backend/app/core/state.py#L1-L20)
- [backend/app/core/state.py:150-215](file://backend/app/core/state.py#L150-L215)
- [backend/app/api/v1/routes.py:1-15](file://backend/app/api/v1/routes.py#L1-L15)
- [backend/app/api/v1/routes.py:30-40](file://backend/app/api/v1/routes.py#L30-L40)

### 模块依赖关系说明

| 上层 | 下层 | 用途 |
| --- | --- | --- |
| `routes.py` | `state.state_point` | HTTP 层只做请求解析、调用、加元数据、序列化和错误映射 |
| `state.py` | `moist_air.py` | 湿空气按 ASHRAE 模型 + Hyland-Wexler 饱和式求解 |
| `state.py` | `dry_air.py` | 干空气近理想气体，由压力与温度/焓/熵之一确定 |
| `state.py` | `refrigerant.py` | 基于 CoolProp 的两相/单相状态求解与基准偏移 |
| `state.py` | `steam.py` | IAPWS-IF97 水与水蒸气区域方程 |
| `state.py`、`moist_air.py`、`refrigerant.py`、`steam.py` | `errors.py` | 统一抛出 `DomainError`，不向外抛裸异常 |

**本节来源**
- [backend/app/core/state.py:1-10](file://backend/app/core/state.py#L1-L10)
- [backend/app/api/v1/routes.py:30-40](file://backend/app/api/v1/routes.py#L30-L40)

## 介质目录与参数对约定

### MEDIA 字典结构

`MEDIA` 是全局常量字典，键为短代号，值为 `{"label": "中文名称", "pairs": [[...], ...]}`。每个 `pairs` 项是两个短键组成的列表，顺序在 `state_point` 中按输入顺序使用，但多数分支把参数对当作集合比较，因此 `["p","t"]` 与 `["t","p"]` 被视为同一组参数。

| 短代码 | 标签 | 允许参数对 | 物理含义 |
| --- | --- | --- | --- |
| `moist_air` | 湿空气 | t+tw、t+tdp、t+rh、t+w、t+h、t+pv、tw+tdp、tw+rh、tw+w、tw+h、tw+pv、tdp+rh、tdp+h、rh+w、rh+h、rh+pv、w+h、h+pv | 任意两个独立的湿空气强度量 |
| `air` | 干空气 | p+t、p+h、p+s | 近理想气体，压力必须参与定态 |
| `refrigerant` | 制冷剂 | p+t、p+h、p+s、p+x、t+x、t+h、t+s | 纯工质或混合工质的两相/单相区 |
| `water` | 水 | p+t、p+h | IAPWS-IF97 区域，不含干度 |
| `steam` | 水蒸气 | p+t、p+h、p+x、t+x | 含干度的两相扩展 |

### 短键与 SI 单位约定

`state_point` 的 docstring 明确定义了 `values` 的短键及 SI 单位：

| 短键 | 中文名 | SI 单位 | 说明 |
| --- | --- | --- | --- |
| `t` | 干球温度 | K | 传入时内部减去 273.15 转为 ℃ |
| `tw` | 湿球温度 | K | 传入时内部减去 273.15 转为 ℃ |
| `tdp` | 露点温度 | K | 传入时内部减去 273.15 转为 ℃ |
| `rh` | 相对湿度 | `%` | 例如 50 表示 50%，范围由下游校验 |
| `w` | 含湿量 | kg/kg | 质量比 |
| `h` | 比焓 | J/kg | 基准取决于介质 |
| `s` | 比熵 | J/(kg·K) | 基准取决于介质 |
| `pv` | 水蒸气分压力 | Pa | 负值或非正值会由下游报错 |
| `p` | 压力 | Pa | 绝对压力 |
| `x` | 干度 | 无因次 | 仅用于两相区 |

**注意**：湿空气的温度类短键（`t`/`tw`/`tdp`）虽然以 K 作为接口单位，但在进入 `moist_air` 模型前会被减去 273.15。这与 `moist_air` 内部统一用 ℃、外部输出同时给出 K 的策略一致。

**本节来源**
- [backend/app/core/state.py:10-20](file://backend/app/core/state.py#L10-L20)
- [backend/app/core/state.py:196-204](file://backend/app/core/state.py#L196-L204)
- [backend/app/core/moist_air.py:1-20](file://backend/app/core/moist_air.py#L1-L20)

## 统一入口 state_point 的完整签名

### 函数签名

```text
state_point(medium, pair, values, p_atm_pa=101325.0, fluid=None, reference="IIR") -> dict
```

| 参数 | 类型 | 默认值 | 含义 |
| --- | --- | --- | --- |
| `medium` | `str` | — | 必填。取值必须是 `MEDIA` 的键 |
| `pair` | `tuple[str, str]` | — | 两个短键 |
| `values` | `dict[str, float]` | — | 短键名 → 值的映射 |
| `p_atm_pa` | `float` | `101325.0` | 湿空气计算所用大气压 |
| `fluid` | `str \| None` | `None` | 制冷剂短代号；未提供时传给 `_refrigerant_state` 后由下游报 `FLUID_REQUIRED` |
| `reference` | `str` | `"IIR"` | 制冷剂参考基准；影响输出中的 `h_jkg`、`s_jkgk` |

### 控制流总览

```mermaid
flowchart TD
    Start(["调用 state_point"]) --> CheckMedium["校验 medium 是否在 MEDIA 中"]
    CheckMedium -->|否| ErrMedium["抛出 MEDIUM_UNKNOWN"]
    CheckMedium -->|是| IsMoist{"medium == moist_air?"}
    IsMoist -->|是| ConvertTemp["t/tw/tdp 从 K 减 273.15"]
    ConvertTemp --> MoistCall["调用 moist_air.state_point(pair,a,b,p_pa=p_atm_pa)"]
    MoistCall --> End1(["返回湿空气结果"])
    IsMoist -->|否| IsAir{"medium == air?"}
    IsAir -->|是| AirCall["_air_state(pair,values)"]
    AirCall --> End2(["返回干空气结果"])
    IsAir -->|否| IsRefr{"medium == refrigerant?"}
    IsRefr -->|是| RefCall["_refrigerant_state(fluid,pair,values,reference)"]
    RefCall --> End3(["返回制冷剂结果"])
    IsRefr -->|否| WaterCall["_water_state(medium,pair,values)"]
    WaterCall --> End4(["返回水或蒸汽结果"])
```

**图表来源**
- [backend/app/core/state.py:196-215](file://backend/app/core/state.py#L196-L215)

## 分支路由详解

### 1) 湿空气分支：`moist_air`

湿空气只做一个预处理：把 `pair[0]`、`pair[1]` 中属于 `t`/`tw`/`tdp` 的参数从 K 转换为 ℃，然后调用 `moist_air.state_point`。这意味着 **所有湿空气特有算法、反解温度、冗余参数集判定都集中在 `moist_air.py`**。

`state.py` 的职责是“把正确的温度数值送到正确的位置”，而 `moist_air` 承担：

- 参数独立性校验（包含 `t`/`tw`/`tdp`/`rh`/`w`/`h`/`pv` 之间的互斥组合）；
- 由 `h` 或另一参数求含湿量时的边界处理；
- 迭代求湿球温度、露点温度；
- 多解反查。

由于该分支把问题完全委托给 `moist_air.state_point`，`state.py` 中不出现 `two_point` 或 `reverse` 的直接调用语句——它们由 `moist_air.state_point` 内部按 `pair` 分派。

**本节来源**
- [backend/app/core/state.py:196-215](file://backend/app/core/state.py#L196-L215)
- [backend/app/core/moist_air.py:1-40](file://backend/app/core/moist_air.py#L1-L40)

### 2) 干空气分支：`_air_state`

`_air_state` 按参数对的精确集合进行匹配，只接受：

- `{p,t}` → `dry_air.state_pt`
- `{p,h}` → `dry_air.state_ph`
- `{p,s}` → `dry_air.state_ps`

#### 为什么拒绝 `{t,h}` 与 `{t,s}`

当参数对是 `t+h` 或 `t+s` 时，函数主动抛出 `PARAM_REDUNDANT`，而不是调用 `dry_air`。原因是干空气接近理想气体：

- 比焓近似只随温度变化；
- 比熵除温度外对压力呈弱依赖；
- 给定温度后，比焓几乎不能反推出压力；
- 误差量级上，比焓相差约 1 kJ/kg 才对应约 0.4 MPa 的压力差，导致反解病态。

因此 `MEDIA["air"]["pairs"]` 只提供带 `p` 的组合，`_air_state` 在分支中再次兜底拒绝其余组合，并在 `PARAM_REDUNDANT` 中附带 `{pair, allowed}`，便于前端提示“应该改用哪三种组合”。

**本节来源**
- [backend/app/core/state.py:171-194](file://backend/app/core/state.py#L171-L194)
- [backend/app/core/state.py:10-20](file://backend/app/core/state.py#L10-L20)

### 3) 制冷剂分支：`_refrigerant_state`

这是整个分发层中最复杂的分支，分为三类处理：

#### 3.1 前置校验

1. `require(fluid, "FLUID_REQUIRED", ...)`：空工质时抛 `FLUID_REQUIRED`。
2. `refrigerant._check_fluid(fluid)`：不在可用清单中抛 `FLUID_UNKNOWN`，`detail.allowed` 列出合法工质。
3. `require(k1 != k2, "PARAM_DUPLICATE", ...)`：两个短键必须不同。
4. 合法性检查：`{k1,k2}` 必须等于某个 `MEDIA["refrigerant"]["pairs"]`，否则抛 `PARAM_COMBINATION_UNSUPPORTED`，并在 `allowed` 中列出七种支持组合。

#### 3.2 基准偏移

```text
dh, ds = refrigerant._shift(fluid, reference)
```

`_shift` 相对 IIR 基准计算 `(Δh, Δs)`，并用线程锁 + 缓存避免反复调库。若 `reference == "IIR"` 直接返回零偏移；否则切换到目标基准与 IIR 在同一温度压力下采样 `H`、`S`，计算差值并写入 `_shift_cache`。

由此产生两个效果：

- **两相区走 `refrigerant.two_phase`**，结果本身已按指定基准计算；
- **单相与通用分支**在读取 `H`、`S` 后再执行 `+ dh`、`+ ds`，实现“CoolProp 基准平移”。

#### 3.3 两相区唯一性：`p+x` 或 `t+x`

若短键集合 ⊆ `{p,x}` 或 ⊆ `{t,x}`：

- 根据是否存在 `p`、`t` 构造 `p_pa`、`t_k`；
- 调用 `refrigerant.two_phase(fluid, x=x, reference, **kw)`；
- 固定设置 `medium="refrigerant"`、`phase="两相"`、`fluid_name` 后返回。

这个分支避免了在已知干度情况下再次求解，且保持两相结果与单相交替的一致性。

#### 3.4 关键分支：`p+t` 的唯一性校验

`p+t` 在混合物泡、露点之间时不是唯一状态；纯工质落在饱和线上同样如此。实现流程为：

1. 计算该温度下泡点压力 `pb` 与露点压力 `pd`；
2. 若输入压力落在 `[min(pb,pd), max(pb,pd)]` 内（容差 1e-6），抛出 `TWO_PHASE_AMBIGUOUS`，提示改用 `p+x` 或 `p+h`；
3. 再通过 `CP.PhaseSI` 二次确认；
4. 若阶段名为“两相”，再次抛 `TWO_PHASE_AMBIGUOUS`；
5. 否则按过热/过冷/超临界计算密度、比容、比焓（`+ dh`）、比熵（`+ ds`）、定压比热、警告信息。

**这是两相区歧义的核心保护：** 如果绕过这一步，相同 `(p,t)` 可能指向泡点、露点或中间任意干度，结果不可用。

#### 3.5 通用路径：`(h,s)、(p,h)、(p,s) 等

映射表把短键转成 CoolProp 大写字母：

| 短键 | CoolProp 关键字 |
| --- | --- |
| `p` | `P` |
| `t` | `T` |
| `h` | `H` |
| `s` | `S` |

然后通过 `CP.PropsSI` 依次求 `T`、`P`、`D`、`H`、`S`、`CPMASS`，并用 `CP.PhaseSI` 判断相态。任何 CoolProp 异常被包装为 `STATE_UNSOLVABLE`，携带原始 `error` 消息。

#### 3.6 两相反推干度

若最后阶段仍判定为 `twophase`，则用 `p` 查泡点/露点比焓，回代求得 `x`：

```text
x = (h - dh - h_f) / (h_g - h_f)
```

这样 `p+h`、`p+s` 在落回两相区时仍然能返回合理的干度。

```mermaid
flowchart TD
    Entry(["_refrigerant_state"]) --> ReqFluid["require(fluid)"]
    ReqFluid --> CheckFluid["_check_fluid(fluid)"]
    CheckFluid --> DupCheck{"k1 != k2?"}
    DupCheck -->|否| Duplicate["DOMAIN_ERROR PARAM_DUPLICATE"]
    DupCheck -->|是| AllowedCheck{"组合在允许列表中?"}
    AllowedCheck -->|否| Unsupported["DOMAIN_ERROR PARAM_COMBINATION_UNSUPPORTED"]
    AllowedCheck --> ShiftCalc["_shift(fluid, reference)"]
    ShiftCalc --> IsPxOrTx{"短键 ⊆ p+x 或 t+x?"}
    IsPxOrTx -->|是| TwoPhaseDirect["调用 two_phase<br/>返回两相结果"]
    IsPxOrTx -->|否| IsPt{"k1==p 且 k2==t?"}
    IsPt -->|是| BubbleDew["计算 pb/pd"]
    BubbleDew --> InRange{"压力落在两相区间?"}
    InRange -->|是| Ambiguous["DOMAIN_ERROR TWO_PHASE_AMBIGUOUS"]
    InRange -->|否| PhaseCheck["CP.PhaseSI 判断相态"]
    PhaseCheck --> PhaseTwo{"phase == 两相?"}
    PhaseTwo -->|是| Ambiguous
    PhaseTwo -->|否| SinglePhase["求 v / rho / h+dh / s+ds / cp / warnings"]
    IsPt -->|否| Generic["PropsSI 求 T/P/D/H/S/CPMASS"]
    Generic --> SuccessCheck{"是否异常?"}
    SuccessCheck -->|是| Unsolvable["DOMAIN_ERROR STATE_UNSOLVABLE"]
    SuccessCheck -->|否| OutputBuild["构建输出"]
    OutputBuild --> IsTwoPhase{"phase == twophase?"}
    IsTwoPhase -->|是| CalcX["回推干度 x"]
    IsTwoPhase -->|否| ReturnOut["返回结果"]
    CalcX --> ReturnOut
    SinglePhase --> ReturnOut
```

**图表来源**
- [backend/app/core/state.py:34-150](file://backend/app/core/state.py#L34-L150)
- [backend/app/core/refrigerant.py:1-80](file://backend/app/core/refrigerant.py#L1-L80)

### 4) 水与蒸汽分支：`_water_state`

`_water_state` 的第一个动作就是重复校验两个短键不相同，并根据 `medium` 选择允许的 `pairs` 集合：

| `medium` | 允许集合 | 关键差异 |
| --- | --- | --- |
| `water` | `p+t`、`p+h` | 不支持 `x` |
| `steam` | `p+t`、`p+h`、`p+x`、`t+x` | 支持 `x` |

随后按参数对集合转发：

| 参数对集合 | 行为 |
| --- | --- |
| `{p,t}` | 调用 `steam.state_pt(p,t)`，并把返回结果中的 `medium` 改写为实际传入的介质名 |
| `{p,h}` | 调用 `steam.state_ph(p,h)` |
| `{t,x}` | 要求 `medium == "steam"`，否则抛 `STEAM_ONLY`；再调用 `steam.state_tx(t,x)` |
| `{p,x}` | 通过 `steam.tsat(p)` 求饱和温度，再转成 `steam.state_tx(t_sat, x)` |

最后一行兜底抛出 `PARAM_COMBINATION_UNSUPPORTED`。这种“显式枚举 + 最后兜底”的方式让不支持的组合必然走到明确的错误分支，而不是静默返回非法状态。

**本节来源**
- [backend/app/core/state.py:150-170](file://backend/app/core/state.py#L150-L170)
- [backend/app/core/steam.py:60-160](file://backend/app/core/steam.py#L60-L160)

### 5) media_catalog 的能力清单

`media_catalog()` 生成一个列表，每个元素形如：

```text
{"medium": key, "label": val["label"], "pairs": val["pairs"]}
```

它的语义是：**面向前端的能力清单**。前端可以用它来：

- 渲染介质下拉框并展示中文标签；
- 动态渲染可用的参数对下拉选项；
- 在用户选择参数对之后显示对应的占位提示。

#### 与 `/meta` 的关系

- `state_point(req)` 的返回值会经过路由层的 `_with_meta`，附加 `versions = metadata.versions()`；
- `GET /meta` 返回 `metadata.meta()`，提供换算表、工质清单、规格系列与默认参数；
- `media_catalog()` 属于 `state.py` 内部函数，并非当前路由层导出的端点；它是统一的**能力描述数据结构**，可在未来的管理端点或初始化脚本中被复用；
- 二者互补：`/meta` 侧重“工具与环境配置”，`media_catalog` 侧重“状态点查询契约”。

| 维度 | `media_catalog()` | `GET /meta` |
| --- | --- | --- |
| 所在模块 | `backend/app/core/state.py` | `backend/app/core/metadata.py` |
| 返回目标 | 状态点能力契约 | 环境、版本、目录、换算、默认值 |
| 是否含 `versions` | 否 | 是 |
| 前端主要用途 | 决定 short-key、参数对、提示文案 | 初始化页面、下载附件、生成表单选项 |

**本节来源**
- [backend/app/core/state.py:22-28](file://backend/app/core/state.py#L22-L28)
- [backend/app/api/v1/routes.py:10-35](file://backend/app/api/v1/routes.py#L10-L35)

## 常见 DomainError 触发条件

| 错误码 | 触发位置 | 典型输入 | 建议修复 |
| --- | --- | --- | --- |
| `PARAM_DUPLICATE` | `_air_state`、`_water_state`、`_refrigerant_state` | `pair=["p","p"]` | 使用两个不同短键 |
| `PARAM_COMBINATION_UNSUPPORTED` | `_air_state`、`_water_state`、`_refrigerant_state`、`_water_state` 最后兜底 | 传入不在 `MEDIA[medium]["pairs"]` 的组合 | 查看 `allowed` 字段支持的配对 |
| `TWO_PHASE_AMBIGUOUS` | `_refrigerant_state` | `medium=refrigerant, pair=["p","t"]`，压力落在泡点与露点之间 | 改用 `p+x` 或 `p+h` |
| `PARAM_REDUNDANT` | `_air_state` | `pair` 为 `t+h` 或 `t+s` | 加入压力项：`p+t`、`p+h`、`p+s` |
| `MEDIUM_UNKNOWN` | `state_point` 首行校验 | `medium` 不在 `MEDIA` | 使用 `moist_air`、`air`、`refrigerant`、`water`、`steam` |
| `FLUID_REQUIRED` | `_refrigerant_state` | `fluid` 为空串 | 填写制冷剂短代号 |
| `FLUID_UNKNOWN` | `_refrigerant_state` | `fluid` 不在可用清单 | 从 `REFPROP/ASHRAE` 列表中选择 |
| `STEAM_ONLY` | `_water_state` | `medium=water` 且 `pair=[t,x]` 或 `[p,x]` | 改用 `medium=steam` |
| `STATE_UNSOLVABLE` | `_refrigerant_state` 通用路径 | 参数超出工质适用域 | 检查 `p`、`t`、`h`、`s` 的量级与适用范围 |

`DomainError` 始终携带 `code`、`message`、`detail`。`to_dict()` 可直接序列化，便于 API 层统一转换成响应体。

```mermaid
stateDiagram-v2
    [*] --> 参数接收
    参数接收 --> 介质校验
    介质校验 --> 参数对校验 : medium 合法
    介质校验 --> 失败 : MEDIUM_UNKNOWN
    参数对校验 --> 分支路由 : pair 合法
    参数对校验 --> 失败 : PARAM_COMBINATION_UNSUPPORTED
    分支路由 --> 两相歧义校验 : 制冷剂 p+t
    两相歧义校验 --> 失败 : TWO_PHASE_AMBIGUOUS
    两相歧义校验 --> 成功 : 非两相
    分支路由 --> 近理想气体校验 : dry_air
    近理想气体校验 --> 失败 : PARAM_REDUNDANT
    分支路由 --> 求解器 : water/steam/通用
    求解器 --> 失败 : STATE_UNSOLVABLE
    求解器 --> 成功
    失败 --> [*]
    成功 --> [*]
```

**图表来源**
- [backend/app/core/state.py:150-215](file://backend/app/core/state.py#L150-L215)
- [backend/app/core/errors.py:1-28](file://backend/app/core/errors.py#L1-L28)

**本节来源**
- [backend/app/core/errors.py:1-28](file://backend/app/core/errors.py#L1-L28)
- [backend/app/core/state.py:34-194](file://backend/app/core/state.py#L34-L194)

## 返回值结构与字段对照

### 字段共性

无论哪种介质，状态点结果都是 Python `dict`，并被 FastAPI 自动 JSON 序列化。常用字段及其单位如下：

| 字段 | 单位 | 含义 |
| --- | --- | --- |
| `medium` | 字符串 | 实际介质：`moist_air`、`air`、`refrigerant`、`water`、`steam` |
| `phase` | 字符串 | 中文相态标识，如“过冷液”“过热汽”“两相”“超临界液体”“未知” |
| `p_pa` | Pa | 绝对压力 |
| `t_k` | K | 温度 |
| `v_m3kg` | m³/kg | 比容 |
| `rho_kgm3` | kg/m³ | 密度 |
| `h_jkg` | J/kg | 比焓 |
| `s_jkgk` | J/(kg·K) | 比熵 |
| `cp_jkgk` | J/(kg·K) | 定压比热 |
| `x` | 无因次 | 干度，仅在两相区或由冷却/加热过程推导 |
| `reference` | 对象 | `{"name": ..., "description": ...}` |
| `source` | 字符串 | 物性数据来源说明 |
| `warnings` | 数组 | 可选，例如近临界区精度下降提示 |

### 各介质重点字段差异

| 介质 | 额外关键字段 | 特殊说明 |
| --- | --- | --- |
| 湿空气 | 通常含 `t_c`、`w_kgkg`、`rh_pct`、`h_jkg` 等，由 `moist_air` 决定 | `state.py` 不做字段拼装，原样透传 |
| 干空气 | `p_pa`、`t_k`、`h_jkg`、`s_jkgk`、`cp_jkgk` | 由 `dry_air` 提供 |
| 制冷剂 | `fluid`、`fluid_name`、`reference.name/description` | 两相分支固定 `phase="两相"`；基准偏移由 `dh/ds` 补偿 |
| 水/蒸汽 | `reference`、`source` | `water` 分支会覆盖 `medium`，使同一底层结果可区分来源 |

### 与 API 响应的关系

`/state/point` 的实现是：

1. 解析 `schemas.StatePointRequest`；
2. 调用 `state.state_point(...)`；
3. 用 `{**payload, "versions": metadata.versions()}` 包裹返回。

因此业务结果是外层对象的基础内容，`versions` 由路由层注入，不属于 `state.py` 的输出契约。

**本节来源**
- [backend/app/core/state.py:34-150](file://backend/app/core/state.py#L34-L150)
- [backend/app/core/state.py:150-170](file://backend/app/core/state.py#L150-L170)
- [backend/app/api/v1/routes.py:30-40](file://backend/app/api/v1/routes.py#L30-L40)
- [backend/app/core/refrigerant.py:1-30](file://backend/app/core/refrigerant.py#L1-L30)

## 典型 JSON 调用示例

以下示例均对应 `POST /api/v1/state/point`，请求体即 `StatePointRequest`。

### 示例 1：湿空气，t+rh

| 字段 | 值 |
| --- | --- |
| `medium` | `moist_air` |
| `pair` | `["t", "rh"]` |
| `values` | `{"t": 293.15, "rh": 50}` |
| `p_atm_pa` | `101325` |

`state_point` 会把 `t` 减去 273.15 后交给 `moist_air.state_point`，其余原样传递。

### 示例 2：干空气，p+h

| 字段 | 值 |
| --- | --- |
| `medium` | `air` |
| `pair` | `["p", "h"]` |
| `values` | `{"p": 101325, "h": 293000}` |

若误改为 `["t","h"]`，会在 `_air_state` 中触发 `PARAM_REDUNDANT`。

### 示例 3：制冷剂，p+x 两相

| 字段 | 值 |
| --- | --- |
| `medium` | `refrigerant` |
| `pair` | `["p", "x"]` |
| `values` | `{"p": 425000, "x": 0.75}` |
| `fluid` | `R410A` |
| `reference` | `IIR` |

进入 `_refrigerant_state` 后命中 `p+x` 分支，直接调用 `refrigerant.two_phase`。

### 示例 4：制冷剂，p+h 两相回推

| 字段 | 值 |
| --- | --- |
| `medium` | `refrigerant` |
| `pair` | `["p", "h"]` |
| `values` | `{"p": 425000, "h": 250000}` |
| `fluid` | `R410A` |
| `reference` | `ASHRAE` |

此时会经历：校验 → `_shift(R410A, ASHRAE)` 计算 `(dh, ds)` → 非两相专用路径 → CoolProp 解出 `T`、`P`、`D`、`H`、`S`、`CPMASS` → 阶段再判 → 若为两相则回推 `x` → 输出 `h_jkg = H_CoolProp + dh`。

### 示例 5：制冷剂 p+t 触发两相歧义

| 字段 | 值 |
| --- | --- |
| `medium` | `refrigerant` |
| `pair` | `["p", "t"]` |
| `values` | `{"p": 800000, "t": 310}` |
| `fluid` | `R410A` |

若该压力在该温度下落在泡点与露点之间，将抛出 `TWO_PHASE_AMBIGUOUS`，错误详情中包含 `p_pa`、`t_k`、`p_bubble_pa`、`p_dew_pa`。

### 示例 6：蒸汽，p+x

| 字段 | 值 |
| --- | --- |
| `medium` | `steam` |
| `pair` | `["p", "x"]` |
| `values` | `{"p": 200000, "x": 0.9}` |

进入 `_water_state` → `{p,x}` 分支 → `tsat(p)` → `steam.state_tx`。

### 示例 7：水请求中的 x 应返回 STEAM_ONLY

| 字段 | 值 |
| --- | --- |
| `medium` | `water` |
| `pair` | `["t", "x"]` |
| `values` | `{"t": 373.15, "x": 0.5}` |

因为 `water` 不允许 `x`，会抛出 `STEAM_ONLY`。

**本节来源**
- [backend/app/api/v1/schemas.py:20-30](file://backend/app/api/v1/schemas.py#L20-L30)
- [backend/app/api/v1/routes.py:30-40](file://backend/app/api/v1/routes.py#L30-L40)
- [backend/app/core/state.py:150-215](file://backend/app/core/state.py#L150-L215)

## 常见问题排查

| 现象 | 可能原因 | 处理方法 |
| --- | --- | --- |
| 收到 `PARAM_DUPLICATE` | `pair` 中两个短键相同 | 检查前端下拉是否双向绑定出错 |
| 收到 `PARAM_COMBINATION_UNSUPPORTED` | 组合不在 `MEDIA[medium].pairs` | 先用 `media_catalog` 的 `pairs` 渲染选项，不要让用户自由输入短键 |
| 收到 `TWO_PHASE_AMBIGUOUS` | `refrigerant` 的 `p+t` 落入两相区间 | 改用 `p+x`、`p+h` 或 `t+x`、`t+h` |
| 收到 `PARAM_REDUNDANT` | `air` 用了 `t+h` 或 `t+s` | 增加压力项 |
| 制冷剂 `h_jkg`、`s_jkgk` 与手册不一致 | 基准不是 `IIR` | 确认 `reference` 是否与预期一致；结果中 `reference.description` 会告知真实基准 |
| 制冷剂 `STATE_UNSOLVABLE` | 参数位于工质有效域之外 | 核对 `P`、`T`、`h`、`s` 的量纲与 CoolProp 有效区间 |
| 水/蒸汽报 `STEAM_ONLY` | 用 `x` 查询 `medium=water` | 改用 `medium=steam` |
| 湿空气结果温度看起来像 ℃ 而非 K | 正常 | `state.py` 在入库前已将 `t`/`tw`/`tdp` 转为 ℃，下游 `moist_air` 负责最终单位 |

**本节来源**
- [backend/app/core/state.py:150-215](file://backend/app/core/state.py#L150-L215)
- [backend/app/core/refrigerant.py:30-80](file://backend/app/core/refrigerant.py#L30-L80)
- [backend/app/core/errors.py:1-28](file://backend/app/core/errors.py#L1-L28)

## 小结

`state.py` 的核心价值可以概括为一句话：**用一张 `MEDIA` 表统一表达五种介质的可用参数空间，再用少量分支把它们精确投递给最合适的求解器。**

- `MEDIA` 提供湿空气、干空气、制冷剂、水、蒸汽的短键与参数对约定；
- `state_point` 按 `medium` 四路分发，只负责温度单位转换、参数合法性与调用边界；
- `_air_state` 用 `PARAM_REDUNDANT` 显式拒绝 `t+h`、`t+s`，反映近理想气体的物理限制；
- `_refrigerant_state` 完成 `FLUID_REQUIRED/FLUID_UNKNOWN`、`PARAM_DUPLICATE`、`PARAM_COMBINATION_UNSUPPORTED`、`TWO_PHASE_AMBIGUOUS`、`STATE_UNSOLVABLE` 的错误分层，并以 `(dh, ds)` 实现任意参考基准；
- `_water_state` 把 `water`/`steam` 共享的 IF97 底层抽象出来，并通过覆盖 `medium` 保留来源语义；
- `media_catalog()` 给出前端可消费的 `medium/label/pairs` 清单，与 `/meta` 的版本/目录职责形成互补。

对于维护者而言，新增介质不需要修改其他分支，只要扩展 `MEDIA`、补齐对应的 `_xxx_state` 分发逻辑，并保持错误码与返回值结构的一致性即可。

**本节是对全文的总结，不直接分析新的源文件，故不提供来源引用。**