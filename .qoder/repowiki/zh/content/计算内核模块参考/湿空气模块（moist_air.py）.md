# 湿空气模块（moist_air.py）

<cite>
**本文档引用的文件**
- [moist_air.py](file://backend/app/core/moist_air.py)
- [errors.py](file://backend/app/core/errors.py)
- [fluid.py](file://backend/app/core/fluid.py)
- [coolprop_rt.py](file://backend/app/core/coolprop_rt.py)
- [state.py](file://backend/app/core/state.py)
- [routes.py](file://backend/app/api/v1/routes.py)
- [schemas.py](file://backend/app/api/v1/schemas.py)
- [test_moist_air.py](file://backend/tests/test_moist_air.py)
- [test_api.py](file://backend/tests/test_api.py)
- [test_consistency.py](file://backend/tests/test_consistency.py)
- [validate.py](file://scripts/validate.py)
- [moist_air.csv](file://docs/validation/moist_air.csv)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录](#附录)

## 引言

`backend/app/core/moist_air.py` 是「暖通热力参数查询」后端的核心物性计算模块之一，负责**湿空气**的求解与输出（对应文档 FR-301、FR-302）。它基于 ASHRAE 湿空气模型：把干空气与水蒸气视为理想气体混合物，饱和线采用 **Hyland-Wexler** 公式，温度在内部以 ℃ 存储、同时给出 K。

该模块对外提供三大能力：
- **两参数状态点求解**：给定任意两个独立参数（如 `t` + `rh`），返回完整状态点。
- **反查**：由比焓与含湿量 / 相对湿度 / 露点 / 分压力，求全部可能的温度解（FR-302）。
- **辅助函数**：饱和水汽压、含湿量换算、比焓、比容、湿球温度迭代等。

模块不依赖 CoolProp（首屏即用），仅通过 `from .errors import DomainError, require` 引入领域错误工具。所有错误均通过 `DomainError` 抛出，附带机器可读的 `code`、中文 `message` 与可选 `detail`。

## 项目结构

`moist_air.py` 位于 `backend/app/core/` 之下，与同目录的 `dry_air.py`、`steam.py`、`refrigerant.py`、`water_pipe.py` 并列，共同被 `state.py` 统一调度；API 层通过 `api/v1/routes.py` 暴露 REST 入口。

```mermaid
graph TB
    subgraph "API 层"
        ROUTES["routes.py<br/>/state_point POST"]
        SCHEMAS["schemas.py<br/>StatePointRequest"]
    end

    subgraph "核心核心"
        STATE["state.py<br/>统一状态点调度"]
        MOIST["moist_air.py<br/>湿空气物性"]
        ERRORS["errors.py<br/>DomainError / require"]
        FLUID["fluid.py<br/>air_properties"]
        COOLPROP["coolprop_rt.py<br/>CP (延迟加载)"]
    end

    subgraph "验证与校验"
        CSV["docs/validation/moist_air.csv"]
        TESTS["tests/test_moist_air.py"]
        SCRIPT["scripts/validate.py"]
    end

    ROUTES --> STATE
    ROUTES --> MOIST
    STATE --> MOIST
    STATE --> COOLPROP
    MOIST --> ERRORS
    MOIST --> FLUID
    TESTS --> MOIST
    SCRIPT --> MOIST
    SCRIPT --> CSV
```

**图表来源**
- [routes.py:10-61](file://backend/app/api/v1/routes.py#L10-L61)
- [state.py:1-10](file://backend/app/core/state.py#L1-L10)
- [moist_air.py:1-12](file://backend/app/core/moist_air.py#L1-L12)
- [errors.py:1-28](file://backend/app/core/errors.py#L1-L28)

**章节来源**
- [moist_air.py:1-12](file://backend/app/core/moist_air.py#L1-L12)
- [state.py:1-10](file://backend/app/core/state.py#L1-L10)

## 核心组件

`moist_air.py` 的关键可调用实体如下：

| 符号 | 类型 | 职责 |
| --- | --- | --- |
| `saturation_pressure_pa(t_c)` | 函数 | Hyland-Wexler 饱和水汽压（Pa），t≥0 用水平面，t≤0 用冰面 |
| `humidity_ratio_from_pv(pv_pa, p_pa)` | 函数 | 由水蒸气分压力求含湿量 |
| `_saturation_humidity_ratio(t_c, p_pa)` | 函数 | 饱和含湿量（内部使用，压力接近大气压时截断） |
| `pv_from_humidity_ratio(w, p_pa)` | 函数 | 由含湿量求水蒸气分压力 |
| `enthalpy_jkg(t_c, w)` | 函数 | 湿空气比焓（J/kg 干空气，基准 0℃ 干空气 + 0℃ 饱和水） |
| `specific_volume(t_c, w, p_pa)` | 函数 | 湿空气比容（m³/kg 干空气） |
| `wet_bulb_c(t_c, w, p_pa)` | 函数 | 干球 + 含湿量 → 湿球温度（℃） |
| `dew_point_c(w, p_pa)` | 函数 | 含湿量 → 露点温度（℃），w=0 返回 None |
| `_temperature_from_saturation_pressure(pv_pa)` | 函数 | 饱和水汽压 → 温度（℃） |
| `_w_from_constraint(t_c, key, value, p_pa)` | 函数 | 给定 t 时由另一参数直接求含湿量 |
| `_bisect_t(func, lo, hi)` | 函数 | 二分法求根（带网格初值扫描） |
| `_t_from_h_and_w(h_jkg, w)` | 函数 | 由比焓与含湿量回推干球温度 |
| `_solve(pair, a, b, p_pa)` | 函数 | 根据参数对路由到具体求解分支 |
| `state_point(pair, a, b, p_pa)` | 函数 | 主入口：双参求解 → 输出 dict |
| `reverse_temperature(h_jkg, other, other_value, p_pa)` | 函数 | FR-302 反查 |

**章节来源**
- [moist_air.py:1-20](file://backend/app/core/moist_air.py#L1-L20)
- [moist_air.py:24-115](file://backend/app/core/moist_air.py#L24-L115)
- [moist_air.py:117-200](file://backend/app/core/moist_air.py#L117-L200)
- [moist_air.py:201-374](file://backend/app/core/moist_air.py#L201-L374)

## 架构总览

下图展示从前端请求到湿空气计算的端到端调用链，以及它与 CoolProp 和 `fluid.air_properties` 的协作边界。

```mermaid
sequenceDiagram
    participant FE as "前端界面"
    participant API as "routes.py /state_point"
    participant ST as "state.py state_point"
    participant MA as "moist_air.state_point"
    participant SOL as "_solve"
    participant CP as "coolprop_rt.CP"

    FE->>API: POST medium="moist_air", pair=["t","rh"], values={t,rh}
    API->>ST: state_point("moist_air", pair, values)
    ST->>MA: state_point(pair, a, b, p_pa)
    MA->>SOL: _solve(pair, a, b, p_pa)
    SOL-->>MA: {"t_c","w","p_pa"}
    MA->>MA: 计算 ps,pv,ws,rh,h,v,tw,tdp
    MA-->>API: 状态点 dict
    API-->>FE: 响应 JSON

    Note over CP: 制冷剂/蒸汽路径才调用 CP.PropsSI<br/>湿空气路径不调用 CoolProp
```

**图表来源**
- [routes.py:39-61](file://backend/app/api/v1/routes.py#L39-L61)
- [state.py:193-215](file://backend/app/core/state.py#L193-L215)
- [moist_air.py:297-338](file://backend/app/core/moist_air.py#L297-L338)
- [coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)

### 与 CoolProp、fluid.air_properties 的协作关系

| 对比项 | moist_air.py | coolprop_rt.CP | fluid.air_properties |
| --- | --- | --- | --- |
| 是否导入 CoolProp | ❌ 不导入，纯 Python | ✅ 延迟加载 `CoolProp.CoolProp` | ❌ 不导入 |
| 适用介质 | 湿空气（干空气 + 水蒸气混合） | 制冷剂、水/蒸汽 | 干空气物性（密度、黏度、导热系数） |
| 启动开销 | 零（无 C 扩展） | 约 0.8 s，后台预热 | 零 |
| 典型调用者 | `state.py` 中 `medium == "moist_air"` 分支 | `state.py` 中制冷剂/蒸汽分支 | `duct.py`、`local_loss.py`、`dry_air.py` 用于 ρ 估算 |

关键点：**湿空气模块完全不依赖 CoolProp**，因此首屏接口（`/meta`、`/health`、风管、湿空气）不会触发物性库导入，避免抢占 GIL。制冷剂与蒸汽路径才走 `state._refrigerant_state` → `CP.PropsSI`；风管与局部阻力则走 `fluid.air_properties`（理想气体 + Sutherland 公式）。两者口径相近但并非同一实现——`fluid.R_DA = 287.05` 与 `moist_air.R_DA = 287.042` 有微小差异，已在交叉验证报告中量化。

**章节来源**
- [moist_air.py:1-12](file://backend/app/core/moist_air.py#L1-L12)
- [coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)
- [fluid.py:1-40](file://backend/app/core/fluid.py#L1-L40)
- [state.py:5-10](file://backend/app/core/state.py#L5-L10)
- [test_dry_air.py:52-56](file://backend/tests/test_dry_air.py#L52-L56)

## 详细组件分析

### 两参数状态点求解（`_solve` 与 `state_point`）

两参数求解的主流程分为三步：
1. **约束解析**：由 `k1,k2` 与值 `a,b` 先判定哪个是 t/w/tdp/h/rh/pv，再通过 `_w_from_constraint` 或逆运算得到含湿量 `w` 与干球温度 `t_c`。
2. **物理一致性检查**：温度必须落在 `T_MIN(-60) ~ T_MAX(100)` ℃，含湿量 `w ≥ 0`。
3. **输出构造**：计算全部导出字段并附加警告。

支持的参数组合覆盖 18 对（见 `MEDIA.moist_air.pairs`），其中部分组合由显式分支处理，其余由 `_solve` 中的 `else` 分支统一拒绝。

```mermaid
flowchart TD
    Start(["state_point 调用"]) --> CheckP["校验 p_pa >= 5 kPa"]
    CheckP --> Solve["_solve(pair, a, b, p_pa)"]
    Solve --> Route{"参数对中是否含 t ?"}
    Route -->|是| ByT["已知 t → _w_from_constraint 求 w"]
    Route -->|否| ContW{"是否含 w ?"}
    ContW -->|是| FromW["已知 w → 反解 t（h/tw/rh 分支）"]
    ContW -->|否| ContDP{"是否含 tdp ?"}
    ContDP -->|是| FromDP["tdp → w → 再解 t"]
    ContDP -->|否| ContH{"是否含 h ?"}
    ContH -->|是| FromH["h 与 rh/tw/pv 组合求解"]
    ContH -->|否| ContPair{"rh+pv 或 pv+tw ?"}
    ContPair -->|是| Direct["直接解析"]
    ContPair -->|否| Reject["抛出 PARAM_COMBINATION_UNSUPPORTED"]
    ByT --> RangeCheck["校验 t ∈ [-60,100], w >= 0"]
    FromW --> RangeCheck
    FromDP --> RangeCheck
    FromH --> RangeCheck
    Direct --> RangeCheck
    RangeCheck --> Build["构造输出 dict"]
    Build --> Warn{"rh > 100% ?"}
    Warn -->|是| OverSat["加入过饱和警告"]
    Warn -->|否| NextWarn{"rh > 95% ?"}
    NextWarn -->|是| NearSat["加入接近饱和警告"]
    NextWarn -->|否| End(["返回结果"])
```

**图表来源**
- [moist_air.py:215-296](file://backend/app/core/moist_air.py#L215-L296)
- [moist_air.py:297-338](file://backend/app/core/moist_air.py#L297-L338)

**关键校验点**
- `PARAM_UNKNOWN`：参数不在 `PARAMS` 内。
- `PARAM_DUPLICATE`：两个参数相同。
- `PARAM_REDUNDANT`：`{tdp,w}`、`{tdp,pv}`、`{w,pv}` 互不独立。
- `STATE_OUT_OF_RANGE`：解出温度超出 -60~100 ℃。
- `HUMIDITY_RATIO_NEGATIVE`：解出负含湿量。
- `PRESSURE_OUT_OF_RANGE`：`p_pa < 5000 Pa`。

### 输入键值约定与 SI 单位

| 短键 | 含义 | SI 单位 | 说明 |
| --- | --- | --- | --- |
| `t` | 干球温度 | ℃ | 内部变量名 |
| `tw` | 湿球温度 | ℃ | 需满足 `tw ≤ t` |
| `tdp` | 露点温度 | ℃ | 含湿量为 0 时无定义 |
| `rh` | 相对湿度 φ | % | 允许 0~200%，>100% 按过饱和处理 |
| `w` | 含湿量 d | kg/kg（常读为 g/kg） | 必须 ≥ 0 |
| `h` | 比焓 | J/kg（注意不是 kJ/kg） | 基准 0℃ 干空气 + 0℃ 饱和水 |
| `pv` | 水蒸气分压力 | Pa | 必须 0 < pv < p_pa |

参数标签常量 `PARAM_LABELS` 提供面向用户的中文名称映射，冗余组合由 `REDUNDANT_PAIRS` 保护。

**章节来源**
- [moist_air.py:14-20](file://backend/app/core/moist_air.py#L14-L20)
- [moist_air.py:155-200](file://backend/app/core/moist_air.py#L155-L200)

### 输出 dict 字段及物理意义

`state_point` 返回的字典包含以下关键字段（除 `pair`, `reference`, `warnings`, `source` 外均为数值）：

| 字段名 | 单位 | 物理意义 |
| --- | --- | --- |
| `t_k` | K | 干球温度 |
| `tw_k` | K | 湿球温度 |
| `tdp_k` | K 或 None | 露点温度（w=0 时为 None） |
| `rh_pct` | % | 相对湿度 φ |
| `w_kgkg` | kg/kg | 含湿量 d |
| `h_jkg` | J/kg | 比焓 |
| `pv_pa` | Pa | 水蒸气分压力 |
| `ps_pa` | Pa | 当前温度下的饱和水汽压 |
| `v_m3kg` | m³/kg | 比容 |
| `rho_kgm3` | kg/m³ | 密度 = `(1+w)/v` |
| `ws_kgkg` | kg/kg | 饱和含湿量 |
| `degree_of_saturation_pct` | % | 饱和度 = `100*w/ws`，ws=0 时为 None |
| `phase` | str | `"未饱和湿空气"` / `"饱和湿空气"` / `"过饱和湿空气"` |
| `p_pa` | Pa | 输入的大气压 |
| `reference` | dict | 基准描述（`name`、`description`） |
| `warnings` | list[str] | 过饱和 / 接近饱和提示 |
| `source` | str | 引用来源字符串 |

`phase` 划分规则：`rh ≥ 99.999` → 饱和；`rh > 100` → 过饱和；其余 → 未饱和。

**章节来源**
- [moist_air.py:297-338](file://backend/app/core/moist_air.py#L297-L338)

### 含湿量 w 计算公式与饱和水汽压求法

- **饱和水汽压**：`saturation_pressure_pa(t_c)` 使用 Hyland-Wexler 经验式，t≥0 时取水平面表达式，t≤0 时取冰面表达式，输入范围 -100~200 ℃，超限抛 `MOISTAIR_T_OUT_OF_RANGE`。
- **含湿量 ↔ 分压力**：`w = 0.621945·pv/(p_pa - pv)`，`pv = p_pa·w/(0.621945 + w)`；`w≥0` 且 `pv < p_pa` 均经 `require` 校验。
- **饱和含湿量截断**：当饱和压接近或超过大气压时用 `min(ps, 0.999999·p_pa)` 防除零。
- **比焓**：`h = (1.006·t_c + w·(2501.0 + 1.86·t_c)) * 1000.0`（J/kg）。
- **比容**：`v = R_DA·(t_c + 273.15)·(1 + RWV·w) / p_pa`。

**章节来源**
- [moist_air.py:22-115](file://backend/app/core/moist_air.py#L22-L115)

### 露点反查

`dew_point_c(w, p_pa)` 由 `w` 算出 `pv`，然后在 [-100, 150] 区间做二分搜索使饱和压逼近该 `pv`；若 `w ≤ 0` 直接返回 `None`。底层逻辑复用 `_temperature_from_saturation_pressure`。

**章节来源**
- [moist_air.py:117-144](file://backend/app/core/moist_air.py#L117-L144)

### 相对湿度 φ 上限校验与冷凝提示

`state_point` 计算完 `rh` 后给出两类提示：
- `rh > 100% + ε`：追加提示 `"过饱和（φ > 100%），将结露；相对湿度按过饱和水蒸气计算"`，并标记 phase 为 `"过饱和湿空气"`。
- `rh > 95%`：追加提示 `"接近饱和，注意结露风险"`。

测试用例 `test_supersaturated_warning` 用 `rh=120` 验证该行为。

**章节来源**
- [moist_air.py:300-320](file://backend/app/core/moist_air.py#L300-L320)
- [test_moist_air.py:54-57](file://backend/tests/test_moist_air.py#L54-L57)

### 湿球迭代算法细节

`wet_bulb_c` 的实现要点：

| 项目 | 取值 |
| --- | --- |
| 算法 | 不动点形式残差方程 + 二分（退化为二分而非牛顿） |
| 收敛阈值 | `abs(fm) < 1e-9` 或 `hi - lo < 1e-4` |
| 最大迭代次数 | 100 次 |
| 初值区间 | `[max(T_MIN - 30, t_c - 60), t_c]` |
| 特殊判 | 若 `w ≥ ws(t_c, p_pa)` 直接返回 `t_c` |
| 分段 | tw ≥ 0 用 `(2501 - 2.326·tw)` 系数的残差；tw < 0 用 `(2830 - 0.24·tw)` 系数的残差 |
| 越界兜底 | 循环结束后返回 `(lo + hi)/2` |

对于 `h` 与 `tw` 的组合、`rh` 与 `tw` 的组合、`pv` 与 `tw` 的组合，均通过 `_bisect_t(lambda tt: wet_bulb_c(tt, ..., p_pa) - tw)` 外层包一层二分求根。

**章节来源**
- [moist_air.py:76-115](file://backend/app/core/moist_air.py#L76-L115)
- [moist_air.py:155-172](file://backend/app/core/moist_air.py#L155-L172)

### 通用二分求根 `_bisect_t`

- 先用 `(lo, hi)` 端点判断 `flo·fhi > 0`；若是，则在 `[-60, 100]` 内按 400 段网格扫描找变号区间。
- 找不到变号区间则抛 `STATE_UNSOLVABLE`（`"给定参数组合在合理范围内无解"`）。
- 主循环最多 120 次，精度 `abs(fm) < 1e-10` 或 `hi - lo < 1e-6`。

**章节来源**
- [moist_air.py:193-215](file://backend/app/core/moist_air.py#L193-L215)

### 反查 `reverse_temperature`（FR-302）

以 800 步网格扫描 `t ∈ [-60, 100]`，对每一点计算 `enthalpy_jkg(t, w(t)) - h_jkg` 并检测变号，找到变号区间后用 `_bisect_t` 精定位，再调用 `state_point(("t","h"), ...)` 产出状态点。重复解去重精度 0.01 K。若无解，尝试端点 `T_MIN` / `T_MAX`。

支持 `other ∈ {"w","rh","tdp","pv"}`，非法参数抛 `PARAM_UNKNOWN`。

**章节来源**
- [moist_air.py:340-374](file://backend/app/core/moist_air.py#L340-L374)

### 典型调用示例

**REST 方式（POST `/api/v1/state_point`）**：`medium="moist_air"`，`pair=["t","rh"]`，`values={"t": 293.15, "rh": 50}`，`p_atm_pa=101325.0`。请求体结构由 `schemas.StatePointRequest` 描述。

**Python 内核直调**：`ma.state_point(("t", "rh"), 20.0, 50.0)` 返回完整状态点；或 `ma.reverse_temperature(h_jkg, "rh", 50.0)` 进行反查。

**CLI**：`python backend/cli.py state --medium moist_air --pair t rh --set t=298.15 --set rh=60`。

**测试断言**：`test_state_20c_50rh` 校验 `w_kgkg≈0.0072617`、`h_jkg≈38552`、`tw≈13.8`、`tdp≈9.27`、`v≈0.8402`、`ρ≈1.1989`、phase=`未饱和湿空气`。

**章节来源**
- [test_moist_air.py:17-33](file://backend/tests/test_moist_air.py#L17-L33)
- [routes.py:39-61](file://backend/app/api/v1/routes.py#L39-L61)
- [schemas.py:18](file://backend/app/api/v1/schemas.py#L18)
- [test_api.py:60-65](file://backend/tests/test_api.py#L60-L65)

## 依赖关系分析

```mermaid
graph LR
    ERR["errors.DomainError"] --> MA["moist_air"]
    REQ["errors.require"] --> MA
    FLUID["fluid.air_properties"] -.->|不直接依赖| MA
    MA -.->|仅读取常数| FLUID
    CP["coolprop_rt.CP"] -.->|仅在 state.py 其他分支| MA
    ST["state.py"] --> MA
    ST --> CP
    ST --> FLUID
    RT["routes.py"] --> ST
    RT --> MA
    CSV["moist_air.csv"] --> SCRIPT["scripts/validate.py"]
    SCRIPT --> MA
```

**图表来源**
- [errors.py:1-28](file://backend/app/core/errors.py#L1-L28)
- [moist_air.py:1-12](file://backend/app/core/moist_air.py#L1-L12)
- [state.py:1-10](file://backend/app/core/state.py#L1-L10)
- [routes.py:10](file://backend/app/api/v1/routes.py#L10)

**耦合与内聚特征**
- 模块只向内依赖 `errors`，向外无其他模块耦合，内聚性高。
- 与 `fluid.air_properties` 无直接 import，仅在概念上与干空气模型共用相似物性口径（R_DA 常数略有差异）。
- 与 `coolprop_rt` 完全解耦；后者只在制冷剂/蒸汽路径被 `state.py` 触发。
- 主要消费者是 `state.py`（调度）与 `routes.py`（REST 转发）。

**潜在环路与瓶颈**
- 无循环依赖。
- 最重操作为饱和压 `exp(log_p)` 与嵌套二分，单次 `state_point` 调用可能触发数十次 `saturation_pressure_pa`；在批量求解场景应缓存中间值（`validate.py` 已如此组织）。

**章节来源**
- [moist_air.py:1-12](file://backend/app/core/moist_air.py#L1-L12)
- [state.py:1-10](file://backend/app/core/state.py#L1-L10)
- [coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)

## 性能考量

- **零冷启动成本**：`moist_air.py` 不含 C 扩展导入，`import` 即完成；与 `coolprop_rt` 的 0.8 s 预热形成鲜明对照。
- **迭代成本可控**：`wet_bulb_c` 最多 100 次迭代、二分步长指数收敛；`_bisect_t` 最多 120 次；`dew_point_c` 固定 120 次二分。总体单点计算毫秒级。
- **安全边界截断**：饱和含湿量对 `p_pa - pv` 做 `0.999999·p_pa` 上界限制，避免因数值漂移导致除零与无穷大。
- **网格初值策略**：`_bisect_t` 在无法判定端点异号时回退至 400 段网格扫描，保证在广域内定位根区间，代价是一次 O(n) 评估。
- **建议**：大批量求点时（如 CSV 校验脚本）应避免重复构造 lambda 闭包内的 `pv_from_humidity_ratio` / `saturation_pressure_pa` 调用，必要时在外层缓存。

[本节为一般性指导，不直接分析具体代码文件]

## 故障排查指南

| 现象 | 错误码 | 原因 | 处理方式 |
| --- | --- | --- | --- |
| 温度超限 | `MOISTAIR_T_OUT_OF_RANGE` | `saturation_pressure_pa` 输入小于 -100 或大于 200 ℃ | 校准传感器量程 |
| 分压为负 | `PV_NEGATIVE` | 含湿量或输入不合理 | 检查含湿量换算 |
| 分压大于大气压 | `PV_ABOVE_PRESSURE` | 输入 `pv ≥ p_pa` | 重新检查测压仪表 |
| 含湿量负值 | `HUMIDITY_RATIO_NEGATIVE` / `HUMIDITY_RATIO_OUT_OF_RANGE` | w<0 或 w>1 | 修正输入 |
| 相对湿度超范围 | `RH_OUT_OF_RANGE` | `rh` 不在 0~200% | 修正相对湿度 |
| 湿球高于干球 | `TW_ABOVE_T` | `tw > t + 1e-6` | 检查温感探头 |
| 参数未知 | `PARAM_UNKNOWN` | 键不在 `PARAMS` | 改用 t/tw/tdp/rh/w/h/pv |
| 参数重复 | `PARAM_DUPLICATE` | 两个参数同名 | 更换第二个参数 |
| 参数冗余 | `PARAM_REDUNDANT` | `{tdp,w}`、`{tdp,pv}`、`{w,pv}` | 换一组独立参数 |
| 组合不支持 | `PARAM_COMBINATION_UNSUPPORTED` | 未在分支内列出 | 查阅 `MEDIA.moist_air.pairs` |
| 范围外无解 | `STATE_UNSOLVABLE` | 网格扫描未见变号 | 放宽范围或换参数 |
| 温度结果超限 | `STATE_OUT_OF_RANGE` | 解出 t ∉ [-60,100] | 输入本身不可解 |
| 压力过低 | `PRESSURE_OUT_OF_RANGE` | `p_pa < 5000 Pa` | 修正海拔换算 |

调试建议：
- 捕获 `DomainError` 后读取 `e.code`、`e.message`、`e.detail`，便于前端翻译与字段定位。
- 使用 `pytest.raises(DomainError)` 包裹可疑调用（`test_moist_air.py` 已示范）。
- 通过 `state_point(...).get("warnings")` 观察相态预警，快速发现过饱和 / 近饱和情况。

**章节来源**
- [errors.py:1-28](file://backend/app/core/errors.py#L1-L28)
- [moist_air.py:22-115](file://backend/app/core/moist_air.py#L22-L115)
- [moist_air.py:215-296](file://backend/app/core/moist_air.py#L215-L296)
- [test_moist_air.py:59-61](file://backend/tests/test_moist_air.py#L59-L61)

## 结论

`moist_air.py` 是一个**纯 Python、零依赖、高精度**的湿空气物性求解模块：
- 以 Hyland-Wexler 饱和压为基础，实现了完整的双参状态点求解与 FR-302 反查；
- 内部变量统一为 ℃，输出统一补充 K 与全套导出量，并给出过饱和/近饱和预警；
- 通过 `DomainError` 提供一致的错误语义，错误码可直接映射到前端文案；
- 与 CoolProp 解耦，确保首屏无需等待物性库加载；与 `fluid.air_properties` 各自独立但在物理口径上保持一致。

在实际工程中，推荐优先使用 `t + rh` 作为用户输入（`pair=「t,rh」`），因其物理直观且数值稳定；需要工程侧校验时可使用 `docs/validation/moist_air.csv` 与 `scripts/validate.py` 生成回归基线。

[本节为总结性内容，不直接分析具体代码文件]

## 附录

### 数值锚点文件 `docs/validation/moist_air.csv` 字段说明与覆盖率

| 列名 | 含义 | 单位 | 备注 |
| --- | --- | --- | --- |
| `t_c` | 干球温度 | ℃ | 输入条件 |
| `rh_pct` | 相对湿度 φ | % | 输入条件 |
| `w_calc_gkg` | 计算出的含湿量 | g/kg | 由 `state_point((t,rh)).w_kgkg * 1000` |
| `w_ref_gkg` | 参考含湿量 | g/kg | ASHRAE 湿空气表取值 |
| `h_calc_kjkg` | 计算出的比焓 | kJ/kg | `h_jkg / 1000` |
| `h_ref_kjkg` | 参考比焓 | kJ/kg | ASHRAE 表值 |
| `tdp_calc_c` | 计算露点 | ℃ | `dew_point_c` 或从 `state_point.tdp_k` |
| `tdp_ref_c` | 参考露点 | ℃ | ASHRAE 表值 |
| `tw_calc_c` | 计算湿球 | ℃ | `wet_bulb_c` 或从 `state_point.tw_k` |
| `tw_ref_c` | 参考湿球 | ℃ | ASHRAE 表值 |
| `source` | 数据出处 | — | `ASHRAE 湿空气表 / h-d 图锚点` |
| `page` | 来源页码 | — | 留空待填 |

**覆盖率**：文件中每条行记录覆盖 `(t_c, rh_pct)` 这一组输入，分别断言 `w_kgkg`、`h_jkg`、`tdp_k`、`tw_k` 四项输出与参考值的偏差。`scripts/validate.py` 的 `moist_air.csv` 与 `moist_air_cross_haprops.csv` 写入逻辑分别围绕 `moist_air.state_point((t, rh), t, rh)` 展开，覆盖含湿量、焓、露点、湿球四个物理量的回归比对。

**注意事项**：
- 含湿量与焓的单位转换（kg↔g，J↔kJ）容易出错，核对时应留意 `w_calc_gkg = w_kgkg * 1000`、`h_calc_kjkg = h_jkg / 1000` 两处换算。
- `w_ref_gkg`、`h_ref_kjkg` 等参考列为三位有效数字级别，断言容差通常取 `abs=...` 而非相对误差。
- 新增温度-湿度锚点时应同步更新 `scripts/validate.py` 的数据模板与断言。

**章节来源**
- [moist_air.csv:1-5](file://docs/validation/moist_air.csv#L1-L5)
- [validate.py:353-426](file://scripts/validate.py#L353-L426)
- [validate.py:653-669](file://scripts/validate.py#L653-L669)

### 单元测试与一致性用例索引

| 用例 | 关注点 | 所在文件 |
| --- | --- | --- |
| `test_saturation_pressure_reference_values` | Hyland-Wexler 饱和压参考值 | `test_moist_air.py` |
| `test_state_20c_50rh` | 20℃/50% 全量输出 | `test_moist_air.py` |
| `test_ashrae_example_40c_20wb` | t+tw 案例 | `test_moist_air.py` |
| `test_pair_consistency` | 18 对参数一致性 | `test_moist_air.py` |
| `test_supersaturated_warning` | 过饱和预警 | `test_moist_air.py` |
| `test_redundant_pair_rejected` | 冗余参数拒收 | `test_moist_air.py` |
| `test_reverse_lookup` | 反查单解 | `test_moist_air.py` |
| `test_low_pressure_allowed` | 低大气压 | `test_moist_air.py` |
| `test_invalid_temperature` | 温度超限异常 | `test_moist_air.py` |
| `test_moist_air_same_state_different_pairs` | 不同参数对求同态 | `test_consistency.py` |
| `test_state_moist_air` | API 层级请求 | `test_api.py` |

**章节来源**
- [test_moist_air.py:1-80](file://backend/tests/test_moist_air.py#L1-L80)
- [test_consistency.py:32-35](file://backend/tests/test_consistency.py#L32-L35)
- [test_api.py:60-65](file://backend/tests/test_api.py#L60-L65)