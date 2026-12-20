# 风系统端点（duct/size & duct/friction）

<cite>
**本文档引用的文件**
- [routes.py](file://backend/app/api/v1/routes.py)
- [schemas.py](file://backend/app/api/v1/schemas.py)
- [duct.py](file://backend/app/core/duct.py)
- [fluid.py](file://backend/app/core/fluid.py)
- [dataset.py](file://backend/app/core/dataset.py)
- [errors.py](file://backend/app/core/errors.py)
- [recommended_velocity.csv](file://backend/app/core/data/recommended_velocity.csv)
- [duct_round_diameters.csv](file://backend/app/core/data/duct_round_diameters.csv)
- [duct_rect_sides.csv](file://backend/app/core/data/duct_rect_sides.csv)
- [duct_wall_thickness.csv](file://backend/app/core/data/duct_wall_thickness.csv)
- [duct_materials.csv](file://backend/app/core/data/duct_materials.csv)
- [test_duct.py](file://backend/tests/test_duct.py)
</cite>

## 目录
1. [简介](#简介)
2. [端点总览](#端点总览)
3. [POST /duct/size —— 风管规格选型（FR-401）](#post-ductsize--风管规格选型fr-401)
4. [POST /duct/friction —— 比摩阻与三量反查（FR-402、FR-403）](#post-ductfriction--比摩阻与三量反查fr-402-fr-403)
5. [材质粗糙度、温度压力修正与推荐流速表](#材质粗糙度温度压力修正与推荐流速表)
6. [请求体与响应样例](#请求体与响应样例)
7. [常见问题与排查](#常见问题与排查)
8. [依赖与数据流分析](#依赖与数据流分析)

## 简介

本章节面向暖通设计人员与 API 调用方，说明「风系统」模块提供的两个核心 POST 端点：`POST /duct/size` 与 `POST /duct/friction`。这两个端点分别对应设计规范中的 FR-401（风管规格选型）与 FR-402/FR-403（比摩阻计算与三量反查），是暖通空调风管水力计算的两大基础工具。

整个风系统后端遵循统一的接口约定：**入参一律采用 SI 基本单位**（m、m³/s、Pa、K、kg/m³ 等），由 FastAPI + Pydantic 做入参校验，再由内核模块 `app.core.duck` 完成数值计算，最后由路由层统一注入版本元信息（`versions`）返回。

| 端点 | 功能 | 规范编号 |
| --- | --- | --- |
| `POST /duct/size` | 按流量+风速 或 流量+比摩阻，从标准规格系列中选出管径/边长，并给出前后候选 | FR-401 |
| `POST /duct/friction` | 给定任意三个物理量，求解第四个；同时支持矩形风管按 a_m/b_m 输入 | FR-402、FR-403 |

**本节来源**
- [routes.py:96-111](file://backend/app/api/v1/routes.py#L96-L111)
- [schemas.py:107-124](file://backend/app/api/v1/schemas.py#L107-L124)

## 端点总览

两个端点都通过 `routes.py` 中的路由函数接收 Pydantic 模型、调用 `core.duct` 的纯函数，并以 `_with_meta` 包装返回值。核心特点：

- **单位归一化**：路由层在把 `t_k` 传给内核前减去 273.15 转换为摄氏温标（因为 `core.duct` 内部使用 Sutherland 公式计算空气粘度，以摄氏度为自变量）。
- **元信息注入**：所有返回字典都会追加 `versions` 字段（程序版本、数据版本、物性库版本）。
- **错误统一映射**：内核抛出 `DomainError` 时携带错误码（如 `DUCT_MATERIAL_UNKNOWN`、`INPUT_PAIR_REQUIRED`）、人类可读中文提示及诊断参数。

```mermaid
graph TB
    Client["客户端"] --> Routes["路由层 routes.py<br/>/duct/size, /duct/friction"]
    Routes --> Schema["Pydantic 模型<br/>DuctSizeRequest / DuctFrictionRequest"]
    Schema --> DuctCore["核心逻辑 duct.py<br/>size_duct / duct_friction"]
    DuctCore --> FluidCore["流体力学 fluid.py<br/>air_properties, darcy_weisbach, friction_factor"]
    DuctCore --> DataSet["数据集 dataset.py<br/>round diameters, rect sides, materials"]
    DuctCore --> Errors["errors.py<br/>DomainError 统一错误"]
    Routes --> Meta["_with_meta 注入 versions"]
    Meta --> Response["JSON 响应"]
```

**图源**
- [routes.py:96-111](file://backend/app/api/v1/routes.py#L96-L111)
- [duct.py:105-170](file://backend/app/core/duct.py#L105-L170)
- [fluid.py:22-34](file://backend/app/core/fluid.py#L22-L34)
- [dataset.py:100-120](file://backend/app/core/dataset.py#L100-L120)

**本节来源**
- [routes.py:96-111](file://backend/app/api/v1/routes.py#L96-L111)
- [routes.py:12-14](file://backend/app/api/v1/routes.py#L12-L14)

## POST /duct/size —— 风管规格选型（FR-401）

### 用途

根据设计风量 `q_m3s`，结合**风速** `v_mps` **或** **比摩阻** `rm_pam`，从标准规格系列中选出最接近的风管尺寸，并返回选定值、前后各 1 个候选，以及壁厚、流速、比摩阻、雷诺数等全套水力学参数。

### 请求参数（`DuctSizeRequest`）

| 参数名 | 类型 | 默认值 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| `q_m3s` | float | — | 是 | 体积流量 m³/s，必须 > 0 |
| `shape` | Literal `"round" \| "rect"` | `"round"` | 否 | 形状：圆形风管或矩形风管 |
| `v_mps` | float\|None | None | 条件 | 目标风速 m/s，必须 > 0；与 `rm_pam` 二选一 |
| `rm_pam` | float\|None | None | 条件 | 目标比摩阻 Pa/m，必须 > 0；与 `v_mps` 二选一 |
| `snap` | Literal `"up" \| "down" \| "nearest"` | `"up"` | 否 | 吸附规则：上取整 / 下取整 / 最近 |
| `material` | str | `"镀锌钢板"` | 否 | 材质名称，需匹配 `duct_materials.csv` 中的 `material` 列 |
| `pressure_class` | Literal `"low" \| "medium" \| "high"` | `"medium"` | 否 | 压力等级 low / medium / high |
| `t_k` | float | `293.15` (20 ℃) | 否 | 绝对温度 K，路由层转为 t_c 后参与物性计算 |
| `p_pa` | float | `101325.0` | 否 | 绝对压力 Pa，影响空气密度 |
| `roughness_mm` | float\|None | None | 否 | 手动指定粗糙度 mm；缺省则从 `material` 取值 |

### 关键规则

**v_mps 与 rm_pam 二选一**。若两者都不给，后端会抛出 `DOMAIN_ERROR` 错误码 `INPUT_PAIR_REQUIRED`（错误信息：请给定风速或比摩阻中的恰好一个）；若两者同时给出，同样不满足 `(v_mps is None) != (rm_pam is None)` 的条件。

**snap 三值吸附规则**（由 `_snap_index` 实现）：

- `up`：向上取到规格系列中第一个 ≥ 目标值的尺寸。若无更大规格，抛错 `DUCT_SIZE_TOO_LARGE`（提示增大风速或减小风量）。
- `down`：向下取到规格系列中最后一个 ≤ 目标值的尺寸。若无更小规格，抛错 `DUCT_SIZE_TOO_SMALL`（提示减小风速或增大风量）。
- `nearest`：取绝对差最小的规格（不保证偏大或偏小）。

**material 与 pressure_class 对应的规格含义**：

- `material` 决定**粗糙度** `roughness_mm`，来自 `duct_materials.csv`。常见取值：`镀锌钢板`、`普通钢板`、`不锈钢板`、`铝板`（均为 0.15 mm）、`塑料`（0.01 mm）、`混凝土`（3.0 mm）、`砖砌`（5.0 mm）。
- `pressure_class` 决定**壁厚**，来自 `duct_wall_thickness.csv`，按 `shape` + `pressure_class` + `max_long_side_mm` 区间匹配。圆形与矩形各自的等级分档相同（320/450/1000/2000/4000 mm 五档）。

**推荐流速参考表（`recommended_velocity.csv`）** 定义了各类风管断面的合理风速范围，供前端选型时做合规性检查。该表当前包含 12 条记录，例如主干管 5.0–8.0 m/s、支管 2.0–5.0 m/s、排风管 5.0–8.0 m/s、除尘管 14.0–23.0 m/s。注意：该表仅供前端展示与校验，**后端选型本身不会自动限制风速**，是否落在范围内由调用方判断。

**返回字段摘要**（`size_duct`）：

- `shape`：实际使用的形状
- `target`：输入的目标 `{q_m3s, v_mps, rm_pam}`
- `selected`：选定断面的 `label`（如 `Φ710` 或 `1000×800`）、`a_m`、`b_m`、`d_m`（圆形时的等效直径 `dv_m`）、`area_m2`、`v_mps`、`re`、`lambda`、`rm_pam`、`wall_thickness_mm`、`aspect_ratio`（仅矩形）
- `candidates`：前后各 1 个相邻规格的完整水力学结果
- `air`：本次计算所用的空气物性 `{rho_kgm3, mu_pas, nu_m2s, cp_jkgk, lambda_wmk, pr}`
- `settings`：最终生效的材质、粗糙度、压力等级、吸附方式、t_k、p_pa
- `warnings`：经验性提醒列表（见下文告警规则）
- `source`：数据来源说明字符串

**告警规则（warnings）**：

1. 若按风速选型，且吸附后的实际风速与目标相差超过 ±50%（即 < 0.5·v 或 > 1.5·v），提示「吸附后实际风速与目标偏差较大，可改用其他吸附方式」。
2. 圆形风管若 `rm_pam > 1.5`，提示「比摩阻偏高，建议加大管径」。
3. 矩形风管 `aspect_ratio > 4.0`，提示「长宽比大于 4，气流分布差、阻力大，建议拆分风管」；`> 3.0` 时提示「长宽比大于 3，建议调整截面尺寸」。

**圆形与矩形选型流程的差异**：

- 圆形：从 `duct_round_diameters.csv` 读取按升序排列的标准管径系列。按风速求目标直径 $d = \sqrt{4Q/(\pi v)}$；按比摩阻则调用二分反解 `solve_diameter_for_rm`。随后做 snap，再对选中索引及其前后各一个（共最多 3 个）逐个算几何与水力学。
- 矩形：从 `duct_rect_sides.csv` 得到边长序列，枚举所有满足 `a ≥ b 且 a/b ≤ 4.0` 的组合。按风速排序依据面积差的绝对对数 `abs(log(A_target/A))`；按比摩阻排序依据流速当量直径与目标直径的绝对差 `abs(2ab/(a+b) - d_target)`。选中后最多返回 4 个候选。

**本节来源**
- [duct.py:105-200](file://backend/app/core/duct.py#L105-L200)
- [datasets.py:100-120](file://backend/app/core/dataset.py#L100-L120)
- [recommended_velocity.csv:1-13](file://backend/app/core/data/recommended_velocity.csv#L1-L13)
- [test_duct.py:26-46](file://backend/tests/test_duct.py#L26-L46)

## POST /duct/friction —— 比摩阻与三量反查（FR-402、FR-403）

### 用途

已知流量、风速、管径、比摩阻中的任意两个（矩形时为边长 a_m/b_m 加 Q/v/Rm 之一），求解其余全部量。这是设计阶段反复迭代选型的反向工具。

### 请求参数（`DuctFrictionRequest`）

| 参数名 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `q_m3s` | float\|None | None | 体积流量 m³/s |
| `v_mps` | float\|None | None | 基准风速 m/s |
| `d_m` | float\|None | None | 圆形管径 m（圆管用） |
| `rm_pam` | float\|None | None | 比摩阻 Pa/m |
| `shape` | Literal `"round" \| "rect"` | `"round"` | 形状 |
| `a_m` | float\|None | None | 矩形长边 m |
| `b_m` | float\|None | None | 矩形短边 m |
| `material` | str | `"镀锌钢板"` | 材质（决定 roughness） |
| `t_k` | float | `293.15` | 绝对温度 K |
| `p_pa` | float | `101325.0` | 绝对压力 Pa |
| `roughness_mm` | float\|None | None | 覆盖粗糙度 mm |

### 三量反查组合

**矩形风管**：要求 `a_m` 与 `b_m` 均给定且 > 0（否则抛错 `RECT_DIMENSIONS_REQUIRED`）。然后要求在 `{q_m3s, v_mps, rm_pam}` 中至少给定一个（否则抛错 `INPUT_REQUIRED`）。若同时给出 `q_m3s` 与 `v_mps`，后端会校验二者是否自洽（按 `v × area` 换算出的流量与输入流量的相对误差需 < 1e-3），不一致则抛错 `INPUT_CONFLICT`。

- 给出 `q_m3s` → 直接计算 `v = q / area`。
- 给出 `v_mps` → 用 `v × area` 算出 `q_m3s`。
- 给出 `rm_pam` → 二分法在速度 `[0.1, 100]` m/s 上求解（最多 120 次迭代），再用该速度回推 `q_m3s`。

**圆形风管**：要求 `d_m` 已给定，或 `q_m3s` 与 `v_mps` 同时给定（否则抛错 `DIAMETER_REQUIRED`）。整体要求已知量计数 ≥ 2（否则抛错 `INPUT_PAIR_REQUIRED`），并对正数做边界校验（管径非正抛 `DIAMETER_NONPOSITIVE`，流量非正抛 `FLOW_NONPOSITIVE`，风速非正抛 `VELOCITY_NONPOSITIVE`）。支持的组合分支如下：

| 已知量 | 求解路径 | 备注 |
| --- | --- | --- |
| `q_m3s` + `v_mps` | 反算 `d = sqrt(4Q/(πv))`，再走 Darcy-Weisbach | v 必须 > 0 |
| `q_m3s` + `d_m` | 直接 `darcy_weisbach` | — |
| `q_m3s` + `rm_pam` | 二分求 `d`（范围 0.02–5.0 m） | Rm 无解时报 `RM_OUT_OF_RANGE` |
| `v_mps` + `d_m` | 由 `Q = v·πd²/4` 算流量 | v 必须 > 0 |
| `v_mps` + `rm_pam` | 二分求 `d`（范围 0.02–5.0 m） | 无解报 `RM_OUT_OF_RANGE` |
| `d_m` + `rm_pam` | 二分求 `v`（范围 0.05–120.0 m/s），再算 Q | 无解报 `RM_OUT_OF_RANGE` |

**矩形管的等效直径与当量长度**：阻力按**流速当量直径** `Dv = 2ab/(a+b)` 计算，而沿程损失还额外用到一个**水力当量长度** `dl = 1.3·(ab)^0.625/(a+b)^0.25`。返回字段同时提供 `d_m`（圆形场景的管径）与 `dv_m`（矩形场景的当量直径）。

**返回字段摘要**（`duct_friction`）：

- `shape`：`"rect"` 或 `"round"`
- 几何与流动：`q_m3s`、`v_mps`、`d_m` / `a_m` / `b_m`、`dv_m`、`dl_m`、`area_m2`
- 水力学：`rm_pam`、`re`、`lambda`
- `air`：本次物性表
- `source`：数据来源字符串

**本节来源**
- [duct.py:200-324](file://backend/app/core/duct.py#L200-L324)
- [schemas.py:126-138](file://backend/app/api/v1/schemas.py#L126-L138)
- [test_duct.py:48-73](file://backend/tests/test_duct.py#L48-L73)

## 材质粗糙度、温度压力修正与推荐流速表

### 材质粗糙度 roughness_mm 默认值

当未显式传入 `roughness_mm` 时，后端调用 `_material_roughness`，在 `duct_materials.csv` 中查找与 `material` 完全匹配的 row，取其 `roughness_mm` 并除以 1000 转换为米。若找不到匹配材质，抛错 `DUCT_MATERIAL_UNKNOWN` 并同时返回允许的材质清单（`allowed`），便于前端回退到下拉框选择。

常用材质的默认粗糙度（mm）：

| material | roughness_mm |
| --- | --- |
| 镀锌钢板 | 0.15 |
| 普通钢板 | 0.15 |
| 不锈钢板 | 0.15 |
| 铝板 | 0.15 |
| 塑料 | 0.01 |
| 混凝土 | 3.0 |
| 砖砌 | 5.0 |

### 温度与压力对密度的修正

空气物性由 `air_properties(t_c, p_pa)` 计算：

- 密度 $\rho = p / (R_{DA} \cdot T)$，其中 $R_{DA} = 287.05$ J/(kg·K)，T = t_c + 273.15 K。
- 运动粘度 $\nu$ 由 Sutherland 公式推导的动态粘度 $\mu$ 除以密度得到，Sutherland 常数 `MU_0 = 1.716e-5` Pa·s（@273.15 K）、`SUTHERLAND_S = 110.4` K。
- 定压比热容 cp 固定为 1006.0 J/(kg·K)。
- 温度下限校验：`T > 100.0` K（约 -173 ℃），超限抛 `AIR_T_OUT_OF_RANGE`。

因此，**同一流量与管径下，高温或低压（高海拔）会导致密度降低，从而使同流量下的比摩阻下降**。这一点已被单元测试 `test_air_condition_correction` 验证：20 ℃ 与 40 ℃ 的比摩阻不同；80 kPa 下的比摩阻小于常压 101.325 kPa 下的值。

### 推荐流速表 recommended_velocity.csv 的使用方式

该表以 CSV 存储，包含 `category`、`label`、`min_mps`、`max_mps` 四列。由 `dataset.recommended_velocity()` 加载并以元组形式缓存。典型行如 `duct,主干管,5.0,8.0`、`duct,支管,2.0,5.0`、`duct,排风管,5.0,8.0`、`duct,除尘管,14.0,23.0`。

**用法建议**：由前端在用户输入风速后，先按 `category == "duct"` 过滤出该断面的推荐范围，再对用户输入的 `v_mps` 做超范围提醒。注意当前后端选型函数**不会主动拒绝**超出推荐范围的风速，只会在特定条件下输出告警（如吸附后风速偏离目标 ±50% 或圆形比摩阻 > 1.5）。

**本节来源**
- [duct.py:22-40](file://backend/app/core/duct.py#L22-L40)
- [fluid.py:22-34](file://backend/app/core/fluid.py#L22-L34)
- [dataset.py:155-166](file://backend/app/core/dataset.py#L155-L166)
- [duct_materials.csv:1-8](file://backend/app/core/data/duct_materials.csv#L1-L8)
- [recommended_velocity.csv:1-13](file://backend/app/core/data/recommended_velocity.csv#L1-L13)
- [test_duct.py:75-84](file://backend/tests/test_duct.py#L75-L84)

## 请求体与响应样例

以下示例基于代码中已有的测试断言还原，确保与后端行为一致。

### 圆形风管按流量 + 风速选型

**请求体**（`POST /duct/size`）：

| 字段 | 值 | 说明 |
| --- | --- | --- |
| `q_m3s` | `10000 / 3600 ≈ 2.7778` | 10000 m³/h 转为 m³/s |
| `shape` | `"round"` | 圆形 |
| `v_mps` | `8.0` | 目标风速 |
| `snap` | `"up"` | 向上吸附 |
| `material` | `"镀锌钢板"` | 默认材质 |
| `pressure_class` | `"medium"` | 默认压力等级 |
| `t_k` | `293.15` | 20 ℃ |
| `p_pa` | `101325.0` | 常压 |

**预期响应要点**：

- `selected.label` 为 `"Φ710"`（第 16 项标准管径，详见 `duct_round_diameters.csv`）。
- `selected.v_mps` 约为 `7.016` m/s（因管径被上吸至 Φ710，实际风速低于目标 8 m/s）。
- `candidates` 长度为 3（选中尺寸的前 1 个、自身、后 1 个）。

**参考来源**

- [test_duct.py:26-29](file://backend/tests/test_duct.py#L26-L29)
- [duct_round_diameters.csv:1-33](file://backend/app/core/data/duct_round_diameters.csv#L1-L33)

### 矩形风管按风量 + 允许比摩阻反查尺寸

**请求体**（`POST /duct/friction`）：

| 字段 | 值 | 说明 |
| --- | --- | --- |
| `q_m3s` | `10000 / 3600 ≈ 2.7778` | 设计风量 |
| `shape` | `"rect"` | 矩形 |
| `a_m` | `1.0` | 长边 1000 mm |
| `b_m` | `0.5` | 短边 500 mm |
| `material` | `"镀锌钢板"` | — |
| `t_k` | `293.15` | 20 ℃ |
| `p_pa` | `101325.0` | 常压 |

**预期响应要点**：

- `shape` 为 `"rect"`。
- `a_m` 与 `b_m` 返回规范化后的顺序（`max(a,b), min(a,b)`），即 `1.0` 与 `0.5`。
- `dv_m` 为流速当量直径：$2·1·0.5/(1+0.5) ≈ 0.6667$。
- `dl_m` 为水力当量长度：$1.3·(0.5)^{0.625}/(1.5)^{0.25}$。
- `v_mps` 等于 $Q/area = 2.7778/0.5 = 5.5556$。
- 测试用例覆盖了 `dv_m` 与 `dl_m` 的计算断言。

**参考来源**

- [test_duct.py:40-45](file://backend/tests/test_duct.py#L40-L45)

### 三量一致性闭环验证

一个典型的循环验证是：先由 `q_m3s` + `v_mps` 反查得到 `d_m`，再把 `q_m3s` + `d_m` 作为下一轮输入，得到的 `v_mps` 应与上一轮几乎完全一致，`rm_pam` 也应一致（相对误差远小于 1e-9）。这证明双向求解的一致性。

**参考来源**

- [test_duct.py:60-65](file://backend/tests/test_duct.py#L60-L65)

### 三种吸附方式的差异

`snap="up"`、`"down"`、`"nearest"` 三者对同一 `q=10000/3600, v=8.0` 的输入：

- `up` 得到的管径 ≥ `down` 得到的管径。
- `nearest` 的结果与 `up` 或 `down` 的绝对差小于 1e-9（本例中 `nearest` 与 `up` 重合于 Φ710）。

**参考来源**

- [test_duct.py:31-37](file://backend/tests/test_duct.py#L31-L37)

## 常见问题与排查

### 问题一：非标准规格需用 snap=nearest

当按风速求出的理论直径不在标准系列中时，`snap` 决定了取舍方向：

- `up` 保证偏大，但可能浪费材料、降低风速。
- `down` 保证偏小，可能使实际风速超过目标。
- `nearest` 取最近，兼顾两侧误差，适合对尺寸精度敏感的场景。

若所需尺寸超出系列上限（`up` 无更大规格），服务端会抛 `DUCT_SIZE_TOO_LARGE` 并附 `target_m` 与 `max_m`；超出下限（`down` 无更小规格）抛 `DUCT_SIZE_TOO_SMALL` 并附 `min_m`。**排查建议**：放宽吸附方式或调小目标风速，直到落在系列范围内。

### 问题二：矩形宽高比合理性

矩形管组合生成时会强制 `a/b ≤ 4.0`。当 `aspect_ratio > 4.0` 时，服务端在 warnings 中提示气流分布差、阻力大，建议拆分风管；`> 3.0` 时也给出调整建议。

**排查建议**：优先让 a/b 接近 1–2.5 的范围；若工艺限制只能扁截面，考虑拆成多根并列矩形或改换圆形风管。

### 问题三：rm_pam 超推荐范围

圆形风管若选定后的 `rm_pam > 1.5`，服务端会提示「比摩阻偏高，建议加大管径」。此外，当按比摩阻反查时，若给定的 `v` + `rm` 或 `d` + `rm` 组合导致 Rm 在整个搜索区间内都无法收敛，服务端会抛 `RM_OUT_OF_RANGE`。

**排查建议**：降低目标比摩阻或增大流量；确认输入量之间不存在矛盾（例如 `q` 与 `v` 不自洽会抛 `INPUT_CONFLICT`）。

### 问题四：材质拼写错误

`material` 必须与 `duct_materials.csv` 中的 `material` 列完全一致。拼写错误（包括中文全角空格、多余字符）会抛 `DUCT_MATERIAL_UNKNOWN`，同时返回 `allowed` 列表。**排查建议**：让前端用 GET `/meta` 返回的材质清单渲染下拉框，避免手工输入。

### 问题五：缺少必选配对

`size_duct` 要求 `v_mps` 与 `rm_pam` 恰好一个为空；`friction` 圆形需要 `d_m` 或 `q_m3s+v_mps`；矩形需要 `a_m` 与 `b_m` 且 Q/v/Rm 至少一个。缺失时分别抛 `INPUT_PAIR_REQUIRED`、`DIAMETER_REQUIRED`、`RECT_DIMENSIONS_REQUIRED`、`INPUT_REQUIRED`。

**排查建议**：检查 JSON 中字段名大小写（`q_m3s` 而非 `qm3s`），并确保必填字段存在。

**本节来源**
- [duct.py:42-96](file://backend/app/core/duct.py#L42-L96)
- [duct.py:200-240](file://backend/app/core/duct.py#L200-L240)
- [test_duct.py:86-104](file://backend/tests/test_duct.py#L86-L104)

## 依赖与数据流分析

### 模块依赖关系

```mermaid
flowchart TD
    A["routes.py<br/>/duct/size, /duct/friction"] --> B["schemas.py<br/>DuctSizeRequest, DuctFrictionRequest"]
    A --> C["duct.py<br/>size_duct, duct_friction"]
    C --> D["fluid.py<br/>air_properties, darcy_weisbach,<br/>friction_factor, solve_diameter_for_rm"]
    C --> E["dataset.py<br/>round_diameters_m, rect_sides_m,<br/>wall_thickness, duct_materials,<br/>recommended_velocity"]
    C --> F["errors.py<br/>DomainError, require"]
    E --> G["data/*.csv<br/>duct_round_diameters.csv<br/>duct_rect_sides.csv<br/>duct_wall_thickness.csv<br/>duct_materials.csv<br/>recommended_velocity.csv"]
```

**图源**
- [routes.py:96-111](file://backend/app/api/v1/routes.py#L96-L111)
- [duct.py:1-15](file://backend/app/core/duct.py#L1-L15)
- [dataset.py:1-30](file://backend/app/core/dataset.py#L1-L30)

### size_duct 数据流

```mermaid
flowchart TD
    Start(["进入 size_duct"]) --> Validate["校验 q>0、shape∈{round,rect}<br/>snap∈{up,down,nearest}<br/>v_mps 与 rm_pam 二选一"]
    Validate --> AirProp["air_properties(t_c, p_pa)<br/>取 rho、nu"]
    AirProp --> Rough{"roughness_mm 显式?"}
    Rough -->|是| UseCustom["使用传入值"]
    Rough -->|否| Lookup["_material_roughness<br/>查找 duct_materials.csv"]
    UseCustom --> ShapeCheck{"shape == round?"}
    Lookup --> ShapeCheck
    ShapeCheck -->|是| RoundPath["读标准管径系列<br/>按 v 或 rm 求目标 d<br/>_snap_index 选定<br/>_round_geometry 计算"]
    ShapeCheck -->|否| RectPath["枚举 a≥b 且 a/b≤4<br/>按面积或当量直径排序<br/>_rect_geometry 计算"]
    RectPath --> WallRect["按 shape+pressure_class<br/>查壁厚"]
    RoundPath --> WallRound["按 shape+pressure_class<br/>查壁厚"]
    WallRound --> Warns["收集 warnings<br/>风速偏差 / 比摩阻 / 宽高比"]
    WallRect --> Warns
    Warns --> Return(["返回 selected + candidates<br/>+ air + settings + warnings"])
```

**图源**
- [duct.py:105-200](file://backend/app/core/duct.py#L105-L200)
- [dataset.py:100-166](file://backend/app/core/dataset.py#L100-L166)

### friction 求解分支

```mermaid
flowchart TD
    Start(["进入 duct_friction"]) --> ShapeSel{"shape"}
    ShapeSel -->|"rect"| RectReq["校验 a_m, b_m 给定且 > 0"]
    RectReq --> GivenCheck["在 {q, v, rm} 中至少给一个"]
    GivenCheck --> WhichRect{"哪个给定?"}
    WhichRect -->|"q"| Qrect["v = q/area"]
    WhichRect -->|"v"| Vrect["q = v*area"]
    WhichRect -->|"rm"| BisectV["二分求 v ∈ [0.1,100]"]
    Qrect --> OutRect(["返回 rect 结果"])
    Vrect --> OutRect
    BisectV --> OutRect
    ShapeSel -->|"round"| CircleCheck["校验 d_m 或 q+v"]
    CircleCheck --> PairCheck{"已知量计数 ≥ 2 ?"}
    PairCheck -->|"否"| ErrPair["抛 INPUT_PAIR_REQUIRED"]
    PairCheck -->|"是"| Branch{"具体组合"}
    Branch -->|"q+v"| DfromQV["d = sqrt(4Q/(πv))"]
    Branch -->|"q+d"| DW["直接 darcy_weisbach"]
    Branch -->|"q+rm"| BisectD["二分求 d ∈ [0.02,5.0]"]
    Branch -->|"v+d"| QfromVD["Q = v·πd²/4"]
    Branch -->|"v+rm"| BisectD2["二分求 d ∈ [0.02,5.0]"]
    Branch -->|"d+rm"| BisectVRm["二分求 v ∈ [0.05,120.0]"]
    DfromQV --> OutCircle(["返回 round 结果"])
    DW --> OutCircle
    BisectD --> OutCircle
    QfromVD --> OutCircle
    BisectD2 --> OutCircle
    BisectVRm --> OutCircle
```

**图源**
- [duct.py:200-324](file://backend/app/core/duct.py#L200-L324)

### 物性与阻力系数链

```mermaid
classDiagram
    class DuctSizeRequest {
        +float q_m3s
        +string shape
        +float v_mps
        +float rm_pam
        +string snap
        +string material
        +string pressure_class
        +float t_k
        +float p_pa
        +float roughness_mm
    }
    class DuctFrictionRequest {
        +float q_m3s
        +float v_mps
        +float d_m
        +float rm_pam
        +string shape
        +float a_m
        +float b_m
        +string material
        +float t_k
        +float p_pa
        +float roughness_mm
    }
    class AirProperties {
        +float rho_kgm3
        +float mu_pas
        +float nu_m2s
        +float cp_jkgk
        +float lambda_wmk
        +float pr
    }
    class DarcyWeisbachResult {
        +float v_mps
        +float re
        +float lambda
        +float rm_pam
        +float area_m2
    }
    DuctSizeRequest --> AirProperties : "计算物性"
    DuctSizeRequest --> DarcyWeisbachResult : "圆形/矩形几何"
    DuctFrictionRequest --> AirProperties : "计算物性"
    DuctFrictionRequest --> DarcyWeisbachResult : "求解并返回"
```

**图源**
- [schemas.py:107-138](file://backend/app/api/v1/schemas.py#L107-L138)
- [fluid.py:22-86](file://backend/app/core/fluid.py#L22-L86)

**本节来源**
- [routes.py:96-111](file://backend/app/api/v1/routes.py#L96-L111)
- [duct.py:105-324](file://backend/app/core/duct.py#L105-L324)
- [fluid.py:22-119](file://backend/app/core/fluid.py#L22-L119)
- [dataset.py:100-166](file://backend/app/core/dataset.py#L100-L166)