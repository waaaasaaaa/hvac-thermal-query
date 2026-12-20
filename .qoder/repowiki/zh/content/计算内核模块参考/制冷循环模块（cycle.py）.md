# 制冷循环模块（cycle.py）

<cite>
**本文引用的文件**   
- [cycle.py](file://backend/app/core/cycle.py)
- [refrigerant.py](file://backend/app/core/refrigerant.py)
- [errors.py](file://backend/app/core/errors.py)
- [coolprop_rt.py](file://backend/app/core/coolprop_rt.py)
- [schemas.py](file://backend/app/api/v1/schemas.py)
- [test_cycle.py](file://backend/tests/test_cycle.py)
- [test_cycle_batch2.py](file://backend/tests/test_cycle_batch2.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构定位](#项目结构定位)
3. [六类循环模板与状态点编号约定](#六类循环模板与状态点编号约定)
4. [状态点指定模式与结果组装](#状态点指定模式与结果组装)
5. [性能指标计算](#性能指标计算)
6. [公开 API 签名与返回结构](#公开-api-签名与返回结构)
7. [与内核模块的交互](#与内核模块的交互)
8. [批量计算场景（test_cycle_batch2.py）](#批量计算场景test_cycle_batch2py)
9. [常见问题排查](#常见问题排查)
10. [结论](#结论)

## 简介

`backend/app/core/cycle.py` 是本项目的制冷循环分析核心模块，承担「循环模板 + 状态点指定」的双重职责。其推导口径源自吴业正《制冷原理及设备》中的单级蒸气压缩理论循环，并参照 ASHRAE Fundamentals Ch.2 旁注进行补充。

模块的关键设计要点：

- **内部计算一律使用 CoolProp IIR 原始焓熵值**，仅在输出时叠加基准平移量 `dh` / `ds`，因此所有性能指标（`q0`、`w`、`COP` 等）都是焓差，与所选焓基准无关。
- **制冷剂选型来自内置表 `data/refrigerants.csv`**，通过 `refrigerant._check_fluid()` 校验；物性查询通过 `CoolProp` 实时求解，不依赖预生成表格。
- **支持六类循环模板**：`basic`（单级基本理论）、`superheat_subcool`（过冷/过热）、`regenerator`（回热）、`two_stage_complete`（双级·完全冷却）、`two_stage_incomplete`（双级·不完全冷却）、`cascade`（复叠）。
- **统一入口函数 `solve(...)`**，按模板的 `kind` 字段路由到单级 / 双级 / 复叠三类求解器。

**章节来源**
- [cycle.py:1-30](file://backend/app/core/cycle.py#L1-L30)

## 项目结构定位

`cycle.py` 位于 `backend/app/core/` 目录下，属于「核心热力学内核」层，向上被 API 层（`backend/app/api/v1/routes.py` + `schemas.py`）暴露 HTTP 接口，向下依赖 `refrigerant.py`、`coolprop_rt.py`、`errors.py`。

```mermaid
graph TB
    subgraph "API 层"
        Routes["routes.py<br/>FastAPI 路由"]
        Schemas["schemas.py<br/>CycleSolveRequest 模型"]
    end

    subgraph "核心内核 backend/app/core"
        Cycle["cycle.py<br/>循环求解分发 + 模板实现"]
        Refrigerant["refrigerant.py<br/>工质校验/基准平移/饱和表"]
        CoolPropRT["coolprop_rt.py<br/>CP 包装"]
        Errors["errors.py<br/>DomainError + require"]
        State["state.py"]
        MoistAir["moist_air.py"]
        Steam["steam.py"]
    end

    subgraph "数据与工具"
        RefCSV["data/refrigerants.csv"]
        CP["CoolProp 8.1.0<br/>Helmholtz 状态方程"]
    end

    Routes --> Schemas
    Routes --> Cycle
    Schemas --> Cycle
    Cycle --> Refrigerant
    Cycle --> CoolPropRT
    Cycle --> Errors
    Refrigerant --> CoolPropRT
    Refrigerant --> RefCSV
    CoolPropRT --> CP
    Cycle -.-> State
    Cycle -.-> MoistAir
    Cycle -.-> Steam
```

**图表来源**
- [cycle.py:1-30](file://backend/app/core/cycle.py#L1-L30)
- [schemas.py:200-225](file://backend/app/api/v1/schemas.py#L200-L225)
- [refrigerant.py:1-30](file://backend/app/core/refrigerant.py#L1-L30)

**章节来源**
- [cycle.py:1-30](file://backend/app/core/cycle.py#L1-L30)

## 六类循环模板与状态点编号约定

### 模板注册表

`CYCLES` 字典集中声明全部循环模板，每个条目含 `label`（中文显示名）、`kind`（路由分类）、以及单级特有的 `superheat` / `subcool` 行为标志。

| 模板键 | 标签 | kind | 吸气超热度 | 液体过冷度 |
| --- | --- | --- | --- | --- |
| `basic` | 单级基本理论循环 | `single` | `fixed0`（强制为 0） | `fixed0`（强制为 0） |
| `superheat_subcool` | 过冷 / 过热循环 | `single` | `input` | `input` |
| `regenerator` | 回热循环（气-液热交换器） | `single` | `input` | `computed`（由回热器平衡决定） |
| `two_stage_complete` | 双级压缩·一次节流·中间完全冷却（氨） | `two_stage` | — | — |
| `two_stage_incomplete` | 双级压缩·一次节流·中间不完全冷却（氟） | `two_stage` | — | — |
| `cascade` | 复叠式（低温级 + 高温级） | `cascade` | — | — |

此外，`cycles_catalog()` 以 `[{"cycle": key, "label": val["label"]}, ...]` 形式对外提供可枚举模板清单，供前端下拉框使用。

**章节来源**
- [cycle.py:18-30](file://backend/app/core/cycle.py#L18-L30)
- [cycle.py:32-33](file://backend/app/core/cycle.py#L32-L33)

### 状态点编号约定

各模板在构造 `points_spec` 时使用的标签遵循统一的编号语义（单级与两级略有差异，复叠按级区分）：

**单级循环（basic / superheat_subcool / regenerator）**

| 标签 | 含义 | 压力 | 干度 x |
| --- | --- | --- | --- |
| `1` | 蒸发器出口（饱和汽） | `p_evap` | — |
| `1'` | 压缩机吸气（过热），回热时标为「回热器气侧出口」 | `p_evap` | — |
| `2` | 压缩机排气 | `p_cond` | — |
| `3` | 冷凝器出口（饱和液） | `p_cond` | — |
| `3'` | 节流前（过冷液），回热时标为「回热器液侧出口」 | `p_cond` | — |
| `4` | 节流后（两相） | `p_evap` | `(h4 - hf_evap)/(h1 - hf_evap)` |

**双级·完全冷却（two_stage_complete）**

| 标签 | 含义 | 阶段 |
| --- | --- | --- |
| `1` | 低压级吸气 = 蒸发器出口 | 低压级 |
| `1'` | 低压级排气（过热） | 低压级 |
| `2` | 中间冷却器出口 = 高压级吸气（pm 饱和汽） | 中间冷却器 |
| `2'` | 高压级排气（过热） | 高压级 |
| `3` | 冷凝器出口（饱和液） | 高压级 |
| `3'` | 高压级节流后（两相） | 中间冷却器 |
| `4` | 中间冷却器出口液 = 低压级节流前 | 中间冷却器 |
| `5` | 低压级节流后（两相） | 低压级 |

**双级·不完全冷却（two_stage_incomplete）**

| 标签 | 含义 | 阶段 |
| --- | --- | --- |
| `1` | 低压级吸气 | 低压级 |
| `1'` | 低压级排气 | 低压级 |
| `2` | 混合点 = 高压级吸气（仍过热） | 高压级 |
| `2'` | 高压级排气 | 高压级 |
| `3` | 冷凝器出口（饱和液） | 共同 |
| `3'` | 盘管出口 = 主回路节流前 | 中间冷却器 |
| `4` | 主回路节流后 | 低压级 |
| `5` | 补气闪蒸蒸气（pm 饱和汽） | 中间冷却器 |

**复叠式（cascade）**

| 标签 | 含义 | 阶段 |
| --- | --- | --- |
| `1` | 低温级蒸发器出口 | 低温级 |
| `1'` | 低温级压缩机排气 | 低温级 |
| `2` | 低温级冷凝器出口（冷凝蒸发器） | 低温级 |
| `3` | 低温级节流后 | 低温级 |
| `4` | 高温级蒸发器出口（冷凝蒸发器） | 高温级 |
| `4'` | 高温级压缩机排气 | 高温级 |
| `5` | 高温级冷凝器出口 | 高温级 |
| `6` | 高温级节流后 | 高温级 |

### 各模板 T-s / p-h 示意

下图以概念方式展示六类循环的状态流程。图中节点为状态点标签，箭头方向表示工质流动路径。

```mermaid
flowchart TD
    subgraph S1["单级：basic / superheat_subcool / regenerator"]
        E1["1：蒸发器出口（饱和汽）"]
        SH1["1'：压缩机吸气（过热）"]
        C1["2：压缩机排气"]
        COND1["3：冷凝器出口（饱和液）"]
        SC1["3'：节流前（过冷液）"]
        VALVE1["4：节流后（两相）"]
        E1 --> SH1
        SH1 --> C1
        C1 --> COND1
        COND1 --> SC1
        SC1 --> VALVE1
        VALVE1 --> E1
    end

    subgraph S2["双级·完全冷却：two_stage_complete"]
        E2a["1 → 1'：低压级压缩"]
        MIC2a["2：pm 饱和汽"]
        HIC2a["2' → 2'：高压级压缩"]
        MIC2b["3' → 4 → 5：中间冷却器"]
        E2a --> MIC2a
        MIC2a --> HIC2a
        HIC2a --> MIC2b
        MIC2b --> E2a
    end

    subgraph S3["双级·不完全冷却：two_stage_incomplete"]
        MIX["2：1' 与 5 混合（仍过热）"]
        IC2["3' → 4：盘管过冷"]
        FL2["5：pm 饱和汽补气"]
        MIX --> IC2
        IC2 --> FL2
        FL2 --> MIX
    end

    subgraph S4["复叠：cascade"]
        LT["低温级：1 → 1' → 2 → 3"]
        HE["冷凝蒸发器"]
        HT["高温级：4 → 4' → 5 → 6"]
        LT --> HE
        HE --> HT
    end
```

[本图为概念性示意，用于说明状态点关系，不直接映射具体代码结构]

## 状态点指定模式与结果组装

### 两种指定方式

#### 方式一：用户显式给出各点参数（overrides）

`overrides` 是一个 `dict`，目前仅支持三个键（常量 `OVERRIDE_KEYS`）：

- `t_suction_k`：指定压缩机吸气温度 K。要求严格高于蒸发温度 `t_evap_k`，否则抛出 `CYCLE_OVERRIDE_SUCTION`。
- `t_liquid_k`：指定节流前温度 K（必须低于 `t_cond_k`），否则抛出 `CYCLE_OVERRIDE_LIQUID`。
- `t_discharge_k`：指定排气温度 K（必须高于 `t_cond_k`，且其对应焓不能低于等熵终点焓，否则抛出 `CYCLE_OVERRIDE_DISCHARGE_UNPHYSICAL`）。

当 `t_suction_k` 存在时，`t1p` 取该值并据此用 `_h_pt` / `_s_pt` 查得 `h1p, s1p`；否则 `t1p = t_evap_k + superheat_k`。当 `t_discharge_k` 存在时，不再依赖 `eta_isen` 反推，而是直接查焓并反算实际等熵效率 `eta_actual = (h2s - h1p) / (h2 - h1p)`。

未支持的键会在入口处被收集到 `unknown`，并在 `require` 检查失败时抛出 `CYCLE_OVERRIDE_UNKNOWN`。

#### 方式二：未给出时用介质求解补齐

对任一未显式指定的状态点，模块都会调用 `refrigerant._call(fluid, ...)` 通过 CoolProp 实时求解。例如：

- 排气温度未给定：走 `_compress` → `_h_ps(p_out, s_in)` 得到等熵终点焓 `h2s`，再用 `h2 = h1p + (h2s - h1p)/eta_isen` 补齐。
- 节流后干度：`x4 = (h4 - hf_evap) / (h1 - hf_evap)`。
- 回热循环中 `h3p = h3 - q_sh`（过冷度被忽略并写 warning）。

### 结果组装过程

所有求解器最终都会把点信息送入 `finalize` 或 `_finalize`（单级内联组装）。组装步骤如下：

1. 遍历 `points_spec`，对每个点用 `_t_ph(fluid, p_pa, h_raw)` 计算温度 `t_k`（若已知则复用）。
2. 若 `s_raw` 为空，调用 `refrigerant._call(fluid, "S", "P", p_pa, "H", h_raw)` 补熵。
3. 调用 `_point(...)` 封装成标准字典，其中包含 `phase` 判定逻辑：先按 P-H 查 PhaseSI，再对恰好在饱和线上的两相点按干度阈值拆分为「饱和液」「饱和汽」。
4. 组装顶层响应：`fluid` / `fluid_name` / `cycle` / `cycle_label` / `points` / `performance` / `warnings` / `lgph`（或 `lgph_stages`）/ `reference` / `source`。

对于复叠式，`_solve_cascade` 不使用 `_finalize`，而是直接分别追加低温级与高温级的点，并额外返回 `lgph_stages`（每级一张饱和包络图）及 `lgph: None`。

**章节来源**
- [cycle.py:36-45](file://backend/app/core/cycle.py#L36-L45)
- [cycle.py:50-60](file://backend/app/core/cycle.py#L50-L60)
- [cycle.py:110-125](file://backend/app/core/cycle.py#L110-L125)
- [cycle.py:210-260](file://backend/app/core/cycle.py#L210-L260)
- [cycle.py:280-330](file://backend/app/core/cycle.py#L280-L330)
- [cycle.py:780-860](file://backend/app/core/cycle.py#L780-L860)

## 性能指标计算

### 单级循环的性能字典

`_solve_single_stage` 生成的 `perf` 包含以下字段：

| 字段 | 单位 | 说明 |
| --- | --- | --- |
| `p_evap_pa` | Pa | 蒸发压力（按 `te` 露点） |
| `p_cond_pa` | Pa | 冷凝压力（按 `tc` 泡点） |
| `pressure_ratio` | — | `p_cond / p_evap` |
| `q0_evap_jkg` | J/kg | 蒸发段有效制冷量 `h1 - h4` |
| `q_superheat_jkg` | J/kg | 吸气过热段吸热 `h1p - h1` |
| `q0_total_jkg` | J/kg | 含过热的总制冷量 `h1p - h4` |
| `w_jkg` | J/kg | 实际单位压缩功 `h2 - h1p` |
| `w_isentropic_jkg` | J/kg | 等熵单位压缩功 `h2s - h1p` |
| `qk_jkg` | J/kg | 单位冷凝放热量 `h2 - h3p` |
| `cop_theoretical` | — | `q0 / w_isentropic_jkg` |
| `cop_actual` | — | `q0 / w_jkg` |
| `qv_jm3` | J/m³ | 容积制冷量 `q0 / v1p` |
| `eta_isen_actual` | — | 实际等熵效率（由 `t_discharge_k` 反算或等于输入） |
| `t_discharge_k` | K | 排气温度（由 `_t_ph` 或 overrides 确定） |
| `superheat_suction_k` | K | `t1p - t_evap_k` |
| `subcool_liquid_k` | K | `t_cond_k - t3p`（饱和液时为 0） |
| `t_liquid_before_valve_k` | K | 节流前温度 `t3p` |

当传入 `q_evap_kw > 0` 时，额外补全：

- `mass_flow_kgs = q_evap_kw * 1000 / q0_evap_jkg`
- `power_compressor_kw = mass_flow * w / 1000`
- `q_condenser_kw = mass_flow * qk / 1000`
- `volume_flow_m3s = mass_flow * v1p`

### 双级与复叠的扩展字段

双级完整模型增加 `middle_pressure_auto`、`t_middle_k`、`pressure_ratio_low/high`、`w_low_jkg`、`w_high_jkg`、`mass_ratio`（y = 低压级流量 / 高压级流量）、`t_discharge_low_k` / `t_discharge_high_k`、`coil_outlet_subcool_k` 等。

复叠模型增加 `approach_k`、`t_ht_evap_k`、`cop_low_stage`、`cop_high_stage`、`mass_ratio_note`（r = 高温级流量 / 低温级流量）、`fluid_ht` / `fluid_ht_name`。

### 能量与热力学恒等式断言

测试中反复验证的恒等式包括：

- 能量守恒：`qk_jkg ≈ q0_evap_jkg + w_jkg`
- 实际 COP 口径：`cop_actual ≈ q0_evap_jkg / w_jkg`
- 等熵效率（ηs=1 时）：`s1' == s1`、`s2' == s2`
- 中间冷却器质量/能量平衡：`y·(h1' − h4) = h2 − h3'`
- 复叠耦合比：`r = qk_lt / q0_ht`
- 卡诺上界：`cop_theoretical < Te/(Tmid - Te) · Tmid/(Tc - Tmid)`

**章节来源**
- [cycle.py:330-370](file://backend/app/core/cycle.py#L330-L370)
- [cycle.py:500-570](file://backend/app/core/cycle.py#L500-L570)
- [cycle.py:650-730](file://backend/app/core/cycle.py#L650-L730)
- [test_cycle.py:20-80](file://backend/tests/test_cycle.py#L20-L80)
- [test_cycle_batch2.py:20-70](file://backend/tests/test_cycle_batch2.py#L20-L70)

## 公开 API 签名与返回结构

### Python 层函数签名

```mermaid
classDiagram
    class solve {
        +str fluid
        +str cycle
        +float t_evap_k
        +float t_cond_k
        +float superheat_k
        +float subcool_k
        +float eta_isen
        +float q_evap_kw
        +dict overrides
        +str reference
        +float t_middle_k
        +float eta_isen_hp
        +float subcool_coil_k
        +float approach_k
        +str fluid_ht
        +dict 返回值
    }

    class _solve_single_stage {
        +str fluid
        +str cycle
        +dict tmpl
        +float t_evap_k
        +float t_cond_k
        +float superheat_k
        +float subcool_k
        +float eta_isen
        +float q_evap_kw
        +dict overrides
        +str reference
    }

    class _solve_two_stage_complete {
        +str fluid
        +float t_middle_k
        +float eta_isen
        +float eta_isen_hp
        +float q_evap_kw
        +str reference
    }

    class _solve_two_stage_incomplete {
        +str fluid
        +float t_middle_k
        +float subcool_coil_k
        +float q_evap_kw
    }

    class _solve_cascade {
        +str fluid
        +float t_middle_k
        +float approach_k
        +float eta_isen
        +float fluid_ht
        +str reference
    }

    solve --> _solve_single_stage : "kind=单个"
    solve --> _solve_two_stage_complete : "two_stage_complete"
    solve --> _solve_two_stage_incomplete : "two_stage_incomplete"
    solve --> _solve_cascade : "cascade"
```

**图表来源**
- [cycle.py:850-893](file://backend/app/core/cycle.py#L850-L893)
- [cycle.py:320-360](file://backend/app/core/cycle.py#L320-L360)
- [cycle.py:450-580](file://backend/app/core/cycle.py#L450-L580)
- [cycle.py:580-730](file://backend/app/core/cycle.py#L580-L730)
- [cycle.py:730-850](file://backend/app/core/cycle.py#L730-L850)

### 返回字典结构

无论哪个求解器，返回的都是结构一致的字典：

```mermaid
flowchart TD
    Start([solve 返回]) --> Top["顶层键<br/>fluid / fluid_name / cycle / cycle_label"]
    Top --> Points["points[]<br/>每个点含 label/name/stage/p_pa/t_k/h_jkg<br/>s_jkgk/v_m3kg/rho_kgm3/x/phase/reference/source"]
    Top --> Perf["performance 字典<br/>压力 / 焓差 / COP / 流量"]
    Top --> Warnings["warnings 字符串列表"]
    Top --> Lgph["lgph.saturation 饱和包络数组<br/>或 lgph_stages（复叠）"]
    Top --> Ref["reference.name/description"]
    Top --> Source["source 文本"]
```

**图表来源**
- [cycle.py:350-370](file://backend/app/core/cycle.py#L350-L370)
- [cycle.py:110-125](file://backend/app/core/cycle.py#L110-L125)
- [cycle.py:820-850](file://backend/app/core/cycle.py#L820-L850)

### HTTP 层请求模型

API 层使用 `schemas.py` 中的 `CycleSolveRequest` 模型做 Pydantic 校验，然后调用底层 `cycle.solve()`。该模型的字段与 Python 层函数参数一一对应。

**章节来源**
- [schemas.py:200-225](file://backend/app/api/v1/schemas.py#L200-L225)
- [test_cycle.py:200-256](file://backend/tests/test_cycle.py#L200-L256)

## 与内核模块的交互

### refrigerant.py

`cycle.py` 通过 `from . import refrigerant` 导入，主要使用：

- `refrigerant.DEFAULT_REFERENCE`：默认基准 `"IIR"`
- `refrigerant.REFERENCES`：可选基准字典（IIR / ASHRAE / NBP / DEFAULT）
- `refrigerant.fluids()` / `refrigerant._check_fluid(fluid)` / `refrigerant.fluid_info(fluid)`：工质校验与临界/三相点信息读取
- `refrigerant._shift(fluid, reference)`：返回相对 IIR 基准的 `(Δh, Δs)` 平移量，内部带线程锁缓存
- `refrigerant._call(fluid, out, k1, v1, k2, v2)`：通用属性查询封装
- `refrigerant._phase_name(fluid, ...)`：相态命名（两相 / 饱和汽 / 饱和液 / 过热汽 等）

### coolprop_rt.py

通过 `from .coolprop_rt import CP` 直接使用 CoolProp 包装对象，典型调用包括 `CP.PropsSI("P","T",t,q,fluid)`、`CP.PropsSI("T","P",p,Q,fluid,H,h)`、`CP.set_reference_state(fluid, "IIR")` 等。

### errors.py

模块内的全部合法性检查都走 `require(condition, code, message, detail)`，失败时抛出 `DomainError`（含 `code` / `message` / `detail`），便于上层统一转换为 HTTP 错误。

### steam.py / moist_air.py / state.py

循环模块对这些模块是**引用关系**而非调用关系——它们不在 `import` 语句中出现，但在数据结构层面共用相同的状态点字段规范（`p_pa` / `t_k` / `h_jkg` / `s_jkgk` / `phase` 等），从而保证 T-s / p-h 绘图层可以统一渲染不同介质的状态点。`moist_air` 与 `steam` 模块各自有独立的饱和表与状态求解 API，但循环模块只面向制冷剂工质。

```mermaid
graph LR
    Cycle["cycle.py"] --> RF["refrigerant.py<br/>工质/基准/饱和"]
    Cycle --> CPR["coolprop_rt.py<br/>CP 包装"]
    Cycle --> ERR["errors.py<br/>DomainError"]
    Cycle -. 引用字段规范 .-> STATE["state.py"]
    Cycle -. 数据一致 .-> MA["moist_air.py"]
    Cycle -. 数据一致 .-> ST["steam.py"]
    RF --> CPL["CoolProp 8.1.0"]
```

**图表来源**
- [cycle.py:18-26](file://backend/app/core/cycle.py#L18-L26)
- [refrigerant.py:1-30](file://backend/app/core/refrigerant.py#L1-L30)

**章节来源**
- [cycle.py:18-26](file://backend/app/core/cycle.py#L18-L26)
- [errors.py:1-28](file://backend/app/core/errors.py#L1-L28)
- [refrigerant.py:1-80](file://backend/app/core/refrigerant.py#L1-L80)

## 批量计算场景（test_cycle_batch2.py）

`test_cycle_batch2.py` 覆盖二批循环模板（双级压缩两式 + 复叠式），可作为批量调用的示范用法。

### 关键用例说明

| 测试函数 | 用途 |
| --- | --- |
| `test_two_stage_complete_identities` | 验证完全冷却的恒等式：点 2/4 相态、节流等焓、等熵压缩、中间冷却器质量平衡、`qk = q0 + w`、`COP = q0/w` |
| `test_two_stage_complete_auto_middle_pressure` | 验证自动中间压力 `√(Pe·Pc)` 与 `middle_pressure_auto=True` |
| `test_two_stage_incomplete_identities` | 验证盘管能量平衡 `z·(hg_m−h3) = h3−h3'`、混合点 `(1+z)·h2 = h1'+z·hg_m`、主节流等焓 |
| `test_cascade_identities` | 验证复叠耦合比 `r = qk_lt/q0_ht`、总 COP 与分级 COP、`lgph_stages` 两套包络 |
| `test_cascade_auto_middle_temp_and_stage_eta` | 验证自动中间温度、各级独立等熵效率 |
| `test_two_stage_mass_flow_consistency` | 验证 `q_evap_kw` 下的质量流量、压缩功率换算 |
| `test_batch2_validation_errors` | 逐个断言各类 `DomainError` 的错误码 |
| `test_api_two_stage_and_cascade` | 通过 `/api/v1/cycle/solve` 走一遍 API 层 |

### 批量计算注意事项

1. **温度顺序必须正确**：`t_cond_k > t_evap_k`，否则抛出 `CYCLE_TEMP_ORDER`。
2. **中间温度必须在区间内**：`te < t_middle_k < tc`，否则抛出 `CYCLE_MIDDLE_TEMP_RANGE`。
3. **复叠换热温差需在允许范围**：`0 < approach_k <= 30.0`，否则抛出 `CYCLE_APPROACH_RANGE`。
4. **盘管过冷度非负**：`0 <= subcool_coil_k <= MAX_DT_K (80 K)`，否则抛出 `CYCLE_SUBCOOL_RANGE`。
5. **双级/复叠不支持 `overrides`**：任何传入都会被拒绝为 `CYCLE_OVERRIDE_UNSUPPORTED`（改用 `t_middle_k`、`eta_isen_hp` 等专用参数）。
6. **质量比物理合理性**：`0.0 < y < 1.0`（完全冷却）或 `0.0 <= z < 5.0`（不完全冷却），异常时抛 `CYCLE_MASS_RATIO_INVALID`。
7. **节流后干度约束**：`0.0 <= x < 1.0`，否则抛 `CYCLE_X4_INVALID`。
8. **复叠式返回 `lgph = None`**，需用 `lgph_stages` 分别绘图，否则会报空引用。

**章节来源**
- [test_cycle_batch2.py:1-169](file://backend/tests/test_cycle_batch2.py#L1-L169)
- [cycle.py:450-580](file://backend/app/core/cycle.py#L450-L580)
- [cycle.py:580-730](file://backend/app/core/cycle.py#L580-L730)
- [cycle.py:730-850](file://backend/app/core/cycle.py#L730-L850)

## 常见问题排查

### 工况不闭合

**现象**：COP 异常偏低或为负数；`w_jkg` 为非正；或者节流后干度越界。

**原因与对策**：

- `w_jkg` 非正会触发 `CYCLE_WORK_NONPOSITIVE`。常见原因是 `t_cond_k ≤ t_evap_k`（已由 `CYCLE_TEMP_ORDER` 拦截）或 `eta_isen` 设置不合理。
- 节流后干度 `x4` 超出 `(0,1)` 会触发 `CYCLE_X4_INVALID`，通常是因为过冷度过大导致 `h3p` 过低，或蒸发/冷凝温度设定超出工质适用域。
- 复叠式中 `q0_ht ≤ 0` 或 `w_ht ≤ 0` 会触发 `CYCLE_WORK_NONPOSITIVE`。

### 中间状态重复

**现象**：`mass_ratio` 异常（如 ≥1 或 ≤0）、警告「中间冷却器质量平衡解出的流量比异常」。

**原因与对策**：

- 完全冷却模型中 `y = (h2 - h3p) / (h1p - h4)`，若 `h1p ≤ h4`（低压级排气焓太低）则无解，触发 `CYCLE_MIDDLE_COOLING_INVALID`。
- 不完全冷却模型中 `z = (h3 - h3c) / (hg_m - h3)`，若盘管过冷度为 0 则 `z = 0`，此时日志警告「盘管过冷度为 0，无补气蒸气，中间冷却器不起作用」；若 `z` 过大也会触发 `CYCLE_MASS_RATIO_INVALID`。

### Reference 不一致导致 COP 异常

**现象**：同一工况下切换 `reference` 后各点 `h_jkg` / `s_jkgk` 变化，但 COP 保持不变。

**解释与验证**：

- 模块内部始终使用 IIR 原始值计算一切焓差；`reference` 只在 `_point` 与顶层响应中通过 `dh, ds` 做加法平移。
- 因此 `q0_evap_jkg`、`w_jkg`、`cop_actual`、`cop_theoretical` **不随基准变化**。
- 可用 `test_reference_shift_only_translates` 的逻辑验证：对每个点 `b["h_jkg"] ≈ a["h_jkg"] + dh`，且 `cop_actual` 相等。

### 其他高频错误码

| 错误码 | 触发位置 | 解决建议 |
| --- | --- | --- |
| `CYCLE_UNKNOWN` | `solve()` 顶部 | 检查 `cycle` 键是否在 `CYCLES` 中 |
| `CYCLE_TEMP_ORDER` | `_check_stage_temps` / `_solve_single_stage` | 确保 `t_cond_k > t_evap_k` |
| `CYCLE_SUPERHEAT_RANGE` | `_solve_single_stage` | `0 ≤ superheat_k ≤ 80` |
| `CYCLE_SUBCOOL_RANGE` | 双级不完整 / 单级 | `0 ≤ subcool/coil_sub ≤ 80` |
| `CYCLE_ETA_RANGE` | `_check_eta` | `0 < η ≤ 1.0` |
| `CYCLE_Q_RANGE` | 入口校验 | `q_evap_kw > 0` |
| `CYCLE_OVERRIDE_UNKNOWN` | 覆盖项校验 | 仅允许 `t_suction_k` / `t_liquid_k` / `t_discharge_k` |
| `CYCLE_OVERRIDE_UNSUPPORTED` | `solve()` 对两级/复叠 | 改用专用参数 |
| `CYCLE_OVERRIDE_DISCHARGE_UNPHYSICAL` | 排气温度覆盖 | 指定温度对应焓不得低于等熵终点焓 |
| `CYCLE_NOT_SUBCOOLED` | 单级节流前 | 降低节流前温度或过冷度 |
| `CYCLE_LIQUID_FLASH` | 单级/双级 | 提高节流前温度或减小过冷度 |

### 调试建议

1. 优先看 `warnings` 列表：近临界区（距临界温度 2 K 内）、混合物温度滑移超过 0.5 K、自动中间压力经验式提示等，都会主动告警。
2. 对 `q_evap_kw=None` 的工况，性能字段不含质量流量类键，需自行根据 `q0_evap_jkg` 换算。
3. 复叠式务必从 `lgph_stages` 取值绘图，不要读 `lgph`。

**章节来源**
- [errors.py:1-28](file://backend/app/core/errors.py#L1-L28)
- [cycle.py:210-260](file://backend/app/core/cycle.py#L210-L260)
- [cycle.py:330-370](file://backend/app/core/cycle.py#L330-L370)
- [cycle.py:450-580](file://backend/app/core/cycle.py#L450-L580)
- [cycle.py:580-730](file://backend/app/core/cycle.py#L580-L730)
- [cycle.py:730-850](file://backend/app/core/cycle.py#L730-L850)
- [test_cycle.py:150-220](file://backend/tests/test_cycle.py#L150-L220)

## 结论

`cycle.py` 以一个 `solve()` 分发函数为核心，将「模板注册表 + 状态点编号约定 + 物性求解 + 基准平移 + 错误归一化」有机整合，形成一条清晰的管线：

1. 入参经 `require` 与 Pydantic 双重校验；
2. 按 `kind` 路由至单级 / 双级 / 复叠求解器；
3. 每个求解器逐点计算、逐项断言，写入 `points`、`performance`、`warnings`；
4. 统一通过 `_finalize`（单级/双级）或内联组装（复叠）输出一致的结构。

其设计亮点在于：**性能指标全部基于焓差**，因此与 CoolProp 的参考状态选择完全无关；同时通过 `dh` / `ds` 平移机制，既保证了数值一致性，又让用户能按需查看任意基准下的绝对焓熵值。对于批量计算场景，文档所列 `test_cycle_batch2.py` 中的断言即是一套现成的「热力学恒等式 + 物理界 + 口径一致性」的验收清单，可直接作为回归基线使用。