# 流体力学与物性基础设施（fluid.py / coolprop_rt.py）

<cite>
**本文引用的文件**
- [backend/app/core/fluid.py](file://backend/app/core/fluid.py)
- [backend/app/core/coolprop_rt.py](file://backend/app/core/coolprop_rt.py)
- [backend/app/core/dry_air.py](file://backend/app/core/dry_air.py)
- [backend/app/core/refrigerant.py](file://backend/app/core/refrigerant.py)
- [backend/app/core/steam.py](file://backend/app/core/steam.py)
- [backend/app/core/state.py](file://backend/app/core/state.py)
- [backend/app/core/d duct.py](file://backend/app/core/duct.py)
- [backend/app/core/water_pipe.py](file://backend/app/core/water_pipe.py)
- [backend/app/core/local_loss.py](file://backend/app/core/local_loss.py)
- [backend/app/main.py](file://backend/app/main.py)
- [backend/app/api/v1/routes.py](file://backend/app/api/v1/routes.py)
- [backend/tests/test_warmup.py](file://backend/tests/test_warmup.py)
- [backend/tests/test_duct.py](file://backend/tests/test_duct.py)
</cite>

## 目录

1. [概述与阅读指引](#概述与阅读指引)
2. [项目结构中的定位](#项目结构中的定位)
3. [SI 单位约定与 `air_properties`](#si-单位约定与-air_properties)
4. [沿程阻力与流量速度管线](#沿程阻力与流量速度管线)
5. [管径反查：`solve_diameter_for_rm`](#管径反查solverdiameter_for_rm)
6. [CoolProp 延迟预热：`_LazyModule`、`start()`、`ready()`、`version()`](#coolprop-延迟预热_lazymodulestart_ready_version)
7. [SSE 首次心跳触发预热与超时行为](#sse-首次心跳触发预热与超时行为)
8. [`fluid.py` 与 dry_air、refrigerant、steam 的依赖方向](#fluidpy-与-dry_airrefrigerantsteam-的依赖方向)
9. [常见问题排查](#常见问题排查)
10. [结论](#结论)

## 概述与阅读指引

这两个模块构成「流体力学 + 物性库」这一条底层计算链：`fluid.py` 只做不依赖外部 C/C++ 扩展的基础空气参数与管道阻力计算；`coolprop_rt.py` 通过惰性代理把 CoolProp 的实际导入推迟到真正需要制冷剂、水蒸气等真实流体状态点时。这样首屏和初始启动不再被约 0.8 秒、且长时间占用 GIL 的模块导入拖慢。

文档面向三类读者：

| 读者类型 | 应关注的内容 |
|---|---|
| 使用 API 调用风管与水力计算 | SI 单位约定、`darcy_weisbach` 返回字段、`friction_factor` 的 Re 判据 |
| 需要理解冷启动性能 | `_LazyModule`、`start()`、SSE 心跳预热顺序 |
| 排查物性 422/500 | `ensure()` 与懒代理抛出错误的方式、未就绪时的响应形态 |

**Section sources**
- [backend/app/core/fluid.py:1-119](file://backend/app/core/fluid.py#L1-L119)
- [backend/app/core/coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)

## 项目结构中的定位

`fluid.py` 被风管、局部阻力和水管道模块消费，属于纯 Python 层工具；`coolprop_rt.py` 暴露一个全局代理对象 `CP`，干空气、制冷剂、状态点、蒸汽、水管道都从它获取 CoolProp 模块。dry_air 同时依赖 `fluid.air_properties` 与 `coolprop_rt.CP`，是两条路径的汇合点。

```mermaid
graph TB
    fluid["core.fluid<br/>SI 基础流体力学"]
    coolprop_rt["core.coolprop_rt<br/>延迟导入代理 CP"]
    dry_air["core.dry_air<br/>Air 状态方程"]
    refrigerant["core.refrigerant<br/>制冷剂"]
    state["core.state<br/>统一状态点入口"]
    steam["core.steam<br/>水蒸气 IF97"]
    water_pipe["core.water_pipe<br/>水管路水力"]
    duct["core.duct<br/>风管计算"]
    local_loss["core.local_loss<br/>局部阻力"]

    dry_air --> coolprop_rt
    refrigerant --> coolprop_rt
    state --> dry_air
    state --> refrigerant
    state --> steam
    steam --> coolprop_rt
    water_pipe --> coolprop_rt
    duct --> fluid
    local_loss --> fluid
    dry_air -.-> fluid
    water_pipe --> fluid
```

**Diagram sources**
- [backend/app/core/fluid.py:1-119](file://backend/app/core/fluid.py#L1-L119)
- [backend/app/core/coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)
- [backend/app/core/dry_air.py:20-70](file://backend/app/core/dry_air.py#L20-L70)
- [backend/app/core/duct.py:9-20](file://backend/app/core/duct.py#L9-L20)
- [backend/app/core/water_pipe.py:8-12](file://backend/app/core/water_pipe.py#L8-L12)

`tests/test_warmup.py` 用独立子进程验证启动链路不会提前加载 CoolProp；`tests/test_duct.py` 覆盖 Colebrook-White、Darcy-Weisbach 与反查逻辑，这些测试共同构成本模块的行为契约。

**Section sources**
- [backend/tests/test_warmup.py:1-84](file://backend/tests/test_warmup.py#L1-L84)
- [backend/tests/test_duct.py:1-104](file://backend/tests/test_duct.py#L1-L104)

## SI 单位约定与 `air_properties`

`fluid.py` 顶部明确声明全部 SI 单位体系：长度 m、速度 m/s、体积流量 m³/s、压力 Pa、比摩阻 Pa/m、密度 kg/m³、运动黏度 m²/s。所有公共函数的名称后缀基本遵循输入参数的实际物理量词尾，例如 `q_m3s`、`d_m`、`roughness_m`、`p_pa`、`t_c`。这种命名策略比隐式约定更利于调试报错信息。

`air_properties(t_c, p_pa=101325.0)` 是当前首屏和默认流体密度使用的核心函数，其设计要点：

| 输出键 | 含义 | 单位 |
|---|---|---|
| `t_c` | 输入温度 | ℃ |
| `p_pa` | 输入压力 | Pa |
| `rho_kgm3` | 密度 | kg/m³ |
| `mu_pas` | 动力黏度 | Pa·s |
| `nu_m2s` | 运动黏度 | m²/s |
| `cp_jkgk` | 定压比热 | J/(kg·K) |
| `lambda_wmk` | 导热系数 | W/(m·K) |
| `pr` | 普朗特数 | 无量纲 |

密度采用理想气体定律，以标准干空气常数 `R_DA = 287.05` J/(kg·K) 为基准；动力黏度按 Sutherland 公式由参考黏度 `MU_0 = 1.716e-5` Pa·s 与 `SUTHERLAND_S = 110.4` K 外推；`cp` 固定为 `1006.0` J/(kg·K)，导热系数按 `(T / 293.15) ** 0.9` 缩放。该模型对 -173 ~ 200 ℃ 做显式区间校验，超出范围通过 `require` 抛出 `DomainError("AIR_T_OUT_OF_RANGE")`，避免静默进入不合理的热力学区域。

这一实现与 dry_air 中基于 CoolProp Air（R729）的真实物性形成互补：前者是轻量、零依赖、适用于风管和局部阻力的“工程近似”，后者提供带适用域截断、可回退基准偏移的状态点。常温常压下两者密度偏差小于 0.2%，因此 API 默认介质可以安全沿用 `fluid.air_properties`。

**Section sources**
- [backend/app/core/fluid.py:1-39](file://backend/app/core/fluid.py#L1-L39)
- [backend/app/core/dry_air.py:1-70](file://backend/app/core/dry_air.py#L1-L70)

## 沿程阻力与流量速度管线

### `friction_factor`：Re 判据与 Colebrook-White 迭代

`friction_factor(re, rel_roughness)` 接收两个输入：雷诺数和相对粗糙度。注意第二个参数已经是 `roughness_m / d_m`，不是绝对粗糙度；调用方包括 `darcy_weisbach`、`duct.duct_friction` 以及风管面积等价计算路径。

判定分支如下：

1. `re ≤ 2300` 直接返回 `64 / re`，这是圆管充分发展层流的理论解。
2. 湍流分支先用 Blasius 光滑管初值 `0.3164 / Re^0.25`，再用 `max(lam, 0.005)` 防止初值过小导致迭代初期数值不稳定。
3. 最多循环 80 次，每次用 Colebrook-White 的 `1 / sqrt(λ)` 形式更新：
   - `rhs = -2 · log10(rel_roughness / 3.7 + 2.51 / (Re · sqrt(λ)))`
   - 新值取半步阻尼 `new = 0.5 · new + 0.5 · lam`，提升对大粗糙度的鲁棒性
   - 收敛容差为 `abs(new - lam) < 1e-12`
4. 若 80 次仍未收敛，返回最后一次阻尼后的值，而不是继续发散；这是一个有界代价的设计，因为工程目标通常只需要两位有效精度，而 `1e-12` 已远高于仪器误差要求。

Blasius 初值使光滑管在高 Re 区间的迭代次数保持在 5 次左右；加入 `rel_roughness` 后，Colebrook-White 是非线性隐式方程，无法解析求解，这也是必须采用迭代的根本原因。

### `darcy_weisbach`：一次完整的水力单元

`darcy_weisbach(q_m3s, d_m, rho, nu, roughness_m)` 是一个自洽的单元：先算过流面积，再得流速 `v = q / area`，接着 `Re = v · d / nu`，然后传入 `friction_factor(re, roughness_m / d_m)` 得到 λ，最后按 Darcy-Weisbach 公式给出比摩阻 `rm = λ / d · ρ · v² / 2`。返回值包含 `v_mps`、`re`、`lambda`、`rm_pam`、`area_m2` 五个键，便于上层同时判断流态与损失量级。

输入通过 `require` 做正数校验，非法流量抛 `FLOW_NONPOSITIVE`，非法管径抛 `DIAMETER_NONPOSITIVE`。`test_duct.py` 中的手算用例将 `q = 2.777...` m³/s、`d = 0.63` m、`ρ = 1.2` kg/m³、`ν = 15.06e-6` m²/s、`ε = 0.15e-3` m 的四个输出分别与理论值比对，其中 `rm_pam ≈ 1.2278 ± 0.01`，这既是接口契约也是回归保护。

```mermaid
flowchart TD
    Enter(["进入 darcy_weisbach"]) --> CheckQ["校验 q_m3s > 0"]
    CheckQ -->|"失败"| FlowNonPos["抛出 FLOW_NONPOSITIVE"]
    CheckQ -->|"成功"| Area["area = π · d_m² / 4"]
    Area --> V["v = q_m3s / area"]
    V --> Re["re = v · d_m / nu"]
    Re --> CheckRel["rel_roughness = roughness_m / d_m"]
    CheckRel --> Laminar{"re < 2300 ?"}
    Laminar -->|"是"| Lam["λ = 64 / re"]
    Laminar -->|"否"| Blasius["lam = max(0.3164 / Re^0.25, 0.005)"]
    Blasius --> Iterate["Colebrook-White 至多 80 轮<br/>收敛容差 1e-12"]
    Iterate --> Rm["rm_pam = λ / d · ρ · v² / 2"]
    Lam --> Rm
    Rm --> Return(["返回 v_mps、re、lambda、rm_pam、area_m2"])
    FlowNonPos --> Return
```

**Diagram sources**
- [backend/app/core/fluid.py:41-80](file://backend/app/core/fluid.py#L41-L80)

**Section sources**
- [backend/app/core/fluid.py:41-80](file://backend/app/core/fluid.py#L41-L80)
- [backend/tests/test_duct.py:22-40](file://backend/tests/test_duct.py#L22-L40)

### `velocity_from_flow`：最小口径工具

`velocity_from_flow(q_m3s, d_m)` 是 `darcy_weisbach` 的速写版本，只做 `v = q / (π · d² / 4)`，并保留相同的正数校验。它被上层复用，使得“已知流量与管径只需速度”的场景不需要承担 Reynolds 数与摩擦系数的额外计算成本。

该函数的职责边界很窄，因此在维护时需要特别注意：任何新增的物理修正都应优先落到 `darcy_weisbach`，而不是修改这个速写函数，否则会绕过 `friction_factor` 的使用者。

**Section sources**
- [backend/app/core/fluid.py:81-85](file://backend/app/core/fluid.py#L81-L85)

## 管径反查：`solve_diameter_for_rm`

当设计条件给的是目标比摩阻而非直径时，需要反解管径。`darcy_weisbach` 给出的 `rm` 随直径单调递减：管越粗，流速越低、摩擦损失越小。因此可用二分法在闭区间 `[d_min, d_max]` 上求解。

关键设计：

| 参数 | 含义 | 默认值 |
|---|---|---|
| `q_m3s` | 体积流量 | — |
| `rm_target` | 目标比摩阻 | — |
| `rho` | 密度 | — |
| `nu` | 运动黏度 | — |
| `roughness_m` | 绝对粗糙度 | — |
| `d_min` | 搜索下界 | 0.02 m |
| `d_max` | 搜索上界 | 5.0 m |

算法流程：

1. 校验流量为正、比摩阻目标为正。
2. 内建闭包 `rm_at(d)` 用 `darcy_weisbach` 计算给定管径对应的比摩阻。
3. 先做边界可行性检查：
   - 若 `rm_at(d_min) < rm_target`，说明即使最小管径也达不到目标，抛 `RM_TOO_LARGE`，建议增大目标或减小流量；
   - 若 `rm_at(d_max) > rm_target`，说明最大管径仍高于目标，抛 `RM_TOO_SMALL`，建议减小目标或增大流量。
4. 进行至多 120 次二分迭代：`mid = 0.5 · (lo + hi)`，若 `rm_at(mid) > rm_target` 则 `lo = mid`，否则 `hi = mid`。
5. 区间宽度降到 `1e-7` m 时提前退出，返回 `(lo + hi) / 2`。

`d_min = 0.02` m 接近暖通工程中常用小管径下限，`d_max = 5.0` m 覆盖了大型通风主管道；`1e-7` m 的终止精度远低于制造公差，因此实际限制主要来自边界检测。

```mermaid
flowchart TD
    Start(["进入 solve_diameter_for_rm"]) --> InputCheck["校验 q 与 rm_target 为正"]
    InputCheck --> Define["定义 rm_at(d)"]
    Define --> Bounds["[lo, hi] = [d_min, d_max]"]
    Bounds --> TooLarge{"rm_at(lo) < rm_target ?"}
    TooLarge -->|"是"| RaiseLarge["抛出 RM_TOO_LARGE"]
    TooLarge -->|"否"| TooSmall{"rm_at(hi) > rm_target ?"}
    TooSmall -->|"是"| RaiseSmall["抛出 RM_TOO_SMALL"]
    TooSmall -->|"否"| Bisection["二分至多 120 次"]
    Bisection --> Converge{"hi - lo < 1e-7 ?"}
    Converge -->|"否"| Loop["更新 lo 或 hi"]
    Loop --> Bisection
    Converge -->|"是"| Result(["返回 0.5 · (lo + hi)"])
    RaiseLarge --> End(["结束"])
    RaiseSmall --> End
    Result --> End
```

**Diagram sources**
- [backend/app/core/fluid.py:87-119](file://backend/app/core/fluid.py#L87-L119)

`test_duct.py` 中的“反向 q→rm”用例正是这一闭环的验收方式：先反解出直径，再代回 `duct.duct_friction` 验证最终 `rm_pam` 与目标一致（相对误差优于 `1e-6`）。

**Section sources**
- [backend/app/core/fluid.py:87-119](file://backend/app/core/fluid.py#L87-L119)
- [backend/tests/test_duct.py:60-70](file://backend/tests/test_duct.py#L60-L70)

## CoolProp 延迟预热：`_LazyModule`、`start()`、`ready()`、`version()`

`coolprop_rt.py` 的核心思路是把“能否导入 CoolProp”和“何时导入 CoolProp”拆成两条独立控制线。

### 延迟代理 `_LazyModule`

`CP = _LazyModule()` 只在模块级创建一个轻量实例。真正读取任何属性时，`__getattr__` 才调用 `ensure()`，由后者决定是否需要同步执行 `importlib.import_module("CoolProp.CoolProp")`。

这样做的好处是：

- 所有 `from .coolprop_rt import CP` 都是无副作用的快速赋值；
- 只有第一次访问 `CP.PropsSI(...)` 才发生磁盘 I/O、动态链接和 C 初始化；
- 模块内的其他属性仍可像普通模块一样使用，例如代码内部对 `CP.set_reference_state`、`CP.PhaseSI`、`CP.__version__` 的访问。

`version()` 优先从 `importlib.metadata.version("CoolProp")` 读取包元数据，只有在元数据不可用时才降级为触发一次完整导入。这是极少数会主动引入导入点的路径之一，但它发生在元数据查询失败后，且通常只执行一次。

### 启动锁与单例化 `start()`

```text
global _warmup_started  # 线程间语义：是否已经发起过一次预热
global _module          # 已导入模块或 None
global _error           # 导入期间抛出的异常
```

`start()` 的行为特征：

1. 取得 `_start_lock`，判断 `_warmup_started` 为真或 `_module is not None` 就直接返回，保证同一时刻只有一个后台线程被创建。
2. 置位 `_warmup_started` 后，以 `daemon=True` 启动名为 `coolprop-warmup` 的线程调用 `_load()`。
3. 重复调用无害——第二次进入会被互斥块挡住。

`_load()` 用 `try/except BaseException` 包裹导入，捕获到的原始异常保存到 `_error` 并记录日志；不在此处吞掉异常，也不把它包装成新类型。这样 `ensure()` 可以把原异常重新抛出，上游的 `DomainError("AIR_CALC_FAILED", "物性库未就绪或不可用")` 仍能拿到底层原因，符合“保持既有报错语义”的设计目标。

### `ensure()`：并发安全的真正获取

`ensure()` 的顺序很重要：

1. `_module is not None` → 直接返回，走零开销快路径。
2. `_error is not None` → 立即重新抛出保存的原始异常。
3. 调用 `_load()` 执行一次可能阻塞的导入。
4. 如果 `_module` 仍然为 None，抛出 `_error` 或统一的 `ImportError(f"{MODULE_NAME} 加载失败")`。

Python 的模块级导入锁保证了即使多个协程同时到达第 3 步，也不会出现重复初始化；但需要注意的是，这个保护只能防止模块内容重复执行，不能替代显式的 `_error` 检查——后者让导入失败的调用立刻短路，无需等待另一个正在导入的协程。

### `ready()`：仅读探测

`ready()` 返回 `_module is not None`。它是一个原子读，没有任何导入副作用，适合放在 UI 展示、`/meta` 补充字段、以及服务健康报告中。注意它不能用于判定“物性计算已完成”，只能判定“模块已加载”。

```mermaid
stateDiagram-v2
    [*] --> 未初始化
    未初始化 --> 已标记预热 : start()
    已标记预热 --> 已标记预热 : 再次调用 start()
    已标记预热 --> 已就绪 : 后台线程 _load() 成功
    已标记预热 --> 已错误 : 后台线程 _load() 抛出异常
    已就绪 --> 已就绪 : ensure() 命中缓存
    已错误 --> 已错误 : ensure() 直接重抛
```

**Diagram sources**
- [backend/app/core/coolprop_rt.py:28-84](file://backend/app/core/coolprop_rt.py#L28-L84)

**Section sources**
- [backend/app/core/coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)

## SSE 首次心跳触发预热与超时行为

预热有两个入口，二者共享同一个 `start()`：

| 触发时机 | 触发位置 | 目的 |
|---|---|---|
| 无浏览器页面模式 | `main.main` 的 `announce_and_open` | 脚本/桌面客户端场景尽早完成预热 |
| 有浏览器连接 | `routes._events` 的 SSE 首个心跳之后 | 避开首屏请求，用户完成页面前完成预热 |

`sse/events` 生成 `retry: 2000\n\n: connected` 后进入循环，每间隔 `STREAM_PING_S` 发送一个 `: ping`。只要连接仍处于活跃状态，就会再次调用 `coolprop_rt.start()`。由于 `start()` 自带幂等锁，连续心跳只会生效一次。

选择“首次心跳完成后预热”的原因很直观：

- SSE 的连接建立与首次心跳发生在页面 HTML 加载与主要前端 JS 执行之后，此时浏览器空闲线程占比较高；
- 首屏的生命周期路径已被测试保障不得导入 CoolProp：健康检查 `/api/v1/health`、能力清单 `/api/v1/meta`、湿空气状态点 `/api/v1/state/point` 都不应等待物性库；
- 制冷剂和蒸汽的界面通常在用户点击对应介质后才打开，预热窗口与用户意图匹配良好。

关于“超时”需要注意三个不同层面：

1. **GIL 阻塞层面**：导入阶段长时间持有 GIL，此时服务器整体吞吐下降。这正是延迟预热的动机。
2. **HTTP 层**：`/lifecycle/stream` 是 SSE，不会因为一次心跳未完成而提前断开，直到服务端关闭连接或客户端断开。
3. **业务预期层面**：若在预热开始后立即调用 `CP.PropsSI`，`ensure()` 中的 `_load()` 会是同步调用，会阻塞当前协程直至导入完成。若系统部署中 `CoolProp.CoolProp` 因缺失二进制或平台不兼容而始终失败，`ensure()` 抛出的是保存的原异常，而非普通的 `DomainError`。调用方若无 `try/except`，FastAPI 会把未处理异常转为 HTTP 500；若上层再捕获为业务异常并转译，可能出现 422 形式的客户端可读消息。`test_meta_fluids_appear_only_after_warmup` 通过先 `ensure()`、再请求 `/meta` 的方式，确认预热成功后才会填充临界参数。

**Section sources**
- [backend/app/api/v1/routes.py:205-224](file://backend/app/api/v1/routes.py#L205-L224)
- [backend/app/main.py:145-162](file://backend/app/main.py#L145-L162)
- [backend/tests/test_warmup.py:48-66](file://backend/tests/test_warmup.py#L48-L66)

## `fluid.py` 与 dry_air、refrigerant、steam 的依赖方向

依赖关系不是双向对等的。`fluid.py` 是叶子模块，只依赖 `errors.DomainError` 和标准库；而 dry_air、refrigerant、state、steam 指向 `coolprop_rt.CP`。water_pipe 和 duct、local_loss 则根据介质选择不同的路径。

```mermaid
graph LR
    fluid["core.fluid"]
    coolprop_rt["core.coolprop_rt"]
    dry_air["core.dry_air"]
    refrigerant["core.refrigerant"]
    state["core.state"]
    steam["core.steam"]
    water_pipe["core.water_pipe"]
    duct["core.duct"]
    local_loss["core.local_loss"]

    duct --> fluid
    local_loss --> fluid
    water_pipe --> fluid
    water_pipe --> coolprop_rt
    dry_air --> fluid
    dry_air --> coolprop_rt
    state --> dry_air
    state --> refrigerant
    state --> steam
    steam --> coolprop_rt
    refrigerant --> coolprop_rt
```

**Diagram sources**
- [backend/app/core/fluid.py:1-119](file://backend/app/core/fluid.py#L1-L119)
- [backend/app/core/coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)
- [backend/app/core/dry_air.py:20-24](file://backend/app/core/dry_air.py#L20-L24)
- [backend/app/core/refrigerant.py:10-15](file://backend/app/core/refrigerant.py#L10-L15)
- [backend/app/core/steam.py:8-12](file://backend/app/core/steam.py#L8-L12)
- [backend/app/core/state.py:1-10](file://backend/app/core/state.py#L1-L10)
- [backend/app/core/water_pipe.py:8-12](file://backend/app/core/water_pipe.py#L8-L12)
- [backend/app/core/duct.py:9-9](file://backend/app/core/duct.py#L9-L9)

dry_air 是唯一同时消费两条路径的模块。它保留 `fluid.air_properties` 作为风管与局部阻力默认密度的等价口径，而把状态点、相区名、临界参数与适用范围交给 CoolProp Air（R729），并在温度高于 1300 K 时给出提示而不拦截。`tests/test_duct.py` 明确断言两种密度模型在常温常压下的差异很小。

`water_pipe.py` 的情况恰好相反：它用 CoolProp IF97 计算水的 ρ、cp、μ、λ、Pr，再调用 `fluid.darcy_weisbach` 与 `fluid.solve_diameter_for_rm`。也就是说，`fluid` 在这里是“通用阻力计算骨架”，具体物性由上游注入。这解释了为什么 `darcy_weisbach` 的签名要求传入 `rho` 和 `nu`，而不是自己再调用 `air_properties`。

**Section sources**
- [backend/app/core/dry_air.py:20-24](file://backend/app/core/dry_air.py#L20-L24)
- [backend/app/core/water_pipe.py:8-25](file://backend/app/core/water_pipe.py#L8-L25)
- [backend/app/core/state.py:1-10](file://backend/app/core/state.py#L1-L10)
- [backend/tests/test_duct.py:52-60](file://backend/tests/test_duct.py#L52-L60)

## 常见问题排查

### 问题一：物性库未就绪时报 422 或 500

这类问题的本质是“CoolProp 导入失败，但调用路径没有提前阻断”。可按以下步骤定位：

1. 先调用 `ready()`。若返回假，说明尚未完成预热，也未尝试过导入。
2. 若准备就绪，再用 `version()` 看是否能从包元数据读到版本号。`version()` 能正常工作不代表 `CoolProp.CoolProp` 可导入，只说明元数据存在。
3. 明确触发 `ensure()`，观察其抛出的异常类型：
   - 导入期间的原始异常会被保存并重新抛出；
   - 若 `_module` 仍为 None，会走到统一的 `ImportError(f"{MODULE_NAME} 加载失败")`；
   - 若已有保存异常，会直接重新抛出那个原始异常。
4. FastAPI 未处理的 Python 异常一般映射为 500。如果上层把异常包装为 `DomainError`，则客户端收到 422 及 JSON body。所以 422/500 的分歧往往不在 `coolprop_rt`，而在调用处的 `try/except DomainError` 边界。
5. 使用后端日志查看 `"CoolProp 加载失败"` 条目，它打印了原始异常的堆栈，可用于区分“缺少二进制扩展”“Python 版本不兼容”“安装不完整”等不同根因。

`tests/test_warmup.py` 的三个关键断言可作为诊断模板：导入 `app.main` 不应加载 CoolProp、健康检查与状态点返回 200 且不阻塞物性库、预热完成前 `/meta` 的首个流体不含 `t_critical_k`。

### 问题二：冷启动抖动难以定位

冷启动抖动通常来自两类干扰：

| 表现 | 可能来源 | 排查方法 |
|---|---|---|
| 首次请求明显卡顿 | 某个启动路径意外触发了 `from .coolprop_rt import CP` 的属性访问 | 运行 `test_importing_app_does_not_load_coolprop` 的子进程脚本 |
| 首次状态点请求慢 | `coolprop_rt.start()` 被延后到后续心跳 | 检查当前请求是否经过 SSE 的 `/lifecycle/stream` 事件头 |
| 首次响应突然变快 | 后台预热线程提前完成任务 | 正常现象；可通过 `ready()` 确认预热完成顺序 |
| 随机 500 | 后台导入失败，`ensure()` 在随后请求中被同步触发 | 检查日志中的 `CoolProp 加载失败` 及上层是否吞掉了异常 |

`test_first_screen_requests_do_not_load_coolprop` 建议在独立解释器中复现，因为同进程的其他测试可能已经导入过 CoolProp，导致“未加载”断言失效。

### 问题三：摩擦系数或比摩阻不符合经验值

| 症状 | 可能原因 | 排查依据 |
|---|---|---|
| 高 Re 下 λ 偏低 | `rel_roughness` 传了绝对粗糙度而非相对值 | `friction_factor` 只接受 `K/d` |
| 低 Re 结果不是 `64/Re` | `re` 传的是负值或极小数，被 `require` 拒绝 | `RE_INVALID` |
| 反查管径抛 `RM_TOO_LARGE` | 目标比摩阻低于最小管径产生的损失 | 增大 `rm_target` 或减小流量 |
| 反查管径抛 `RM_TOO_SMALL` | 目标比摩阻高于最大管径产生的损失 | 降低 `rm_target` 或增大流量 |
| 二分未精确收敛 | 目标落在 `[d_min, d_max]` 之外 | 调整边界或改用更大搜索区间 |

`test_laminar_friction` 断言 `friction_factor(1000, 0.001)` 接近 `0.064`，即 `64 / 1000`，可作为回归基线。

**Section sources**
- [backend/app/core/coolprop_rt.py:40-80](file://backend/app/core/coolprop_rt.py#L40-L80)
- [backend/app/core/fluid.py:41-119](file://backend/app/core/fluid.py#L41-L119)
- [backend/tests/test_warmup.py:27-84](file://backend/tests/test_warmup.py#L27-L84)
- [backend/tests/test_duct.py:12-40](file://backend/tests/test_duct.py#L12-L40)

## 结论

`fluid.py` 和 `coolprop_rt.py` 分别承担了可预测的工程计算与昂贵的第三方物性库两条路径。两者的配合关系可以用一句话概括：**能用 SI 基础空气物性与代数方程解决的问题，一律留在 `fluid`；只有真正需要真实流体状态方程时才通过 `_LazyModule` 触及 CoolProp。**

实现上的几个设计决策值得延续：

1. 全函数以 SI 命名后缀表达输入物理量，避免隐式单位假设。
2. `friction_factor` 同时维护层流分支、Blasius 初值、阻尼迭代与硬容差，使其既准确又不至于无限循环。
3. `darcy_weisbach` 与 `solve_diameter_for_rm` 互相可逆，使“按比摩阻选型”和“按管径计算”能形成闭环验证。
4. `coolprop_rt` 的 `_LazyModule`、幂等 `start()`、`ready()`、`ensure()`、`version()` 五件套，把模块导入成本从固定成本变成按需可变成本。
5. SSE 首次心跳预热把 GIL 占用与用户完成首屏绑定起来，并通过测试保障健康检查、能力清单、湿空气状态点不被阻塞。

遇到异常时，首选顺序是：`ready()` 探测状态 → `version()` 核对包信息 → `ensure()` 精确定位导入失败原因 → 结合后端日志中的 `CoolProp 加载失败` 与单元测试提供的子进程隔离用例复现。对于阻力计算问题，应先确认 Re 判据、相对粗糙度取值和二分搜索边界，再怀疑实现本身。