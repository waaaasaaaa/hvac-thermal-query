# 蒸汽模块（steam.py）

<cite>
**本文引用的文件**
- [backend/app/core/steam.py](file://backend/app/core/steam.py)
- [backend/app/core/state.py](file://backend/app/core/state.py)
- [backend/app/core/errors.py](file://backend/app/core/errors.py)
- [docs/validation/steam_cross_iapws.csv](file://docs/validation/steam_cross_iapws.csv)
- [docs/validation/steam_if97.csv](file://docs/validation/steam_if97.csv)
- [requirements-dev.txt](file://requirements-dev.txt)
- [backend/tests/test_steam.py](file://backend/tests/test_steam.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构中的位置](#项目结构中的位置)
3. [核心公开函数与 SI 单位约定](#核心公开函数与-si-单位约定)
4. [IAPWS-IF97 分区选择与边界](#iapws-if97-分区选择与边界)
5. [饱和表生成 saturation_table](#饱和表生成-saturation_table)
6. [库依赖版本约束](#库依赖版本约束)
7. [跨 iapws 库一致性校验方法](#跨-iapws-库一致性校验方法)
8. [错误边界与 DomainError](#错误边界与-domainerror)
9. [调用示例与返回值结构](#调用示例与返回值结构)
10. [在 state.py 中 water / steam 两条分派路径的复用方式](#在-statepy-中-water--steam-两条分派路径的复用方式)
11. [故障排查指南](#故障排查指南)
12. [结论](#结论)

## 引言

`backend/app/core/steam.py` 提供水与水蒸气的 IAPWS-IF97 热力学性质服务，是暖通热力参数查询系统的热力内核之一。它在两个层面发挥作用：

- 对外暴露 `tsat`、`psat`、`saturation_at_pressure`、`saturation_at_temperature`、`saturation_table`、`state_pt`、`state_ph`、`state_tx` 等函数，供上层业务和接口使用；
- 对内被 `state.py` 的水/蒸汽分派逻辑复用，成为湿空气、干空气、制冷剂之后又一类介质的统一状态点后端。

该模块不直接实现 IF97 区域方程，而是通过 `coolprop_rt.CP` 调用 CoolProp 8.1.0 的 `IF97::Water` 后端。这样既获得工程级精度，又保持与参考数据可对比、可审计的可追溯性。

## 项目结构中的位置

```mermaid
graph TB
    subgraph "app.core"
        Steam["steam.py<br/>水/蒸汽 IF97 服务"]
        State["state.py<br/>介质统一入口"]
        Errors["errors.py<br/>DomainError 与 require"]
        CP["coolprop_rt.py<br/>CP = CoolProp 封装"]
    end

    subgraph "验证数据"
        Cross["steam_cross_iapws.csv<br/>与 iapws 独立实现的对照值"]
        If97["steam_if97.csv<br/>IF97 官方校验值"]
    end

    Tests["test_steam.py<br/>覆盖区间、饱和表、异常域"]

    State --> Steam
    Steam --> CP
    Steam --> Errors
    Tests --> Steam
    Tests --> Errors
    Cross -. "开发与回归校验用" .-> Steam
    If97 -. "基准值" .-> Steam
```

**图表来源**
- [backend/app/core/steam.py:1-30](file://backend/app/core/steam.py#L1-L30)
- [backend/app/core/state.py:1-20](file://backend/app/core/state.py#L1-L20)
- [backend/app/core/errors.py:1-28](file://backend/app/core/errors.py#L1-L28)

**本节来源**
- [backend/app/core/steam.py:1-30](file://backend/app/core/steam.py#L1-L30)
- [backend/app/core/state.py:1-20](file://backend/app/core/state.py#L1-L20)

## 核心公开函数与 SI 单位约定

### 常量与适用范围

| 名称 | 含义 | 值 | 单位 |
|---|---|---|---|
| `T_MIN_K` | 温度下界 | 273.16 | K |
| `T_MAX_K` | 温度上界 | 1073.15 | K |
| `P_MIN_PA` | 压力下界 | 611.657 | Pa |
| `P_MAX_PA` | 压力下界上限 | 100.0e6 | Pa |
| `P_CRIT_PA` | 临界压力 | 22.064e6 | Pa |
| `T_CRIT_K` | 临界温度 | 647.096 | K |
| `FLUID` | CoolProp 流体名 | `IF97::Water` | — |
| `REFERENCE` | 焓熵基准说明 | 三相点饱和液为基准 | — |
| `SOURCE` | 来源说明 | CoolProp 8.1.0 IF97 后端 | — |

所有输入必须显式传入 SI 值：温度开尔文、压力帕斯卡、比焓 J/kg、比容 m³/kg。若上层传入的是 kPa、℃ 或 MPa，应先完成单位换算再调用本模块。

### tsat(p_pa)

`def tsat(p_pa: float) -> float`

由压力求饱和温度。先校验压力范围，再要求严格低于临界压力；否则抛出 `STEAM_ABOVE_CRITICAL`。内部以 `Q = 0` 即饱和液线计算温度。

适用域：`P_MIN_PA ≤ p_pa < P_CRIT_PA`。超出此范围不会返回正常数值，而是抛出领域错误。

### state_pt(p_pa, t_k)

`def state_pt(p_pa: float, t_k: float) -> dict`

由压力与温度确定全部热力学性质。它调用 `CP.PhaseSI` 做相区判定，并用密度、比焓、比熵与定压比热共同构成返回值。当压力低于临界压力且温度接近饱和温度时，还会附加接近饱和线的警告和 `t_sat_k`。

### state_ph(p_pa, h_jkg)

`def state_ph(p_pa: float, h_jkg: float) -> dict`

由压力与比焓反解温度、比容、熵、相区和干度。对于两相区，它基于同压下的 `h_f` 与 `h_g` 计算质量分数 `x`；`x` 位于 `(0, 1)` 之间时为“两相”，等于上下端点时为“饱和液”或“饱和汽”，否则按实际温度相对于饱和温度判为“过热汽”或“过冷液”。

### state_tx(t_k, x)

`def state_tx(t_k: float, x: float) -> dict`

由温度与干度构造两相状态。它首先校验温度范围，再校验 `x ∈ [0, 1]`，然后取得该温度下的饱和压力与气、液侧比容与比焓，并按线性混合法得到当前状态的 `v_m3kg`、`rho_kgm3`、`h_jkg`、`s_jkgk`。其返回值恒为“两相”。

### SI 单位与返回值键一览

下表总结三个主函数的常用字段；所有数值均以 SI 给出，因此除 `p_pa` 外其他键均不应乘以千倍换算。

| 键 | 类型 | 含义 | 单位 |
|---|---|---|---|
| `medium` | str | 固定为 `"steam"` | — |
| `p_pa` | float | 压力 | Pa |
| `t_k` | float | 温度 | K |
| `t_sat_k` | float | 饱和温度 | K |
| `phase` | str | 中文相标签 | — |
| `v_m3kg` | float | 比容 | m³/kg |
| `rho_kgm3` | float | 密度 | kg/m³ |
| `h_jkg` | float | 比焓 | J/kg |
| `s_jkgk` | float | 比熵 | J/(kg·K) |
| `cp_jkgk` | float | 定压比热 | J/(kg·K) |
| `x` | float | 两相质量分数，范围通常为 0 至 1 | — |
| `reference` | dict | 基准源元数据 | — |
| `source` | str | 数值来源说明 | — |
| `warnings` | list[str] | 可选警示信息 | — |

`state_pt` 特有 `cp_jkgk`；`state_ph` 无 `cp_jkgk`；`state_tx` 无 `cp_jkgk` 但会补写 `p_pa`、`t_sat_k`、`x` 及两相相关量。饱和表行则采用一组专用列，详见下一节。

**本节来源**
- [backend/app/core/steam.py:16-216](file://backend/app/core/steam.py#L16-L216)
- [backend/app/core/errors.py:10-28](file://backend/app/core/errors.py#L10-L28)

## IAPWS-IF97 分区选择与边界

IAPWS-IF97 将水物性划分为五个区域，并辅以若干过渡曲线与补充公式。该模块并不显式选择 Region 编号，而是把分区决策交给 CoolProp 的 IF97 后端，自身聚焦于输入校验、边界判断与结果包装。

| IF97 区域 | 典型物理含义 | 本模块如何感知 |
|---|---|---|
| Region 1 | 高压低温液态压缩水 | 由 `PhaseSI` 识别为 `liquid` |
| Region 2 | 低压高温水蒸气 | 由 `PhaseSI` 识别为 `gas` |
| Region 3 | 超临界与近临界稠密流体 | 由 `PhaseSI` 识别为 `supercritical_gas` 或 `supercritical_liquid` |
| Region 4 | 饱和线与过冷线公式 | `tsat`、`psat`、`saturation_at_*` 走此区 |
| Region 5 | 高温理想气体延伸 | 温度超过 800 ℃ 时已超出 `T_MAX_K`，不再受理 |

因此，“分区选择依据”在本模块体现为三层检查：

1. **温度域**：`_check_t` 要求 `273.16 K ≤ T ≤ 1073.15 K`；
2. **压力域**：`_check_p` 要求 `611.657 Pa ≤ P ≤ 100 MPa`；
3. **饱和域**：`tsat` 与 `psat` 要求严格小于临界值，避免在非温区的饱和线求解。

这些检查都在实际进入 CoolProp 前执行，使错误尽早发生并附带结构化 `detail`。

```mermaid
flowchart TD
    Start(["进入 steam 函数"]) --> CheckT["_check_t(t_k)"]
    CheckT --> CheckP["_check_p(p_pa)"]
    CheckP --> CriticalCheck{"是否低于临界压力？"}
    CriticalCheck -->|"否"| RaiseAbove["抛出 STEAM_ABOVE_CRITICAL"]
    CriticalCheck -->|"是"| CallProps["调用 IF97::Water 计算"]
    CallProps --> Success(["返回 SI 数值"])
    RaiseEnd(["抛出领域错误"])
    Success --> Success
```

**图表来源**
- [backend/app/core/steam.py:32-80](file://backend/app/core/steam.py#L32-L80)

**本节来源**
- [backend/app/core/steam.py:32-80](file://backend/app/core/steam.py#L32-L80)

## 饱和表生成 saturation_table

`def saturation_table(by: str, start: float, end: float, step: float, max_rows: int = 500) -> dict`

该函数用于 FR-601 所需的饱和水蒸气整表输出。参数含义如下：

| 参数 | 类型 | 含义 | 单位 |
|---|---|---|---|
| `by` | str | 沿温度还是压力排列 | `"temperature"` 或 `"pressure"` |
| `start` | float | 起始扫描值 | `by="temperature"` 时为 K |
| `end` | float | 终止扫描值 | `by="temperature"` 时为 K |
| `step` | float | 扫描步长 | 同 `start` |
| `max_rows` | int | 最大行数上限 | 默认 500 |

内部首先校验 `by` 取值、`step > 0`、`end > start`，并由此计算行数 `n`。若 `n` 超过 `max_rows`，抛出 `TABLE_TOO_LARGE`。随后循环 `n` 次：当 `by == "temperature"` 时使用 `saturation_at_temperature`，否则使用 `saturation_at_pressure`，并把每行的饱和热力学量拼装为字典。

返回结构为：

| 键 | 类型 | 说明 |
|---|---|---|
| `medium` | str | 固定为 `"steam"` |
| `by` | str | 记录当前扫描方向 |
| `rows` | list[dict] | 各温度/压力点的饱和属性 |
| `warnings` | list[str] | 预留扩展项，默认空列表 |
| `reference` | dict | 基准元数据 |
| `source` | str | 源码出处 |

每条 `row` 包含以下共 9 个物理列：

| 列 | 单位 | 含义 |
|---|---|---|
| `t_sat_k` | K | 饱和温度 |
| `p_sat_pa` | Pa | 饱和压力 |
| `v_f_m3kg` | m³/kg | 饱和液比容 |
| `v_g_m3kg` | m³/kg | 饱和汽比容 |
| `h_f_jkg` | J/kg | 饱和液比焓 |
| `h_g_jkg` | J/kg | 饱和汽比焓 |
| `r_jkg` | J/kg | 汽化潜热，等于 `h_g - h_f` |
| `s_f_jkgk` | J/(kg·K) | 饱和液比熵 |
| `s_g_jkgk` | J/(kg·K) | 饱和汽比熵 |

由于内部每行都调用 `saturation_at_temperature` 或 `saturation_at_pressure`，行内天然继承 `_sat_payload` 的附加字段，例如 `rho_f_kgm3`、`rho_g_kgm3` 以及临界区附近的 `warnings`。

适用域受 `saturation_at_*` 间接限制：

- `by="temperature"` 时，温度需落在 `[273.16, T_CRIT_K)`；
- `by="pressure"` 时，压力需落在 `[P_MIN_PA, P_CRIT_PA)`；
- 温度超过临界温度会产生临界区警告，但不会中断计算。

**本节来源**
- [backend/app/core/steam.py:82-140](file://backend/app/core/steam.py#L82-L140)

## 库依赖版本约束

开发期依赖声明为：

| 包 | 版本 | 用途 |
|---|---|---|
| pytest | ≥ 8 | 测试框架 |
| httpx | ≥ 0.27 | API 层与自动化测试通信 |
| pyinstaller | ≥ 6.10 | 桌面打包 |
| iapws | == 1.5.5 | **仅用于开发期与校验对照** |
| 生产运行时 | 见 `requirements.txt` | 不包含 iapws |

关键约束在于：`iapws==1.5.5` 出现在 `requirements-dev.txt` 而非运行依赖清单，说明它不参与应用服务启动。运行时真正负责 IAPWS-IF97 的是 `coolprop_rt.CP`，其版本号注释明确指向 CoolProp 8.1.0 与 IF97 后端。

这种分离带来两点效果：

- 正常运行时不会引入额外的 Python 版 IAPWS 实现，降低运行时依赖面；
- 开发时可冻结 `iapws 1.5.5`，用 `docs/validation/steam_cross_iapws.csv` 作为第三方独立参考，交叉验证 IF97 行为的一致性。

**本节来源**
- [requirements-dev.txt:1-6](file://requirements-dev.txt#L1-L6)
- [backend/app/core/steam.py:9-13](file://backend/app/core/steam.py#L9-L13)

## 跨 iapws 库一致性校验方法

`docs/validation/steam_cross_iapws.csv` 提供 `iapws 1.5.5` 独立实现生成的参照值，以便比较不同实现之间的数值漂移。该 CSV 的列定义如下：

| 列 | 含义 |
|---|---|
| `p_mpa` | 压力，兆帕 |
| `t_k` | 温度，开尔文 |
| `v_calc_m3kg` | 本仓库实现计算的比容 |
| `v_ref_m3kg` | iapws 1.5.5 参考比容 |
| `v_dev_pct` | 体积相对偏差百分比 |
| `h_calc_kjkg` | 本仓库实现计算的比焓 |
| `h_ref_kjkg` | iapws 1.5.5 参考比焓 |
| `h_dev_pct` | 比焓相对偏差百分比 |
| `source` | 数据来源描述 |
| `page` | 页面编号（可用于回溯报告） |

从已有记录可见，`vapour m3/kg` 与 `h kJ/kg` 两类偏差均为负数科学计数形式，量级处于 `10^-13` 至 `10^-14`。这属于双精度浮点与 IF97 实现间常见的舍入级别差异，不是物理误差。

校验过程可以抽象为以下步骤：

1. 读取 CSV，逐行解析 `p_mpa` 与 `t_k`；
2. 将压力转换为 Pa，并调用 `state_pt(p_pa, t_k)`；
3. 从返回结构中取出 `v_m3kg` 与 `h_jkg`；
4. 与 `v_ref_m3kg`、`h_ref_kjkg` 对比：
   - 体积使用 `v_calc_m3kg` 与 `v_ref_m3kg`；
   - 比焓先把 `h_calc_kjkg` 转换为 J/kg，再与 `h_ref_kjkg` 转换后的值对比；
5. 计算相对偏差，判断是否超过预设阈值；
6. 把 `source`、`page` 写入差异明细，便于定位原始用例页码；
7. 批量失败时用 `DomainError` 或测试断言报告，而不是静默忽略。

需要注意 CSV 中比焓列为 kJ/kg，而本模块返回值是 J/kg，比较时必须保持一致的量纲。此外，基准数据中的 `p_mpa` 只到几兆帕，未覆盖整个 `P_MAX_PA`；因此该对照表更适合作为“代表性工况”的正向检验，而不是全空间覆盖。

```mermaid
sequenceDiagram
    participant Test as "验证脚本"
    participant Csv as "steam_cross_iapws.csv"
    participant Steam as "steam.py"
    participant Props as "IF97::Water"

    Test->>Csv: 读入 p_mpa 与 t_k
    Test->>Steam: state_pt(p_pa, t_k)
    Steam->>Props: 计算 P/T 组合物性
    Props-->>Steam: v、h、s 等
    Steam-->>Test: SI 返回字典
    Test->>Test: 统一单位为 J/kg 后比较
    Test->>Test: 计算相对偏差并写入报告
```

**图表来源**
- [docs/validation/steam_cross_iapws.csv:1-21](file://docs/validation/steam_cross_iapws.csv#L1-L21)
- [backend/app/core/steam.py:141-179](file://backend/app/core/steam.py#L141-L179)

**本节来源**
- [docs/validation/steam_cross_iapws.csv:1-21](file://docs/validation/steam_cross_iapws.csv#L1-L21)
- [backend/tests/test_steam.py:1-20](file://backend/tests/test_steam.py#L1-L20)

## 错误边界与 DomainError

模块内所有可预期非法输入最终都由 `errors.require` 或 `_call` 的异常捕获统一转为 `DomainError`。`DomainError` 携带三个字段：

| 字段 | 类型 | 用途 |
|---|---|---|
| `code` | str | 机器可读错误码 |
| `message` | str | 面向用户的中文解释 |
| `detail` | Any | 允许 JSON 序列化的上下文，如输入值、报错原始信息 |

主要错误码与触发条件如下：

| 错误码 | 触发条件 | 含义 |
|---|---|---|
| `STEAM_T_OUT_OF_RANGE` | 温度不在 `[273.16, 1073.15]` | 温度超出 IF97 适用范围 |
| `STEAM_P_OUT_OF_RANGE` | 压力不在 `[611.657, 100e6]` | 压力超出 IF97 适用范围 |
| `STEAM_ABOVE_CRITICAL` | `tsat` 的压力达到或超过临界压力，或 `psat` 的温度达到或超过临界温度 | 不存在饱和温度 / 饱和压力 |
| `QUALITY_OUT_OF_RANGE` | `state_tx` 的干度不在 `[0, 1]` | 干度不合法 |
| `TABLE_DIRECTION_INVALID` | `saturation_table.by` 不是 `temperature` 或 `pressure` | 对照方向无效 |
| `STEP_NONPOSITIVE` | `saturation_table.step ≤ 0` | 步长非正 |
| `RANGE_INVALID` | `saturation_table.end ≤ start` | 范围无效 |
| `TABLE_TOO_LARGE` | 计算行数超过 `max_rows` | 表格过大，应增大步长 |
| `STEAM_CALC_FAILED` | `_call` 底层调用失败 | IAPWS-IF97 计算失败，状态超出适用范围 |

`state_pt` 还包含一个半自动分支：当压力低于临界压力且温度与饱和温度之差的绝对值小于 2 K 时，不会抛错，而是在返回值中加入 `warnings` 与 `t_sat_k`，提醒调用方确认相区。这是“接近饱和线但不越界”的灰区处理策略。

```mermaid
stateDiagram-v2
    [*] --> 参数校验
    参数校验 --> 区间检查 : 检查 T、P 范围
    区间检查 --> 成功计算 : 满足范围
    区间检查 --> 抛 STEAM_T_OUT_OF_RANGE : 温度越界
    区间检查 --> 抛 STEAM_P_OUT_OF_RANGE : 压力越界
    成功计算 --> 饱和边界检查 : P 小于临界压力
    饱和边界检查 --> 成功计算 : 低于临界压力
    饱和边界检查 --> 抛 STEAM_ABOVE_CRITICAL : 达到或超过临界压力
    成功计算 --> 结果包装 : 返回 SI 字段
    结果包装 --> 接近饱和线预警 : abs(t − t_sat) < 2 K
    结果包装 --> [*] : 正常退出
```

**图表来源**
- [backend/app/core/steam.py:32-216](file://backend/app/core/steam.py#L32-L216)
- [backend/app/core/errors.py:10-28](file://backend/app/core/errors.py#L10-L28)

**本节来源**
- [backend/app/core/steam.py:32-216](file://backend/app/core/steam.py#L32-L216)
- [backend/app/core/errors.py:1-28](file://backend/app/core/errors.py#L1-L28)

## 调用示例与返回值结构

### 示例一：给定压力和温度

输入：

| 参数 | 值 | 单位 |
|---|---|---|
| `p_pa` | 101325 | Pa |
| `t_k` | 400 | K |

期望路径：

1. `state_pt` 检查压力和温度范围；
2. `CP.PhaseSI("P", p_pa, "T", t_k)` 返回 `gas`；
3. 返回 `v_m3kg`、`rho_kgm3`、`h_jkg`、`s_jkgk`、`cp_jkgk`、`phase`；
4. 由于 400 K 远高于 101325 Pa 下的饱和温度，不会进入接近饱和线分支。

该调用可直接由 `state_point(medium="steam", pair=("p","t"), values={"p": 101325, "t": 400})` 间接发起。

### 示例二：给定压力与比焓

输入：

| 参数 | 值 | 单位 |
|---|---|---|
| `p_pa` | 1e6 | Pa |
| `h_jkg` | 饱和液与饱和汽平均比焓 | J/kg |

期望路径：

1. 先求同压饱和温度与 `h_f`、`h_g`；
2. 判断 `h_jkg` 是否位于 `[h_f, h_g]`；
3. 若是，`x = (h − h_f) / (h_g − h_f)`，`phase = "两相"`；
4. 否则按实际温度是否大于饱和温度分为“过热汽”或“过冷液”。

这是锅炉、换热器、节流阀仿真中最常用的两相反解路径。

### 示例三：给定温度和干度

输入：

| 参数 | 值 | 单位 |
|---|---|---|
| `t_k` | 373.15 | K |
| `x` | 0.2 | — |

期望路径：

1. 校验 `x ∈ [0, 1]`；
2. 取该温度下的饱和压力与气、液两侧比容、比焓；
3. 使用线性混合法得到 `v_m3kg`、`rho_kgm3`、`h_jkg`、`s_jkgk`；
4. `phase` 恒为 `"两相"`。

注意：如果温度高于 `T_CRIT_K`，会在第一步就被 `STEAM_T_OUT_OF_RANGE` 拦截，因为此时干度概念不成立。

### 示例四：生成压力方向饱和表

输入：

| 参数 | 值 | 单位 |
|---|---|---|
| `by` | `"pressure"` | — |
| `start` | 0.1e6 | Pa |
| `end` | 1.6e6 | Pa |
| `step` | 0.1e6 | Pa |

期望行为：

- 行数为 `int(round(1.5e6 / 0.1e6)) + 1 = 16`；
- 每一行均含饱和温度、饱和压力、气液比容与比焓、潜热与比熵；
- 最末行压力接近但未超过临界压力，可能附加临界区警告。

### 通用返回值骨架

无论哪个函数，返回字典都至少包含 `medium`、`reference`、`source`。热力学返回至少包含 `p_pa`、`t_k` 及对应的 `v_m3kg`、`rho_kgm3`、`h_jkg`、`s_jkgk`。相区分标签统一为 `"过冷液"`、`"过热汽"`、`"两相"`、`"饱和液"`、`"饱和汽"`、`"超临界流体"` 等中文形式，便于直接输出给用户。

**本节来源**
- [backend/app/core/steam.py:82-216](file://backend/app/core/steam.py#L82-L216)
- [backend/tests/test_steam.py:1-90](file://backend/tests/test_steam.py#L1-L90)

## 在 state.py 中 water / steam 两条分派路径的复用方式

`state.py` 定义了四种介质及其支持的参数对：

| medium | 标签 | 支持参数对 |
|---|---|---|
| `moist_air` | 湿空气 | 多组温湿度、相对湿度、含湿量组合 |
| `air` | 干空气 | `["p","t"]`、`["p","h"]`、`["p","s"]` |
| `refrigerant` | 制冷剂 | `["p","t"]`、`["p","h"]`、`["p","s"]`、`["p","x"]`、`["t","x"]`、`["t","h"]`、`["t","s"]` |
| `water` | 水 | `["p","t"]`、`["p","h"]` |
| `steam` | 水蒸气 | `["p","t"]`、`["p","h"]`、`["p","x"]`、`["t","x"]` |

`state_point` 对非干空气与制冷剂的请求一律转给 `_water_state`。后者根据 `medium` 决定允许的 `pairs` 集合：

- `medium == "steam"` 使用蒸汽专用参数集；
- 其余情况使用水的 `["p","t"]`、`["p","h"]` 参数集；
- `{k1,k2} == {"p","t"}` → `steam.state_pt`；
- `{k1,k2} == {"p","h"}` → `steam.state_ph`；
- `{k1,k2} == {"t","x"}` → `steam.state_tx`，并且要求必须是 `steam`；
- `{k1,k2} == {"p","x"}` → 先用 `steam.tsat(p)` 算出温度，再回退到 `steam.state_tx(t, x)`。

因此，虽然对外分别叫“水”与“蒸汽”两种介质，但它们最终共享同一套 `steam.*` 函数族。区别主要在三个方面：

1. **参数合法性**：`water` 不允许出现 `x`；`steam` 允许 `x`；
2. **结果语义**：`_water_state` 会把 `steam.state_pt` 的结果重新挂上 `medium`，从而让上层知道本次结果属于 `water` 还是 `steam`；
3. **参数对选择**：`state_pt` 对纯水通常只需要 `p,t` 或 `p,h`，而 `steam` 额外开放 `p,x` 与 `t,x` 的两相能力。

这一设计的好处是：热力学核心只需维护一份 `state_pt`、`state_ph`、`state_tx`，同时仍可为“水”和“蒸汽”提供不同的用户界面契约。

```mermaid
flowchart TD
    Entry(["state_point"]) --> Medium{"medium 是什么？"}
    Medium -->|"moist_air"| Moist["moist_air.state_point"]
    Medium -->|"air"| Air["dry_air.state_pt/ph/ps"]
    Medium -->|"refrigerant"| Ref["_refrigerant_state"]
    Medium -->|"water"|"steam"| WaterState["_water_state"]

    WaterState --> Allowed{"allowed pairs"}
    Allowed -->|"p,t"| Spt["steam.state_pt"]
    Allowed -->|"p,h"| Sphinx["steam.state_ph"]
    Allowed -->|"t,x"| Stx["steam.state_tx"]
    Allowed -->|"p,x"| StxAlt["先 tsat(p)<br/>再 state_tx"]

    Spt --> Done(["返回带 medium 的状态字典"])
    Sphinx --> Done
    Stx --> Done
    StxAlt --> Done
```

**图表来源**
- [backend/app/core/state.py:11-20](file://backend/app/core/state.py#L11-L20)
- [backend/app/core/state.py:145-205](file://backend/app/core/state.py#L145-L205)

**本节来源**
- [backend/app/core/state.py:1-215](file://backend/app/core/state.py#L1-L215)
- [backend/app/core/steam.py:82-216](file://backend/app/core/steam.py#L82-L216)

## 故障排查指南

| 现象 | 可能原因 | 建议处理方式 |
|---|---|---|
| 报 `STEAM_T_OUT_OF_RANGE` | 温度低于 0.01 ℃ 或高于 800 ℃ | 检查上游是否误传了摄氏度；超临界应用也应注意 `T_MAX_K` 限制 |
| 报 `STEAM_P_OUT_OF_RANGE` | 压力低于约 0.612 kPa 或高于 100 MPa | 确认压力已换算为 Pa；工业极端压力需要扩大适用域后再评估 |
| 报 `STEAM_ABOVE_CRITICAL` | `tsat` 输入压力 ≥ 22.064 MPa，或 `psat` 输入温度 ≥ 647.096 K | 临界以上不存在饱和温度/压力，应改用 `state_pt` 或 `state_ph` |
| `state_tx` 报 `QUALITY_OUT_OF_RANGE` | 干度小于 0 或大于 1 | 检查两相比例计算；若实际为单相应走 `state_ph` 或 `state_pt` |
| `saturation_table` 报 `STEP_NONPOSITIVE` | `step ≤ 0` | 修正步长方向；该函数不处理反向扫描 |
| `saturation_table` 报 `RANGE_INVALID` | `end ≤ start` | 调整起止顺序或改为交换参数 |
| `saturation_table` 报 `TABLE_TOO_LARGE` | 步长太小导致行数过多 | 增大步长或显式提高 `max_rows` |
| 返回结果接近饱和线但有 `warnings` | 温度距饱和温度不足 2 K | 不要仅凭 `t_k` 判断相区；结合 `t_sat_k`、`phase` 和 `x` 一起使用 |
| 跨 iapws 校验发现微小差异 | 双精度与不同 IF97 实现间的舍入差 | 以 `steam_cross_iapws.csv` 中现有 `10^-13` 量级差异为经验阈值，不要强制完全相等 |

推荐排障顺序：先看错误码 `code`，再读 `message`，最后检查 `detail` 中的原始输入。由于 `steam._call` 会把底层异常原样包装为 `STEAM_CALC_FAILED`，`detail.error` 通常能指出具体是哪一项 CoolProp 参数组合失败。

**本节来源**
- [backend/app/core/steam.py:32-216](file://backend/app/core/steam.py#L32-L216)
- [backend/app/core/errors.py:10-28](file://backend/app/core/errors.py#L10-L28)
- [backend/tests/test_steam.py:56-90](file://backend/tests/test_steam.py#L56-L90)

## 结论

`backend/app/core/steam.py` 是一个职责单一却覆盖面完整的 IAPWS-IF97 服务模块。它以 SI 单位为唯一契约，通过 `tsat`、`psat`、`state_pt`、`state_ph`、`state_tx` 覆盖饱和线、单相和两相三类典型热力计算，并通过 `saturation_table` 为规范附录提供可扫描的饱和表。

它的架构价值主要体现在三处：

1. **清晰的领域边界**：所有非法状态都以结构化 `DomainError` 表达，错误码直接对应前端提示位，而非抛出裸异常；
2. **统一的复用入口**：`state.py` 的 `_water_state` 用同一份函数实现“水”和“蒸汽”两套外部契约，减少重复代码；
3. **可验证的实现基线**：生产依赖 CoolProp 的 IF97 后端，开发依赖冻结版本的 `iapws 1.5.5`，两者共同构成一条从参考实现、区域方程到工程后端的一致性与回归校验链。

使用时最关键的两件事是：**始终传入 SI 值**，以及**把返回结果中的 `phase`、`t_sat_k`、`x` 视为同一状态的多维一致视图**。当压力超过临界值、温度超出适用范围，或干度落在零一区间之外时，应由调用层提前判断或直接消费 `DomainError`，而不是依赖隐式结果。