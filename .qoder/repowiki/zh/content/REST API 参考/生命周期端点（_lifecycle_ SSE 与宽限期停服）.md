# 生命周期端点（/lifecycle* SSE 与宽限期停服）

<cite>
**本文引用的文件**   
- [backend/app/lifecycle.py](file://backend/app/lifecycle.py)
- [backend/app/api/v1/routes.py](file://backend/app/api/v1/routes.py)
- [backend/app/api/v1/schemas.py](file://backend/app/api/v1/schemas.py)
- [backend/app/core/coolprop_rt.py](file://backend/app/core/coolprop_rt.py)
- [backend/tests/test_lifecycle.py](file://backend/tests/test_lifecycle.py)
- [backend/tests/test_warmup.py](file://backend/tests/test_warmup.py)
- [frontend/js/app.js](file://frontend/js/app.js)
- [frontend/js/api.js](file://frontend/js/api.js)
</cite>

## 目录

1. [设计目标与工作流概览](#设计目标与工作流概览)
2. [端点总览](#端点总览)
3. [GET /lifecycle：状态读取](#get-lifecycle状态读取)
4. [POST /lifecycle：策略修改](#post-lifecycle策略修改)
5. [POST /lifecycle/leave：关闭页面通知](#post-lifecycleleave关闭页面通知)
6. [GET /lifecycle/stream：SSE 心跳、预热与宽限期停服](#get-lifecyclestreamsse-心跳预热与宽限期停服)
7. [浏览器订阅示例与服务端日志](#浏览器订阅示例与服务端日志)
8. [生命周期状态机与守护线程时序](#生命周期状态机与守护线程时序)
9. [依赖分析](#依赖分析)
10. [常见问题](#常见问题)
11. [小结](#小结)

## 设计目标与工作流概览

本模块解决“本地计算服务何时退出”的问题：用户打开一个网页开始做热力参数查询，页面可能需要几秒到几十秒完成物性库加载与迭代；如果此时用户刷新或关闭标签页，服务端不应立即退出，否则正在进行的计算会被中断。实现思路是把“进程存活与否”和“有没有活跃页面”这两个问题解耦：

- **活跃页面计数**：每个前端页面在加载时创建一段全局连接标识 `conn`，通过 `connect()` 登记，每次断开或显式 `leave()` 时释放。当计数回到零时记录进入空状态的单调时间戳 `_empty_since`。
- **策略开关**：`close_on_leave` 默认 `True`，保存在 `%LOCALAPPDATA%\HVACThermoQuery\settings.json`。为 `False` 时永远不清理。
- **宽限期**：从第一个空闲时刻起等待 `grace_s=3.0` 秒。在此期间若有任何新连接（刷新重连、其他标签页打开），清空计时器并继续运行；超过宽限期后把 `_stopping` 置为 `True`，再调用 `uvicorn.Config.should_exit` 请求 uvicorn 执行 `timeout_graceful_shutdown=3` 的优雅退出。

这个机制有三个典型场景：

```mermaid
flowchart TD
    Start(["页面加载"]) --> Connect["建立 GET /lifecycle/stream?<br/>conn=随机ID"]
    Connect --> CountUp["计数器 +1<br/>_empty_since 归零"]
    CountUp --> PingLoop["每 2.5 秒发送一次 :ping"]
    PingLoop --> FirstPing{"首次心跳?"}
    FirstPing -->|是| Warmup["调用 coolprop_rt.start()<br/>后台预热 CoolProp"]
    FirstPing -->|否| Continue["继续等待下一个心跳"]
    Warmup --> Continue
    Continue --> Disconnect{"连接断开或收到 leave?"}
    Disconnect -->|仍是最后一条| EmptyStart["_empty_since = now"]
    EmptyStart --> Grace["等待 grace_s=3 s 宽限期"]
    Grace --> GraceOK{"期间又有新连接?"}
    GraceOK -->|有| Clear["_empty_since = None"]
    Clear --> CountUp
    GraceOK -->|无| Stop["_stopping = True<br/>触发 should_exit"]
    GraceOK -->|网络抖动误判| Stay["保持运行"]
    Stop --> Shutdown(["uvicorn 优雅退出"])
    Disconnect -->|仍有其它页面| Wait["等待其它页面也断开"]
```

**图表来源** 
- [backend/app/lifecycle.py:1-161](file://backend/app/lifecycle.py#L1-L161)
- [backend/app/api/v1/routes.py:186-224](file://backend/app/api/v1/routes.py#L186-L224)
- [frontend/js/app.js:2421-2475](file://frontend/js/app.js#L2421-L2475)

关键常量位于核心模块中：

| 名称 | 值 | 含义 |
| --- | --- | --- |
| `GRACE_S` | `3.0` | 无页面后的宽限秒数 |
| `TICK_S` | `0.5` | 守护线程唤醒周期 |
| `STREAM_PING_S` | `2.5` | SSE 心跳间隔 |
| `_grace_s` | 由构造传入，默认 `GRACE_S` | 实际生效的宽限期 |
| `_tick_s` | 由构造传入，默认 `TICK_S` | 实际生效的守卫周期 |

设置文件路径由环境变量 `HVAC_SETTINGS_PATH` 覆盖，默认解析为 `Path(LOCALAPPDATA)` 下的 `HVACThermoQuery/settings.json`；即使使用随机端口也会优先使用该绝对路径写入，保证重启后策略不丢失。

**本节来源**
- [backend/app/lifecycle.py:20-45](file://backend/app/lifecycle.py#L20-L45)
- [backend/tests/test_lifecycle.py:1-56](file://backend/tests/test_lifecycle.py#L1-L56)

## 端点总览

全部路由注册在同一 FastAPI 路由器中，统一走 `/api/v1/...` 前缀：

| 方法 | 路径 | 主要用途 | 认证 |
| --- | --- | --- | --- |
| `GET` | `/api/v1/lifecycle` | 返回 `close_on_leave` 与当前连接数 | 无 |
| `POST` | `/api/v1/lifecycle` | 修改策略并写回 `settings.json` | 无 |
| `POST` | `/api/v1/lifecycle/leave` | 页面卸载时提前注销连接 | 无 |
| `GET` | `/api/v1/lifecycle/stream` | SSE 实时事件流，承载心跳与首次物性库预热 | 无 |

客户端封装位于 `frontend/js/api.js` 的 `api.lifecycle()` 与 `api.setLifecycle(closeOnLeave)`，以及 `lifecycleStreamUrl(conn)` / `lifecycleLeaveUrl(conn)` 两个辅助函数；`initLifecycle()` 负责生成 `conn`、建立 `EventSource`、绑定 `pagehide` 事件并在聚焦时重新拉取设置。

**本节来源**
- [backend/app/api/v1/routes.py:186-224](file://backend/app/api/v1/routes.py#L186-L224)
- [frontend/js/api.js:35-51](file://frontend/js/api.js#L35-L51)
- [frontend/js/app.js:2421-2475](file://frontend/js/app.js#L2421-L2475)

## GET /lifecycle：状态读取

- **作用**：向页面同步当前策略与活跃页面计数，供前端控件渲染初始态，并在页面获得焦点后主动刷新以保持一致。
- **请求**：无路径参数、无请求体。
- **响应**：`{ "close_on_leave": true/false, "pages": number }`。

内部实现直接委托给单例 `Lifecycle.status()`：在 `_lock` 保护下取出 `self._close_on_leave` 和 `len(self._connections)`。该字段同时用于两个目的——控制是否能在无页面时退出，以及作为前端显示文案。

需要注意 `pages` 只统计已通过 `connect()` 登记过的连接。由于 SSE 建立成功后才 `connect()`，而 `close_on_leave` 的初始值在 `__init__` 中即被写为 `True`，所以第一次调用时 `pages` 恒为 `0`，这是正常行为而非错误。单元测试 `test_default_close_on_leave` 正是以这个期望落断言。

**本节来源**
- [backend/app/lifecycle.py:64-68](file://backend/app/lifecycle.py#L64-L68)
- [backend/app/api/v1/routes.py:186-189](file://backend/app/api/v1/routes.py#L186-L189)
- [backend/tests/test_lifecycle.py:12-15](file://backend/tests/test_lifecycle.py#L12-L15)

## POST /lifecycle：策略修改

- **作用**：持久化新的关页停服策略。
- **请求体**：`LifecyclePolicyRequest`，只有一个布尔字段 `close_on_leave`。
- **响应**：同 `GET /lifecycle` 的统一结构 `{ close_on_leave, pages }`。

写入时先更新内存，若策略改为开启则主动把 `_empty_since` 置为 `None`，避免“刚改完策略就立刻停服”；随后通过 `_save()` 用 `json.dumps({"close_on_leave": ...})` 写出 JSON，父目录按 `mkdir(parents=True, exist_ok=True)` 递归创建，抛出 `OSError` 时静默忽略以保证 UI 仍可用。

这里有一个值得注意的细节：`set_close_on_leave` 在拿到锁之后**没有**再读一次 `enabled` 判断，因此“开→关”同样会重写磁盘，不过因为写入的是相同内容，影响可忽略。若希望减少不必要 IO，可以把保存逻辑包进 `if enabled:` 分支。

**本节来源**
- [backend/app/api/v1/schemas.py:223-224](file://backend/app/api/v1/schemas.py#L223-L224)
- [backend/app/lifecycle.py:70-90](file://backend/app/lifecycle.py#L70-L90)
- [backend/app/api/v1/routes.py:191-194](file://backend/app/api/v1/routes.py#L191-L194)
- [backend/tests/test_lifecycle.py:17-21](file://backend/tests/test_lifecycle.py#L17-L21)

## POST /lifecycle/leave：关闭页面通知

- **作用**：让后端在**浏览器真正关闭 TCP 连接之前**就移除对应连接，缩短停服检测延迟。
- **入参**：URL 查询字符串 `conn`，类型 `str`，长度受 FastAPI 校验约束 `min_length=1, max_length=64`。
- **响应**：`{ "ok": true }`。

它调用的 `Lifecycle.leave()` 与普通 `disconnect()` 的区别在于：

| 行为 | `leave(conn)` | `disconnect(conn)` |
| --- | --- | --- |
| 找不到连接时 | 直接 `pop`，不报错 | 查找不到则为 `count=0`，不会触发 `_empty_since` 标记 |
| 同一连接被重复调用 | 幂等删除 | 对已不存在连接也是幂等 |
| 计数归零 | 记 `_empty_since = time.monotonic()` | 同样记 `_empty_since` |

前端在 `pagehide` 事件中关闭 `EventSource` 后调用 `navigator.sendBeacon(lifecycleLeaveUrl(conn))`。`sendBeacon` 走的是后台队列，即使页面正在终止也能送达，且不阻塞导航；代码对其做了 `try / catch` 兜底，失败时仍然继续退出流程。

**本节来源**
- [backend/app/lifecycle.py:107-117](file://backend/app/lifecycle.py#L107-L117)
- [backend/app/api/v1/routes.py:196-200](file://backend/app/api/v1/routes.py#L196-L200)
- [frontend/js/app.js:2450-2454](file://frontend/js/app.js#L2450-L2454)
- [frontend/js/api.js:49-51](file://frontend/js/api.js#L49-L51)

## GET /lifecycle/stream：SSE 心跳、预热与宽限期停服

这是整个机制的心脏，承担四件事：**登记连接 → 发首帧握手 → 周期性心跳 → 首次心跳预热物性库**。

### 连接登记与握手

请求进入后立即执行 `lc.connect(conn)`，把该 `conn` 加入映射并把其引用计数加一，同时把 `_empty_since` 清为零。这意味着任何一次请求建立都会立刻结束“空状态计时”，从而天然免疫短暂的网络抖动。

握手帧由手动拼接的首行发出：

- 第一行 `retry: 2000\n\n` 告诉浏览器自动重连间隔为 2000 ms；
- 第二行 `: connected\n\n` 是一个注释事件（event type 为空），不会被 `EventSource.onmessage` 回调接收，仅用于确认通道已通。

这种手写方式规避了某些框架在 `StreamingResponse` 上对 `text/event-stream` 的特殊处理差异。

### 心跳循环

主循环的条件是 `not lc.stopping`，即一旦上游检测到 `_stopping == True` 就会跳出。每次迭代：

1. `await asyncio.sleep(STREAM_PING_S)` 阻塞 2.5 秒；
2. `await request.is_disconnected()` 探测对端是否已经断开，断了就直接 `break`，不再清理资源；
3. 调用 `coolprop_rt.start()` —— 因为 `start()` 内部用了 `_start_lock` 和 `_warmup_started` 双保险，多次心跳只会真正启动一次预热线程；
4. 通过 `yield ": ping\\n\\n"` 推一条不带 event type 的心跳，浏览器侧 `EventSource` 把它丢弃，但仍可维持连接不被闲置超时。

### 退出钩子

`finally` 块里的 `lc.disconnect(conn)` 保证无论 `break` 还是异常退出都会释放引用计数；如果它是最后一个连接，会把 `_empty_since` 记到“此刻”。随后 `_watch()` 守护线程在下次遍历到它时发现 `_empty_since` 已存在且超过 `grace_s`，就触发停止。

### 与进程退出的衔接

应用启动时会创建 `uvicorn.Config(..., timeout_graceful_shutdown=3)` 并启动服务，然后以 `lambda: setattr(server, "should_exit", True)` 注册 `stop_cb`。当 `_watch()` 决定停止时，先持有锁把 `_stopping` 置位、快照出 stop 回调，然后在**释放锁之后**调用它。释放锁后再调的原因是 `should_exit` 会在 `uvicorn` 内部竞争 GIL，长时间持有 FastAPI 内部锁可能放大死锁风险。

```mermaid
sequenceDiagram
    participant Browser as "浏览器"
    participant Route as "routes.lifecycle_stream"
    participant LC as "Lifecycle"
    participant WP as "coolprop_rt"
    participant Watch as "生命周期守护线程"
    participant Uvicorn as "uvicorn.Server"

    Browser->>Route: GET /lifecycle/stream?conn=xxx
    Route->>LC: connect(conn)
    Route-->>Browser: retry: 2000\n\n: connected\n\n
    Browser->>Route: (每 2.5 s 一次异步等待)
    Route->>Route: await request.is_disconnected()
    Route->>WP: start()
    Route-->>Browser: : ping\n\n
    Route->>LC: disconnect(conn) （连接关闭后）
    LC->>LC: _empty_since = now
    Note over Watch,LC: _watch 周期为 0.5 s
    Watch->>Watch: now - _empty_since >= grace_s ?
    Watch->>Watch: _stopping = True
    Watch->>Uvicorn: should_exit = True
    Uvicorn-->>Uvicorn: timeout_graceful_shutdown=3
```

**图表来源** 
- [backend/app/api/v1/routes.py:202-223](file://backend/app/api/v1/routes.py#L202-L223)
- [backend/app/lifecycle.py:119-156](file://backend/app/lifecycle.py#L119-L156)
- [backend/app/core/coolprop_rt.py:45-56](file://backend/app/core/coolprop_rt.py#L45-L56)

**本节来源**
- [backend/app/api/v1/routes.py:202-223](file://backend/app/api/v1/routes.py#L202-L223)
- [backend/app/lifecycle.py:119-156](file://backend/app/lifecycle.py#L119-L156)
- [backend/app/core/coolprop_rt.py:45-56](file://backend/app/core/coolprop_rt.py#L45-L56)
- [backend/app/main.py:141-167](file://backend/app/main.py#L141-L167)

## 浏览器订阅示例与服务端日志

### 客户端：fetch 获取设置 + EventSource 订阅心跳

前端代码遵循以下模式（此处给出路径索引，不展开源码正文）：

- 连接标识：通过 `crypto.randomUUID()` 生成，不可预测且不易重复；失败时退化为带时间戳的短 ID，见 `initLifecycle`。
- 设置初始化：构造 `EventSource` 后立刻把 `onerror` 设为空函数，屏蔽默认弹窗；随后在 `focus` 事件上再次 `api.lifecycle()`，确保多窗口切换后开关状态一致。
- 页隐藏：监听 `pagehide`，跳过 `event.persisted`（后退缓存），关闭 `EventSource` 并 `sendBeacon` 打一次 `lifecycleLeaveUrl(conn)`。
- 开关按钮：点击后通过 `api.setLifecycle(!enabled)` 切换，响应里直接套用 `applyStatus` 渲染。

对应的 API 封装集中在 `frontend/js/api.js` 中，`lifecycleStreamUrl` 拼成 `${BASE}/lifecycle/stream?conn=${encodeURIComponent(conn)}`，`lifecycleLeaveUrl` 拼成 `${BASE}/lifecycle/leave?conn=${encodeURIComponent(conn)}`。

```mermaid
flowchart LR
    Init["initLifecycle"] --> Conn["生成 conn 并构造 EventSource"]
    Conn --> Heartbeat["每 2.5 s 收到 : ping"]
    Heartbeat --> PageHide["pagehide 事件"]
    PageHide --> Close["source.close()"]
    Close --> Beacon["sendBeacon(/lifecycle/leave?conn=)"]
    Focus["focus 事件"] --> Sync["api.lifecycle() 拉取设置"]
```

**图表来源** 
- [frontend/js/app.js:2421-2475](file://frontend/js/app.js#L2421-L2475)
- [frontend/js/api.js:35-51](file://frontend/js/api.js#L35-L51)

### 服务端：日志关注点

服务端本身没有在生命周期路径上使用 `logger`，但有两个重要信号：

| 位置 | 内容 | 说明 |
| --- | --- | --- |
| `coolprop_rt.start()` 中的 `_load()` | `log.exception("CoolProp 加载失败")` | 物性库下载/安装有问题时会输出堆栈 |
| `Lifecycle._watch()` 的 `stop()` 调用 | `except Exception: pass` | 优雅退出失败时静默返回，不影响守护线程退出 |
| `uvicorn.Config(timeout_graceful_shutdown=3)` | — | 非强制 `os.kill`，允许未完成请求安全收尾 |

调试时可以重点关注：

1. 首次 `: ping` 到达时是否出现 `CoolProp 加载失败` 日志；
2. 若始终未停服，检查 `settings.json` 中的 `close_on_leave` 是否为 `false`；
3. 若立刻停服，检查是否在宽限期内有第二个 SSE 连接或 `connect` 再次命中。

**本节来源**
- [backend/app/core/coolprop_rt.py:25-56](file://backend/app/core/coolprop_rt.py#L25-L56)
- [backend/app/lifecycle.py:137-155](file://backend/app/lifecycle.py#L137-L155)
- [backend/app/main.py:155-167](file://backend/app/main.py#L155-L167)

## 生命周期状态机与守护线程时序

`Lifecycle` 是一个基于共享内存字典和 `threading.Lock` 的无外部存储的状态机。它的状态并不体现在类属性上，而是隐含于以下四个字段组合中：

```mermaid
stateDiagram-v2
    [*] --> 初始 : __init__(_close_on_leave=True, _seen_page=False)
    初始 --> 有页面 : connect(conn)
    有页面 --> 有页面 : connect 或 heartbeat
    有页面 --> 空计时 : disconnect / leave<br/>且计数器归零
    空计时 --> 有页面 : 任意 connect
    空计时 --> 空计时 : 仍在 grace 内
    空计时 --> 待停止 : 空计时 ≥ grace_s
    待停止 --> 已停止 : _stopping = True
    已停止 --> 退出 : 执行 stop_cb 后 return
```

**图表来源** 
- [backend/app/lifecycle.py:47-156](file://backend/app/lifecycle.py#L47-L156)

### 数据模型

| 字段 | 类型 | 默认 | 语义 |
| --- | --- | --- | --- |
| `_connections` | `dict[str, int]` | `{}` | 连接标识 → 引用计数 |
| `_close_on_leave` | `bool` | `True` | 策略开关 |
| `_seen_page` | `bool` | `False` | 是否有过页面访问，防止刚启动就停服 |
| `_empty_since` | `float \| None` | `None` | 进入空状态的时间点 |
| `_stopping` | `bool` | `False` | 已请求停止的屏障位 |
| `_stop_cb` | `Callable[[], None] \| None` | `None` | 停止回调，最终指向 `server.should_exit = True` |
| `_thread` | `Thread \| None` | `None` | 只允许启动一次的守护线程 |

### 线程协作

```mermaid
classDiagram
    class Lifecycle {
        -Path _settings_path
        -float _grace_s
        -float _tick_s
        -Lock _lock
        -dict~str,int~ _connections
        -bool _close_on_leave
        -bool _seen_page
        -float_or_None _empty_since
        -bool _stopping
        -Callable_or_None _stop_cb
        -Thread_or_None _thread
        +close_on_leave bool
        +stopping bool
        +status() dict
        +set_close_on_leave(bool) dict
        +connect(str) void
        +disconnect(str) void
        +leave(str) void
        +start_watchdog(stop) void
        -_load() void
        -_save() void
        -_watch() void
    }

    class Routes {
        +lifecycle_status() dict
        +lifecycle_set(req) dict
        +lifecycle_leave(conn) dict
        +lifecycle_stream(request, conn) StreamingResponse
    }

    class CoolPropRT {
        +start() void
        +ready() bool
        +ensure() module
        +version() string
    }

    class Main {
        +start_watchdog(callback)
    }

    Routes --> Lifecycle : "get_lifecycle()"
    Routes --> CoolPropRT : "start()"
    Lifecycle --> CoolPropRT : "间接预热"
    Main --> Lifecycle : "start_watchdog(lambda)"
```

**图表来源** 
- [backend/app/lifecycle.py:47-156](file://backend/app/lifecycle.py#L47-L156)
- [backend/app/api/v1/routes.py:186-224](file://backend/app/api/v1/routes.py#L186-L224)
- [backend/app/core/coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)

`start_watchdog` 内部用 `if self._thread is not None: return` 保证**单实例单线程**，并通过 `threading.Thread(..., daemon=True)` 让它在主线程退出时随进程回收。线程名为 `"lifecycle"`，便于通过线程名过滤日志。

**本节来源**
- [backend/app/lifecycle.py:47-156](file://backend/app/lifecycle.py#L47-L156)
- [backend/tests/test_lifecycle.py:23-56](file://backend/tests/test_lifecycle.py#L23-L56)

## 依赖分析

生命周期模块的依赖是单向且浅层的，几乎没有环形耦合：

```mermaid
graph TB
    subgraph "前端"
        AppJS["app.js<br/>initLifecycle"]
        ApiJS["api.js<br/>lifecycleStreamUrl / lifecycleLeaveUrl"]
    end

    subgraph "Web 路由层"
        Routes["api/v1/routes.py<br/>/lifecycle* 路由"]
        Schemas["api/v1/schemas.py<br/>LifecyclePolicyRequest"]
    end

    subgraph "业务内核"
        LifecycleMod["lifecycle.py<br/>Lifecycle 单例"]
        CoolProp["core/coolprop_rt.py<br/>延迟物性库"]
    end

    subgraph "宿主"
        MainPy["app/main.py<br/>uvicorn 启动 + watchdog"]
        SettingsFile[("HVACThermoQuery/settings.json")]
    end

    AppJS --> ApiJS
    ApiJS --> Routes
    Routes --> Schemas
    Routes --> LifecycleMod
    Routes --> CoolProp
    LifecycleMod --> SettingsFile
    MainPy --> LifecycleMod
    CoolProp --> CoolProp["系统包 CoolProp.CoolProp"]
```

**图表来源** 
- [backend/app/api/v1/routes.py:1-224](file://backend/app/api/v1/routes.py#L1-L224)
- [backend/app/lifecycle.py:1-161](file://backend/app/lifecycle.py#L1-L161)
- [backend/app/core/coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)
- [frontend/js/app.js:2421-2475](file://frontend/js/app.js#L2421-L2475)

耦合特点：

- 路由层只暴露 `get_lifecycle()` 工厂结果，对外部单例细节完全无感，因此可以替换实现。
- `coolprop_rt` 通过 `CP` 惰性代理被各内核模块共享，生命周期模块并不直接导入这些内核模块，避免了 `from .core import *` 带来的导入副作用。
- 唯一外部 I/O 是 `settings.json` 的读写，失败时被吞掉，保证可用性。
- 与 uvicorn 的唯一耦合点是 `main.py` 传进来的 `stop_cb`，生命周期模块对此一无所知。

## 常见问题

### 1. EventSource 重连风暴

**现象**：页面频繁刷新或网络波动导致大量 `GET /lifecycle/stream` 请求涌入。

**原因与对策**：

- 客户端侧 `retry: 2000` 指定了 2000 ms 最小重连间隔，浏览器会自动退避；同时连接成功就 `connect()` 把 `_empty_since` 清零，新连接本身就能抑制停机判断。
- 服务端没有上限并发限制，每个连接都持有一个 `asyncio.sleep(2.5)` 协程。在高刷场景下应留意 `GRACE_S=3` 与 `STREAM_PING_S=2.5` 的量级匹配——只要连接数不为零，守护线程不会推进到停机阶段。
- 若观察到连接泄露，确认前端没有在 `pagehide` 以外地方反复新建 `EventSource`；`initLifecycle` 只在 `btn` 存在时才执行一次，避免重复注册。

### 2. 宽限期内多次 `leave` 的计数器行为

**期望行为**：`leave(conn)` 是幂等的，多次调用不会产生负计数。

**依据**：`Lifecycle.leave` 直接 `self._connections.pop(conn, None)`，不存在也不抛异常；只有 `disconnect` 才做 `get(count) > 1` 的递减判断。因此对于同一个 `conn`，连续 `leave` 两次后连接数已经是 0，第二次不会再把 `_empty_since` 重新赋值——这对守护线程来说是安全的，因为 `now - _empty_since` 只会比上次更大。

测试 `test_connections_tracked` 覆盖了这条路径：`connect → connect → leave → disconnect` 的最终结果是 `pages=1`，证明 `leave` 直接删键而非递减。

### 3. 长时间连接导致的进程退出时机

这里有三个时间点需要区分：

| 序号 | 时间基准 | 说明 |
| --- | --- | --- |
| T0 | 最后一个 `disconnect` / `leave` 发生 | `_empty_since` 被记录 |
| T0 + grace_s | 守护线程检查判定通过 | 置 `_stopping = True` |
| T0 + grace_s + ~tick_s | `request.is_disconnected()` 返回 True | 跳出循环并 `disconnect` |
| T0 + grace_s + graceful_shutdown | uvicorn 完成优雅退出 | `timeout_graceful_shutdown=3` |

实际体验上，从“最后一格页签关闭”到“进程消失”大约是 **3 s + 守护线程最大半周期 + 3 s 关闭缓冲**，合计约 6.5–7.5 秒。这个范围来自两段“等待”：

1. 守护线程最多滞后半个 `TICK_S=0.5`；
2. uvicorn 的最大关闭缓冲为 3 s。

如果业务需要在极端情况下更快退出，可调小 `grace_s`，但代价是浏览器重连/网络抖动更容易触发误停。`test_watchdog_stops_after_last_page` 用 `grace_s=0.1, tick_s=0.01` 验证了最短路径，可作为参考尺度。

### 4. 为什么不用 `time.time()` 而用 `time.monotonic()`

`_empty_since` 比较使用 `time.monotonic()`，不受 NTP 调整、夏令时切换和系统手动调钟影响。这一点非常重要：如果把系统时间往前拨一秒，用 `time.time()` 的场景会出现“宽限期瞬间满足”而误停服务。

### 5. 关闭页面后服务没有停

按以下顺序排查：

1. 检查 `settings.json` 的 `close_on_leave` 是否为 `false`；
2. 确认页面确实建立了 SSE 连接——可通过浏览器 Network 面板确认 MIME 类型为 `text/event-stream`；
3. 确认 `pagehide` 事件中 `event.persisted` 不是 `true`，否则会跳过；
4. 若多个标签页共存，只有**所有标签页都关闭**才会进入空状态；
5. 查看 `CoolProp 加载失败` 日志——物性库加载失败不会阻止停服，但会让后续物性接口报异常，容易被误认为“卡住”。

### 6. 刷新页面不会误停

刷新时浏览器会先关闭旧 SSE，再打开新 SSE。`connect()` 在新连接上把 `_empty_since` 清零，因此空状态计时被重置。配合 `GRACE_S=3` 与 `STREAM_PING_S=2.5`，典型的刷新窗口（几百毫秒到一两秒）都在宽限期之内，不会触发停机。这正是 `test_watchdog_stops_after_last_page` 中先 `connect` 再 `disconnect` 才能触发停机的原因。

**本节来源**
- [backend/app/lifecycle.py:107-156](file://backend/app/lifecycle.py#L107-L156)
- [backend/tests/test_lifecycle.py:23-56](file://backend/tests/test_lifecycle.py#L23-L56)
- [frontend/js/app.js:2450-2454](file://frontend/js/app.js#L2450-L2454)
- [backend/app/main.py:155-167](file://backend/app/main.py#L155-L167)

## 小结

`/lifecycle` 这一组端点把“页面生命周期”和“进程生命周期”通过三个变量串在一起：

- `close_on_leave` 决定是否允许退出；
- `_connections` 的数量决定是否处于空闲期；
- `_empty_since` 决定空闲期是否已经超过宽限期。

SSE 既充当保活信道（每 2.5 秒一次心跳，维持连接不被代理/负载均衡器回收），又充当预热入口（首次心跳启动 `coolprop_rt.start()` 的后台热加载）。`sendBeacon` 提前 `leave` 收窄了从“用户真正离开”到“后端知道他离开了”之间的时间，使实际停服感知接近 `grace_s=3` 秒而不是更长的空闲超时。守护线程采用 `TICK_S=0.5` 轮询，用 `_stopping` 旗标作为优雅退出屏障，最终通过 `should_exit` 交给 uvicorn 的 `timeout_graceful_shutdown=3` 收尾，避免暴力杀死正在执行的计算任务。