# 数据集与元数据基础设施（dataset.py / metadata.py）

<cite>
**本文档引用的文件**   
- [backend/app/core/dataset.py](file://backend/app/core/dataset.py)
- [backend/app/core/metadata.py](file://backend/app/core/metadata.py)
- [backend/app/core/coolprop_rt.py](file://backend/app/core/coolprop_rt.py)
- [backend/app/core/refrigerant.py](file://backend/app/core/refrigerant.py)
- [backend/app/api/v1/routes.py](file://backend/app/api/v1/routes.py)
- [backend/app/data/version.json](file://backend/app/data/version.json)
- [docs/contracts/openapi-v1.json](file://docs/contracts/openapi-v1.json)
</cite>

## 目录

1. [功能定位](#功能定位)
2. [项目结构与调用关系](#项目结构与调用关系)
3. [数据集加载器：dataset.py](#数据集加载器datasetpy)
4. [元数据基础设施：metadata.py](#元数据基础设施metadatapy)
5. [关键算法与数据结构](#关键算法与数据结构)
6. [版本号与接口契约快照管理](#版本号与接口契约快照管理)
7. [扩展指南：新增单位与新数据表](#扩展指南新增单位与新数据表)
8. [常见问题排查](#常见问题排查)
9. [小结](#小结)

## 功能定位

`dataset.py` 与 `metadata.py` 共同构成项目的「工程数据」与「元数据」基础设施。两者的职责边界如下：

| 模块 | 主要职责 | 启动期是否必跑 | 首次调用是否阻塞 |
| --- | --- | --- | --- |
| `dataset.py` | 统一加载 CSV/JSON 工程数据、校验必填列、转换数值并缓存结果 | 是，由 `validate()` 驱动 | 按需 `@lru_cache` |
| `metadata.py` | 汇总版本、单位表、流体清单、风道与水管规格、默认值；对外暴露 `meta()`、`health()`、`convert()` | 否，按 API 请求懒求值 | `meta()` 预热前裁剪制冷剂信息字段 |

该设计满足两项约束：一是 NFR-04 要求规范类数据以 CSV/JSON 集中存放并在启动时校验；二是 BE-03 要求在数据缺失、列不全或为空时返回可读错误。同时，`metadata.meta()` 主动延迟 CoolProp 物性库导入，避免首屏 `/meta` 与 `/health` 成为预热瓶颈。

```mermaid
flowchart TD
    Start(["应用进程启动"]) --> Validate["调用 dataset.validate()"]
    Validate --> Version["data_version() 读取 version.json"]
    Validate --> Tables["逐个 load_csv() 解析"]
    Tables --> ValidateFittings["校验风管管件表结构"]
    ValidateFittings --> Cache["填充 @lru_cache 缓存"]
    Cache --> Ready(["可用"])
    Ready --> MetaAPI["GET /api/v1/meta"]
    Ready --> HealthAPI["GET /api/v1/health"]
    MetaAPI --> MetadataMeta["metadata.meta()"]
    MetadataMeta --> CheckReady{"CoolProp 已预热？"}
    CheckReady -->|是| FluidInfo["加载制冷剂基础信息"]
    CheckReady -->|否| CutFluids["仅返回 fluid/name/family"]
```

**图示来源**   
- [backend/app/core/dataset.py:348-376](file://backend/app/core/dataset.py#L348-L376)
- [backend/app/core/metadata.py:190-247](file://backend/app/core/metadata.py#L190-L247)
- [backend/app/api/v1/routes.py:28-46](file://backend/app/api/v1/routes.py#L28-L46)

## 项目结构与调用关系

### 核心文件

| 文件 | 角色 |
| --- | --- |
| [backend/app/core/dataset.py](file://backend/app/core/dataset.py) | 工程数据加载器，提供 `load_csv`、`data_version` 与各物理量专用加载函数 |
| [backend/app/core/metadata.py](file://backend/app/core/metadata.py) | 元数据聚合层，面向 REST 路由输出结构化字典 |
| [backend/app/core/coolprop_rt.py](file://backend/app/core/coolprop_rt.py) | CoolProp 延迟加载与后台预热入口 |
| [backend/app/core/refrigerant.py](file://backend/app/core/refrigerant.py) | 制冷剂物性与基准说明，被 `meta()` 用于物性字段裁剪 |
| [backend/app/api/v1/routes.py](file://backend/app/api/v1/routes.py) | 把 `meta()`、`health()`、`convert()` 映射到 OpenAPI v1 路径 |

### 依赖方向

```mermaid
graph TB
    Routes["REST 路由<br/>backend/app/api/v1/routes.py"] --> Metadata["元数据层<br/>backend/app/core/metadata.py"]
    Routes --> State["状态计算接口"]
    Metadata --> Dataset["数据集加载器<br/>backend/app/core/dataset.py"]
    Metadata --> CoolPropRT["CoolProp 运行时包装<br/>backend/app/core/coolprop_rt.py"]
    Metadata --> Refrigerant["制冷剂清单与信息<br/>backend/app/core/refrigerant.py"]
    Dataset --> Errors["领域异常<br/>DomainError"]
    Dataset --> DataDir["core/data/*.csv 与 version.json"]
    Metadata --> StateLazy["state.media_catalog"]
```

**图示来源**   
- [backend/app/core/metadata.py:1-10](file://backend/app/core/metadata.py#L1-L10)
- [backend/app/core/dataset.py:1-17](file://backend/app/core/dataset.py#L1-L17)
- [backend/app/api/v1/routes.py:12-17](file://backend/app/api/v1/routes.py#L12-L17)

## 数据集加载器：dataset.py

### 数据登记机制

所有受保护的工程数据表都以 `_REQUIRED` 登记表形式声明：文件名到必填列名的映射。`_REQUIRED` 中包含以下条目：

- `version.json` 为 `None`，表示只检查文件存在且可解析出 `data_version`。
- 风圆管直径：`duct_round_diameters.csv`，必填列为 `diameter_mm`。
- 方矩风管边长：`duct_rect_sides.csv`，必填列为 `side_mm`。
- 壁厚表：`duct_wall_thickness.csv`，必填列为 `shape`、`pressure_class`、`max_long_side_mm`、`thickness_mm`。
- 风管材料：`duct_materials.csv`，必填列为 `material`、`roughness_mm`。
- 水管规格：`pipe_specs.csv`，必填列为 `material`、`label`、`id_mm`、`od_mm`、`wall_mm`、`roughness_mm`。
- 推荐流速：`recommended_velocity.csv`，必填列为 `category`、`label`、`min_mps`、`max_mps`。
- 单位换算：`unit_conversions.csv`，必填列为 `quantity`、`unit`、`symbol`、`scale`、`offset`、`note`。
- 排气罩：`exhaust_hoods.csv`，包含编号、类别、名称、规格、局部阻力系数、基准、推荐风速范围、页码与说明。
- 风管管件：`duct_fittings.csv`，包含 `fitting_id`、`category`、`name`、`spec`、`param1~3_name/value`、`zeta`、`basis`、`page`、`note`。
- 制冷剂：`refrigerants.csv`，必填列为 `fluid`、`name`、`family`。

若某 CSV 未登记、文件缺失、列缺失、解码失败或结果为空行集合，都会抛出 `DomainError`，错误码包括：

| 错误条件 | 错误码 | 诊断内容 |
| --- | --- | --- |
| 未登记的数据文件名 | `DATA_FILE_UNKNOWN` | 列出实际传入的文件名 |
| 文件不存在 | `DATA_FILE_MISSING` | 给出完整路径与恢复提示 |
| JSON 格式错误或 CSV 列不全 | `DATA_FILE_INVALID` | 附带 `file`、`missing`、`row` |
| 行结果为空集合 | `DATA_FILE_EMPTY` | 列出空文件所属名 |

### 受保护数据清单

除 `version.json` 外，当前受保护数据文件为：

| 文件 | 用途 |
| --- | --- |
| `version.json` | 工程数据语义版本 |
| `refrigerants.csv` | 制冷剂编号、名称与应用族 |
| `duct_round_diameters.csv` | 圆管公称直径，单位 mm |
| `duct_rect_sides.csv` | 矩形风管边长，单位 mm |
| `duct_wall_thickness.csv` | 不同形状与压力等级下的壁厚区间 |
| `duct_materials.csv` | 风管材料及其粗糙度 |
| `pipe_specs.csv` | 水管材质、系列标签及内径、外径、壁厚、粗糙度 |
| `recommended_velocity.csv` | 通风类别的推荐风速区间 |
| `unit_conversions.csv` | 物理量到 SI 基准单位的 scale/offset 换算表 |
| `exhaust_hoods.csv` | 《工业通风排气罩》中的局部阻力数据 |
| `duct_fittings.csv` | 《通风工程》附录5 风道管件目录 |

上述清单覆盖题目所列的全部 `unit_conversions`、`duct_materials`、`duct_fittings`、`pipe_specs`、`recommended_velocity`、`refrigerants`、`duct_rect_sides`、`duct_round_diameters`、`duct_wall_thickness`。

### data_version() 与 version.json

`data_version()` 首先通过 `_read_json("version.json")` 读取数据目录下的 `version.json`；如果对象中不存在 `data_version`，则直接抛出 `DATA_VERSION_MISSING` 错误，消息中明确指向 `core/data/version.json`。返回值强制转换为字符串，使下游比较和展示保持单一类型。

该方法本身带有单例级 LRU 缓存，因此同一进程内只会打开一次 JSON。

### CSV 统一加载流程

`load_csv(name)` 的执行顺序是：

1. 判断 `name` 是否存在于 `_REQUIRED`。
2. 拼接 `DATA_DIR / name` 并检查文件存在。
3. 使用全局锁进入 I/O 块，用 `csv.DictReader` 解析。
4. 对比 `fieldnames` 与 `_REQUIRED[name]`，缺少任一列即抛出 `DATA_FILE_INVALID` 并注明 `missing`。
5. 过滤空行并生成不可变元组。
6. 再次检查行数是否为空，否则抛出 `DATA_FILE_EMPTY`。

```mermaid
flowchart TD
    Entry["load_csv(name)"] --> Register{"是否已注册？"}
    Register -->|否| Unknown["抛出 DATA_FILE_UNKNOWN"]
    Register -->|是| Exists{"文件存在？"}
    Exists -->|否| Missing["抛出 DATA_FILE_MISSING"]
    Exists -->|是| Lock["获取 _lock"]
    Lock --> Open["以 utf-8-sig 编码读取"]
    Open --> Headers["提取 fieldnames 并比对必填列"]
    Headers --> MissingCols{"有缺失列？"}
    MissingCols -->|是| Invalid["抛出 DATA_FILE_INVALID + missing"]
    MissingCols -->|否| Rows["过滤空行并构建 row 元组"]
    Rows --> Empty{"是否空集？"}
    Empty -->|是| EmptyErr["抛出 DATA_FILE_EMPTY"]
    Empty -->|否| Return["返回元组"]
    Return --> Unlock["释放线程锁"]
```

**图示来源**   
- [backend/app/core/dataset.py:72-124](file://backend/app/core/dataset.py#L72-L124)

### 专用加载器

各物理量的专用加载器均以 `@lru_cache(maxsize=1)` 装饰，负责字段清洗、单位转换与结构规整：

| 函数 | 输入文件 | 输出形态 |
| --- | --- | --- |
| `round_diameters_m()` | `duct_round_diameters.csv` | 按升序排列的米制浮点元组 |
| `rect_sides_m()` | `duct_rect_sides.csv` | 按升序排列的米制浮点元组 |
| `wall_thickness()` | `duct_wall_thickness.csv` | `shape`、`pressure_class`、`max_long_side_mm`、`thickness_mm` 列表 |
| `duct_materials()` | `duct_materials.csv` | `material`、`roughness_mm` 列表 |
| `pipe_specs()` | `pipe_specs.csv` | `material`、`label`、`dn`、`id_mm`、`od_mm`、`wall_mm`、`roughness_mm` 列表 |
| `recommended_velocity()` | `recommended_velocity.csv` | `category`、`label`、`min_mps`、`max_mps` 列表 |
| `exhaust_hoods()` | `exhaust_hoods.csv` | 带可选 `zeta` 与可选风速区间的排气罩列表 |
| `refrigerants()` | `refrigerants.csv` | `fluid`、`name`、`family` 列表 |
| `unit_conversions()` | `unit_conversions.csv` | `quantity`、`unit`、`symbol`、`scale`、`offset`、`note` 列表 |
| `duct_fittings()` | `duct_fittings.csv` | `params` 参数轴序列、`zeta`、`basis`、`page`、`note` |

`_f(row, key)` 作为通用数值转换器，遇到 `KeyError`、`TypeError`、`ValueError` 时统一包装为 `DATA_FILE_INVALID`，并把原始键与取值写入 `detail.row`，方便核对原表行。

风管管件加载器对三个参数列进行逐行独立解析：空串记为 `None`，有限小数转为 `float`，非数字或无穷大保留为原文字符串，仅用于目录展示。`duct_fittings()` 还会跳过没有参数名的坐标轴，从而让参数少一列的条目仍然可用。

### 风管管件校验

`_validate_duct_fittings()` 在 `validate()` 末尾执行，保证附录5 数据完整性：

| 校验项 | 规则 | 错误信息 |
| --- | --- | --- |
| `fitting_id` | 必须在 67 个允许编号内 | 指出具体 ID |
| `spec` | 必须属于预定义规格集合 | 列举不允许值 |
| `page` | 必须是整数且在 `[363, 377]` | 给出页码 |
| `zeta` 为空 | 仅允许 `elbow_round_square_curve` | 标注曲线图条目例外 |
| 组内参数轴 | 相同 `(fitting_id, spec)` 的参数名序列一致 | 并列新旧序列 |
| 行重复 | `(fitting_id, spec, params)` 三件套唯一 | 给出完整组合 |
| 编号缺漏 | 允许编号集合与实际出现集合取差 | 列出缺失项 |

`validate()` 依次触发版本检查与各张表的加载，最后再对 `duct_fittings()` 的结果做整体断言。

## 元数据基础设施：metadata.py

### 常量集合

`metadata.py` 对外稳定暴露三类描述型常量：

| 常量 | 用途 |
| --- | --- |
| `APP_NAME` | 显示给前端与健康检查的应用中文名称 |
| `APP_VERSION` | 应用版本，初始值为 `2.1.0` |
| `QUANTITY_LABELS` | 物理量标识到中文标签的映射 |
| `DEFAULT_UNITS` | 物理量标识到默认单位的映射 |
| `DEFAULTS` | 系统默认参数，包括大气压、风管粗糙度、参考温度、水泵风扇效率、电机余量、防冷凝余量等 |

`QUANTITY_LABELS` 涵盖压力、温度、温差、比焓、比熵、相对湿度、干度与无量纲、功率、体积流量、流速、长度、质量流量、含湿量、比摩阻、体积、面积、密度、动力粘度、运动粘度与导热系数。

`DEFAULT_UNITS` 中的冷端典型单位是 kPa、℃、kJ/kg、m³/h、kg/h、g/kg、Pa/m、mm、μPa·s、mm²/s 与 W/(m·K)。注意 `temperature_difference` 复用 `C`，而 `fraction` 使用无单位标记 `-`，这与 SI 基单位约定一致。

`DEFAULTS` 的典型值包括标准大气压 `101325.0` Pa、风管粗糙度 `0.15` mm、管壁粗糙度 `0.2` mm、风扇与水泵效率 `0.70`、小中大设备电机余量、防冷凝余角以及将 RT 马力转换为千瓦的比例常数 `3.517`。这些值不参与版本升级，但应纳入向后兼容评审。

### versions()

`versions()` 返回四个维度：

| 键 | 来源 | 是否可能触发昂贵导入 |
| --- | --- | --- |
| `app` | `APP_VERSION` | 否 |
| `data` | `dataset.data_version()` | 否，只读 JSON |
| `coolprop` | `coolprop_rt.version()` | 优先走 importlib 元数据，失败才导入 |
| `python` | `platform.python_version()` | 否 |

由于 `coolprop_rt.version()` 优先使用 `importlib.metadata.version`，只有在包元数据缺失时才回退到真正导入 `CoolProp`。这保证了 `/health` 即使在物性库不完整的环境中也可响应。

### units() 分组返回结构

`units()` 遍历 `dataset.unit_conversions()`，并以 `QUANTITY_LABELS` 白名单为门槛过滤物理量。未被注册的 `quantity` 会被静默跳过，而不是报错。每个桶包含：

| 字段 | 含义 |
| --- | --- |
| `quantity` | 物理量标识，来自 CSV `quantity` |
| `label` | `QUANTITY_LABELS` 中的中文标签 |
| `default` | `DEFAULT_UNITS` 中对应默认单位，若无则为空 |
| `units` | 单位对象数组 |

单位对象包含 `unit`、`symbol`、`scale`、`offset`、`note`。因此前端可以自行选择默认单位，也可以在需要说明时展示 `note`。

### convert() 转换协议

`convert(value, quantity, from_unit, to_unit)` 实现统一换算协议：

1. 调用 `units()` 取得分组表。
2. 若 `quantity` 不在表中，抛出 `UNIT_QUANTITY_UNKNOWN`，并把允许的物理量列表写入 `allowed`。
3. 以单位数组构建 `unit -> unit object` 索引。
4. 分别检查 `from_unit` 与 `to_unit`；任一未知抛出 `UNIT_UNKNOWN`，并使用 `QUANTITY_LABELS[quantity]` 给出人类可读介质名称。
5. 先统一换算到中间基准：`si = value * scale + offset`。
6. 再从中间基准换算为目标单位：`(si - dst.offset) / dst.scale`。

这意味着换算表应以 SI 单位为基准，`scale` 表达“一个本地单位等于多少 SI”，`offset` 表示非线性标度的零点偏移。绝对温度、压力等线性变换适用，而开尔文到摄氏度这类纯偏移场景也符合这一公式。

```mermaid
flowchart TD
    Start(["convert(value, quantity, from_unit, to_unit)"]) --> Groups["获取 units()"]
    Groups --> QOK{"quantity 存在？"}
    QOK -->|否| QErr["抛出 UNIT_QUANTITY_UNKNOWN + allowed"]
    QOK -->|是| Index["构建 unit 到 unit object 的索引"]
    Index --> SrcCheck{"from_unit 存在？"}
    SrcCheck -->|否| FromErr["抛出 UNIT_UNKNOWN + allowed"]
    SrcCheck --> DstCheck{"to_unit 存在？"}
    DstCheck -->|否| ToErr["抛出 UNIT_UNKNOWN + allowed"]
    DstCheck --> Si["计算 SI：value × src.scale + src.offset"]
    Si --> Result["返回 (SI − dst.offset) / dst.scale"]
```

**图示来源**   
- [backend/app/core/metadata.py:127-146](file://backend/app/core/metadata.py#L127-L146)

### health()

`health()` 固定返回：

| 键 | 值 |
| --- | --- |
| `status` | 固定为 `"ok"` |
| `app` | `APP_NAME` |
| `versions` | `versions()` 的完整内容 |

路由层 `routes.py` 把它暴露到 GET `/api/v1/health`；每次调用都重新聚合 `versions()`，从而反映最新的应用版本、工程数据版本与物性库版本。

### meta() 完整返回结构

`meta()` 是单元化测试和前端初始化的重要输入，其顶层结构如下：

| 顶层键 | 含义 |
| --- | --- |
| `app` | `name` 与 `version` |
| `versions` | 应用、工程数据、CoolProp、Python 版本 |
| `units` | 按物理量分组的单位表 |
| `fluids` | 制冷剂清单，预热前后字段数量不同 |
| `reference_states` | 从 `refrigerant.REFERENCES` 翻译出的基准说明 |
| `media` | 介质目录，来源于延迟导入的 `state.media_catalog()` |
| `duct` | 风管材料、形状、取整模式、压力等级、直径边长与壁厚注释 |
| `pipes` | 水管材料、系列、用途与系列明细 |
| `recommended_velocity` | 推荐流速列表 |
| `exhaust_hoods` | 经过清理的排气罩列表 |
| `duct_fittings` | 经聚合后的风管管件目录 |
| `defaults` | 系统默认参数 |
| `sources` | 计算公式与数据来源说明 |

#### 预热前的字段裁剪逻辑

`meta()` 的关键设计是依据 `coolprop_rt.ready()` 裁剪制冷剂信息：

- 若未预热：`info` 始终为空字典，最终每个流体只保留 `fluid`、`name`、`family`。
- 若已预热：逐个调用 `refrigerant.fluid_info(fluid)`；即使单次失败，也会捕获 `DomainError` 并记录空字典，不会因某个制冷剂失败而中断整个 `/meta`。
- 构造结果时对 `refrigerant.py` 返回的对象做键裁剪：除 `fluid` 外的其余键原样展开，而显式排除同名 `fluid`，避免与外层 `fluit` 冲突。

冷却后返回的常见物性键包括临界温度、临界压力、最低温度、三相点温度、三相点压力与摩尔质量。`fluid_info()` 内部使用 `CP.PropsSI` 读取这些值，并由 `require()` 与 `DomainError` 统一包装。

#### duct、pipes 与 media

- `duct.materials` 是扁平材料名列表，便于下拉框直接使用。
- `duct.shapes` 硬编码圆形与矩形两个选项。
- `duct.snap_modes` 提供向上取整、向下取整和最接近三种取整策略。
- `duct.pressure_classes` 提供低压、中压、高压三段压力等级。
- `duct.round_diameters_mm` 与 `duct.rect_sides_mm` 由米制加载结果乘以 `1000` 后四舍五入到一位小数，因此与 `round_diameters_m()`、`rect_sides_m()` 的缓存保持一致。
- `pipes.series` 是 `material` 到规格列表的映射，规格剔除 `roughness_mm`，因为它不是用户选型输入。
- `pipes.usage` 提供冷冻水、冷却水和热水三类常用工况。
- `media` 通过延迟导入 `state.media_catalog` 获取，避免 `metadata.py` 与 `state.py` 形成循环引用。

```mermaid
classDiagram
    class Metadata {
        +str APP_NAME
        +str APP_VERSION
        +dict QUANTITY_LABELS
        +dict DEFAULT_UNITS
        +dict DEFAULTS
        +versions() dict
        +units() dict
        +convert(value, quantity, from_unit, to_unit) float
        +health() dict
        +meta() dict
        -_duct_fittings_catalog() list
    }

    class Dataset {
        +data_version() str
        +load_csv(name) tuple
        +unit_conversions() tuple
        +duct_fittings() tuple
        +duct_materials() tuple
        +pipe_specs() tuple
        +recommended_velocity() tuple
        +refrigerants() tuple
        +validate() void
    }

    class CoolPropRuntime {
        +start() void
        +ready() bool
        +ensure() module
        +version() str
    }

    class Refrigerant {
        +fluids() tuple
        +fluid_info(fluid) dict
        +REFERENCES dict
    }

    Metadata --> Dataset : "读取工程数据"
    Metadata --> CoolPropRuntime : "检测预热状态"
    Metadata --> Refrigerant : "读取制冷剂清单与基准"
```

**图示来源**   
- [backend/app/core/metadata.py:1-247](file://backend/app/core/metadata.py#L1-L247)
- [backend/app/core/dataset.py:30-381](file://backend/app/core/dataset.py#L30-L381)
- [backend/app/core/coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)
- [backend/app/core/refrigerant.py:1-45](file://backend/app/core/refrigerant.py#L1-L45)

### _duct_fittings_catalog 目录聚合算法

`_duct_fittings_catalog()` 把 `dataset.duct_fittings()` 的原始行聚合成面向界面的目录树，主键为 `(fitting_id, spec)`。

#### 主键与顺序

聚合字典按首次出现的 `(fitting_id, spec)` 建立，并通过 `order` 列表维持稳定输出顺序。这样同一个管件的不同规格条目能保持附录中的先后关系，同时避免因 Python 字典插入序不透明而引入随机性。

#### 备注合并

当同一 `(fitting_id, spec)` 出现多条记录时，`note` 会被去重连接：新备注如果已经存在于旧备注中则跳过，否则用中文分号拼接。这种处理使“进风”“排风”等不同页面说明能够合并到同一管件下。

#### zeta 与 entries 分离

| 情况 | 处理方式 |
| --- | --- |
| 该行无 `params` | 把 `zeta` 写入条目的 `zeta` 字段，可为数值或 `None` |
| 该行有 `params` | 忽略 `zeta`，把参数名值对写入 `params` 轴，并把 ζ 非空的记录追加进 `entries` |
| `zeta` 为空字符串 | `dataset.duct_fittings()` 已把它转成 `None` |
| 多行共用同一 `params` | `entries` 追加多个 `{params, zeta}` 元素 |

#### params 去重排序

每个参数轴是一个对象，包含 `name` 和 `values`。聚合时：

1. 按 `pname` 查找已有坐标轴。
2. 找不到则新建 `{"name": pname, "values": []}`。
3. 只对 `v is not None` 的值做去重。
4. 若该行有 `params` 且 `zeta` 非空，则写入 `entries`。

最后对每个轴的 `values` 做二次归一化：把所有 `float` 排在前面并升序排序，其余字符串标签排在后面。字符串可以是无穷大、开区间或其他仅供展示的标签，不参与查询。

```mermaid
flowchart TD
    Start(["遍历 dataset.duct_fittings()"]) --> Key{"key = fitting_id + spec"}
    Key --> NewGroup{"group 首次出现？"}
    NewGroup -->|是| Create["创建 entries、params、zeta 等初始字段"]
    NewGroup -->|否| Keep["沿用既有 group"]
    Create --> NoteMerge["合并 note"]
    Keep --> NoteMerge
    NoteMerge --> HasParams{"该行是否有 params？"}
    HasParams -->|否| AssignZeta["entry.zeta = 行zeta"]
    HasParams -->|是| ParamsLoop["逐轴去重写入 params.values"]
    ParamsLoop --> ZetaCheck{"zeta 非空？"}
    ZetaCheck -->|是| AppendEntry["追加 {params, zeta}"]
    ZetaCheck -->|否| NextRow["继续下一行"]
    AppendEntry --> NextRow
    NextRow --> Sort["按 float 升序 + 标签后置归一化"]
    Sort --> Order["按 order 返回列表"]
```

**图示来源**   
- [backend/app/core/metadata.py:149-188](file://backend/app/core/metadata.py#L149-L188)

### 与 API 层的交互

| 路由 | 调用点 | 行为 |
| --- | --- | --- |
| GET `/api/v1/health` | `routes.health()` | 返回 `metadata.health()` |
| GET `/api/v1/meta` | `routes.meta()` | 返回 `metadata.meta()` |
| POST `/api/v1/units/convert` | `routes.convert()` | 调用 `metadata.convert()`，并附加 `versions` |
| POST `/api/v1/localresistance/solve` | `routes.local_resistance_solve()` | 把 `duct_fittings` 作为局部阻力查询数据来源之一 |

其中 `convert()` 路由通过 `_with_meta(payload)` 把 `metadata.versions()` 注入响应体，确保客户端可在单位换算结果中拿到一致的版本信息。

## 关键算法与数据结构

### 时间复杂度分析

| 操作 | 数据规模 | 复杂度 |
| --- | --- | --- |
| `data_version()` | 固定 1 个 JSON | O(1) |
| `load_csv(name)` | n 行 CSV | O(n) |
| 专用加载器 | n 行 | O(n)，外加数值转换与字符串清洗 |
| `units()` | u 条换算行 | O(u) |
| `convert()` | q 组物理量，每组合 p 个单位 | O(p) 建索引 + O(1) 算术 |
| `_duct_fittings_catalog()` | r 条管件行 | O(r × a) 聚合参数轴，a 为最大参数轴数 |
| 参数排序 | s 个轴，每轴最多 v 个值 | O(∑ v log v) |

专用加载器和 `data_version()` 均被 `@lru_cache(maxsize=1)` 缓存，因此在单进程服务生命周期内只解析一次。`load_csv()` 内部也有线程锁，避免并发读取同一个小文件时出现 I/O 竞争。

### 空间占用特征

`load_csv()` 返回的是 `tuple`，而非可变 `list`，有利于长期缓存和只读共享。`round_diameters_m()`、`rect_sides_m()`、`duct_materials()`、`pipe_specs()`、`recommended_velocity()`、`exhaust_hoods()`、`refrigerants()`、`unit_conversions()`、`duct_fittings()` 全部按行展开为元组或字典。`_DUCT_FITTING_IDS`、`_DUCT_FITTING_SPECS`、`_DUCT_FITTING_PAGE_RANGE`、`_DUCT_FITTING_CURVE_IDS` 是模块级常量，随解释器常驻。

### 性能取舍

1. **懒加载优于启动全算**。`meta()` 只在 `/meta` 实际被请求时执行，并且通过 `ready()` 判断是否引入物性库。
2. **CSV 解析只做一次**。`load_csv()` 的 LRU 缓存保证后续调用不再打开磁盘。
3. **物性计算失败不阻断目录返回**。`refrigerant.fluid_info()` 的异常被 `except DomainError` 捕获，使单个制冷剂异常不会导致 `/meta` 失败。
4. **后端元数据与前端脚本分离**。前端 `frontend/js/units.js` 不应绕过 `POST /api/v1/units/convert`，否则将无法获得后端维护的单位合法性检查。

## 版本号与接口契约快照管理

### 数据版本号

工程数据版本号唯一位于 `backend/app/data/version.json` 的 `data_version` 字段。`data_version()` 是唯一读取入口，并把缺失字段提升为明确的 `DATA_VERSION_MISSING` 错误。任何编辑都必须保证该字段存在。

`version.json` 与应用源码中的 `APP_VERSION`、物性库版本以及 Python 版本是相互独立的四个维度。`versions()` 把它们放在一起，便于故障上报和兼容性核对。

### 接口契约快照

`docs/contracts/openapi-v1.json` 是 v1 接口的 OpenAPI 3.1.0 快照。它记录路径、摘要、`operationId` 与响应 schema。`meta()`、`health()`、`convert()`、状态点、湿空气、制冷剂、风管、水管、蒸汽、循环等路由都被包含在该契约中。

建议的版本管理方式如下：

| 步骤 | 做法 |
| --- | --- |
| 修改路由或返回字段 | 更新代码后再导出新的 `openapi-v1.json` |
| 发布变更 | 在提交中包含新的契约文件 |
| 评估破坏性变更 | 对比快照中的 `paths`、`schemas`、`components` 与字段名称 |
| 向前兼容 | 新增可选字段时可接受；删除或改写字段的类型应视为破坏性变更 |

`openapi-v1.json` 中的根版本仍为 `1.0.0`，而应用运行期版本在 `metadata.py` 中为 `2.1.0`。前者是文档接口版本，后者是程序版本，二者不必同步。

### 版本组合与回归

```mermaid
stateDiagram-v2
    [*] --> 代码改动
    代码改动 --> 导出OpenAPI : 更新 routes.py 或 metadata.py
    导出OpenAPI --> 生成快照 : 写出 docs/contracts/openapi-v1.json
    生成快照 --> 提交变更
    提交变更 --> 验证健康检查
    验证健康检查 --> 验证Meta接口
    验证Meta接口 --> 回归就绪
    回归就绪 --> [*]
    验证健康检查 --> 修复数据版本 : DATA_FILE_MISSING 或 DATA_FILE_INVALID
    修复数据版本 --> 代码改动
```

**图示来源**   
- [backend/app/core/dataset.py:36-60](file://backend/app/core/dataset.py#L36-L60)
- [backend/app/core/metadata.py:90-105](file://backend/app/core/metadata.py#L90-L105)
- [docs/contracts/openapi-v1.json:1-20](file://docs/contracts/openapi-v1.json#L1-L20)

## 扩展指南：新增单位与新数据表

### 新增单位的步骤

1. 在 `backend/app/data/unit_conversions.csv` 新增一行。
2. 填写 `quantity`。该值必须已在 `QUANTITY_LABELS` 中，否则会被 `units()` 静默跳过。
3. 填写 `unit`、`symbol`、`scale`、`offset` 与 `note`。
4. 如果 `unit_conversions.csv` 没有该物理量记录，`units()` 不会产生对应桶。
5. 如果希望该物理量成为默认单位的一部分，需要在 `DEFAULT_UNITS` 中添加默认单位。
6. 在 `tests` 中加入单元测试，覆盖 `scale` 为零、`offset` 为非零、往返换算与非法单位分支。
7. 如需改变 API 响应，重新导出 `docs/contracts/openapi-v1.json`。

### 添加新数据表

1. 在 `core/data/` 创建 CSV。
2. 在 `_REQUIRED` 登记文件名与必填列。
3. 编写专用加载函数，完成字段清洗与单位转换。
4. 若数据具有业务约束，参考 `_validate_duct_fittings()` 实现跨行校验。
5. 在 `validate()` 中调用该加载函数，使其在启动期立即失效并暴露 `DomainError`。
6. 把结果放入 `meta()` 的稳定结构中，或在子域接口中单独提供。
7. 为错误路径加入测试。

### 向后兼容注意事项

| 事项 | 建议 |
| --- | --- |
| 不改写 CSV 列名 | `unit_conversions.csv`、`pipe_specs.csv`、`duct_fittings.csv` 等已有列应保持位置兼容 |
| 不删除 `_REQUIRED` 中的必填列 | 否则加载期会抛出 `DATA_FILE_INVALID` |
| 不删除 `QUANTITY_LABELS` 中的键 | 已有前端可能使用该物理量标识 |
| 修改 `DEFAULTS` | 视为潜在行为变化，需在迁移说明中记录 |
| 调整 `meta()` 顶层键 | 需更新 `openapi-v1.json` 并与前端同步 |
| 放宽校验 | 谨慎放行 `zeta` 为空或非标准 `spec`，避免污染管线 |
| 物性库升级 | CoolProp 新版本可能扩大或收紧状态方程适用范围，应补充边界用例 |
| 管道/风管尺寸 | `round_diameters_m()`、`rect_sides_m()` 等返回值顺序参与取整逻辑，不得随意重排 |

## 常见问题排查

| 症状 | 可能原因 | 定位建议 |
| --- | --- | --- |
| 启动即报 `DATA_FILE_MISSING` | `core/data/` 目录缺失或文件未检出 | 查看 `DomainError` 中的 `file` 字段 |
| 报 `DATA_FILE_INVALID` 且含 `missing` | CSV 缺少 `_REQUIRED` 登记的列 | 对齐列名与空格大小写 |
| 报 `DATA_FILE_EMPTY` | CSV 只有表头或全是空行 | 检查 BOM 与换行符，确认 UTF-8-sig 可读 |
| `data_version` 缺失 | `version.json` 没有 `data_version` 键 | 用 `data_version()` 的错误消息精确定位 |
| 单位换算抛 `UNIT_QUANTITY_UNKNOWN` | `quantity` 未在 `unit_conversions.csv` 或 `QUANTITY_LABELS` 中出现 | 先确认数据表，再确认常量白名单 |
| 单位换算抛 `UNIT_UNKNOWN` | `from_unit` 或 `to_unit` 不在该物理量列表中 | 使用 `convert()` 返回错误中的 `allowed` |
| `/meta` 没有制冷剂基础信息 | CoolProp 尚未预热 | 通过生命周期接口发起首次心跳或等待预热 |
| `/meta` 仍有完整 `fluids` 字段 | 物性库已预热 | 属于预期行为，并非缺陷 |
| 风管管件缺少某些条目 | `fitting_id`、`spec`、`page` 或 `zeta` 不通过校验 | 检查 `_DUCT_FITTING_IDS`、`_DUCT_FITTING_SPECS`、`_DUCT_FITTING_PAGE_RANGE` |

## 小结

`dataset.py` 与 `metadata.py` 共同定义了工程数据的装载边界与对外元数据契约。`dataset.py` 以 `_REQUIRED` 登记数据表，用 `load_csv()` 统一处理缺失、列不完整与空结果；`metadata.py` 在此基础上汇总版本、单位表、默认值、风道与水管规格，并把制冷剂信息根据 CoolProp 预热状态裁剪。`convert()` 的 `scale+offset` 协议与 `_duct_fittings_catalog()` 的主键聚合、`zeta/entries` 分离、`params` 去重排序，构成了可复用的工程数据模型。配合 `docs/contracts/openapi-v1.json` 快照、`version.json` 数据版本与启动期 `validate()`，这套设施既能快速发现数据问题，又能安全地向前端暴露稳定的元数据结构。

**Section sources**   
- [backend/app/core/dataset.py:36-124](file://backend/app/core/dataset.py#L36-L124)
- [backend/app/core/dataset.py:126-200](file://backend/app/core/dataset.py#L126-L200)
- [backend/app/core/dataset.py:201-381](file://backend/app/core/dataset.py#L201-L381)
- [backend/app/core/metadata.py:1-146](file://backend/app/core/metadata.py#L1-L146)
- [backend/app/core/metadata.py:149-247](file://backend/app/core/metadata.py#L149-L247)
- [backend/app/core/coolprop_rt.py:1-84](file://backend/app/core/coolprop_rt.py#L1-L84)
- [backend/app/core/refrigerant.py:1-45](file://backend/app/core/refrigerant.py#L1-L45)
- [backend/app/api/v1/routes.py:20-46](file://backend/app/api/v1/routes.py#L20-L46)
- [docs/contracts/openapi-v1.json:1-20](file://docs/contracts/openapi-v1.json#L1-L20)