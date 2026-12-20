# 暖通热力参数查询工具

Windows 本地离线工具：暖通设计、调试、运维中的“参数—选型—校核”随手查。
输入已知量，直接给出结果；每个结果附来源与基准，不做黑箱。

当前版本：**V2.1.0**。

- 前端：原生 HTML + CSS + ES Module，无构建步骤，由后端同源托管
- 后端：FastAPI（只做校验/错误映射/序列化）
- 内核：纯 Python，SI 单位，只抛 `DomainError`
- 物性：CoolProp 实时计算（制冷剂、IF97 水/蒸汽、干空气），湿空气自写 ASHRAE 模型

## 已实现（V2.1）

| 模块 | 内容 |
| --- | --- |
| 状态点计算器 | 湿空气 / 干空气 / 制冷剂 / 水 / 水蒸气，任选两个独立参数，显示介质、相区、焓基准；干空气含全套输运物性（μ、ν、λ、Pr，2026-12-19 增补） |
| 制冷剂 M2 | 饱和性质（混合物泡点/露点）、过热、两相区、P-T 对照表；10 种工质 |
| 湿空气 M3 | 任意两参数状态点、湿球迭代、反查温度；φ>100% 提示过饱和 |
| 风系统 M4 | 圆形/矩形风管规格吸附、比摩阻、三量反查、管段沿程阻力 ΔPy = Rm·L（FR-406，给定长度 L）；壁厚与压力等级 |
| 水系统 M5 | 冷热量—流量—温差、管径选型与比摩阻；水物性随温度修正 |
| 局部阻力计算器（V2.1） | 变径类构件 ζ 公式推导（突扩/突缩/渐扩/渐缩）+ 自定义构件手填 ζ + 排气罩（08K106 图集数据）+ 风道管件查表（《通风工程》王汉青 附录5：67 个管件 1708 行，参数轴精确匹配不插值，书页逐行标注）；清单逐条累加 ΔP，ζ 不跨动压基准相加 |
| 制冷循环 M8（V2.0） | 基本理论、过冷/过热、回热、双级完全冷却、双级不完全冷却、复叠式六类模板；支持状态点指定、给定制冷量、各级流量与功率、理论/实际 COP 和 lgP-h 图 |
| 饱和水蒸气表 FR-601（V2.0） | 单点查询与整表模式，按压力或温度定方向、起止和步长，支持 CSV 导出 |
| 单位换算 M7 | 单位表由 `/api/v1/meta` 下发，冷吨分美制/日制；含动力粘度、运动粘度、导热系数（2026-12-19 增补） |
| 页面生命周期 | 关闭最后一个页面后停止本地服务，可在右上角切换；设置记忆在本机 |

尚未开放：气象库、保温校核、A4 计算书、h-d 图、水泵/风机选型、负荷估算等。

## 运行

### 打包版

```
dist/HVACThermoQuery/HVACThermoQuery.exe
```

双击后监听 `127.0.0.1` 随机端口并自动打开浏览器，断网可用。关闭最后一个页面后，
本地服务默认在约 3 秒后自动退出（刷新、多标签页不会误退出）；可在右上角“关页停服”
切换为后台常驻。该设置保存在 `%LOCALAPPDATA%\HVACThermoQuery\settings.json`。
日志在 `%LOCALAPPDATA%\HVACThermoQuery\app.log`（只记错误，不记工况数值）。

### 源码开发

```bash
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python backend\run.py --port 8765 --no-browser
```

打开 <http://127.0.0.1:8765/>；接口文档 <http://127.0.0.1:8765/api/docs>。

### 命令行（CLI MVP）

无需启动服务或打开浏览器，适合 Agent 和脚本直接调用。所有输入使用 SI 基本单位：
温度 K、压力 Pa、比焓 J/kg、比熵 J/(kg·K)、含湿量 kg/kg、相对湿度 %、干度 -。

```bash
# 查看全部命令与参数
python backend/cli.py --help

# 版本与能力目录
python backend/cli.py health
python backend/cli.py meta

# 蒸汽状态点：101325 Pa、373.15 K
python backend/cli.py state --medium steam --pair p t --set p=101325 --set t=373.15

# 湿空气状态点：25 ℃、60% RH
python backend/cli.py state --medium moist_air --pair t rh --set t=298.15 --set rh=60

# 干空气状态点：101.325 kPa、20 ℃（输出含密度、比焓熵、输运物性）
python backend/cli.py state --medium air --pair p t --set p=101325 --set t=293.15

# 饱和水蒸气：按温度单点查询、按压力整表查询
python backend/cli.py steam saturation --by temperature --value 373.15
python backend/cli.py steam table --by pressure --start 100000 --end 1000000 --step 100000

# 制冷剂：饱和性质与过热蒸汽
python backend/cli.py refrigerant saturation --fluid R134a --by temperature --value 300
python backend/cli.py refrigerant superheated --fluid R134a --p-pa 1000000 --t-k 320
```

成功时 stdout 只输出一个 JSON 对象，结果与 API 一样附带 `versions`；失败时 stdout 为空，
stderr 输出 `{code, message, detail}`。退出码为 `0`（成功）、`1`（计算或运行错误）、
`2`（命令行参数错误）。`--set` 必须且只能提供参数对中的两个参数，重复键、未知参数、
NaN 和 Infinity 均视为参数错误。蒸汽整表最多返回 500 行。

## 目录

```
backend/
  cli.py              命令行入口（JSON 输出，供 Agent / 脚本调用）
  app/
    main.py            应用装配、错误映射、静态托管、打包启动
    lifecycle.py       页面存活检测与关页退出策略
    api/v1/            路由与 Pydantic 模型（契约层）
    core/              计算内核（无 Web 依赖）
      data/            工程数据 CSV/JSON（带版本号）
      coolprop_rt.py   CoolProp 延迟加载与共享代理
      cycle.py         制冷循环模板与求解
      dataset.py       工程数据读取与校验
      errors.py        DomainError
      fluid.py         空气物性、Colebrook-White、Darcy-Weisbach
      duct.py          风系统
      local_loss.py    局部阻力
      moist_air.py     湿空气
      dry_air.py       干空气状态点（CoolProp Air，0 ℃ 基准）
      refrigerant.py   制冷剂
      steam.py         IF97 水/蒸汽
      water_pipe.py    水系统
      state.py         通用状态点
      metadata.py      单位表、版本、能力目录
  tests/               内核单测 + 接口测试 + CLI 测试 + 解耦检查
frontend/
  index.html
  css/app.css          外观集中于此，可整体替换
  js/api.js            请求与防抖
  js/units.js          单位注册表（换算系数全部来自 /meta）
  js/app.js            面板与交互
scripts/
  validate.py          数值校验，生成 docs/校验报告.md
  ui-smoke.js          Playwright 浏览器验收
docs/
  V2.0升级计划.md
  实施计划.md
  接口契约.md
  校验报告.md
  决策记录.md
  交付说明.md
  启动提速方案.md
  contracts/         OpenAPI 契约快照
  validation/        校验锚点数据
```

## 测试与校验

```bash
cd backend
..\.venv\Scripts\python -m pytest -q
cd ..
.venv\Scripts\python scripts\validate.py
```

- 244 项测试：数值锚点、边界错误、参数对一致性、干空气介质、六类制冷循环、饱和蒸汽整表、局部阻力查表、
  接口契约、CLI JSON/退出码、内核无 Web 依赖、前端零公式扫描、无前端时 API 可用、页面生命周期策略与退出逻辑。
- 校验报告：IF97 官方值偏差 0.000%；水/蒸汽 20 点对 iapws 独立实现 0.000%；
  制冷剂公开表锚点 33 点最大 0.22%；湿空气锚点 h 0.009 kJ/kg、d 0.002 g/kg；
  干空气锚点 10 点（Incropera Table A.4，已按公开附录 PDF 逐行核对）密度 0.038%、cp 0.064%、
  输运物性 ≤2.7%；风管 20 工况对 Swamee-Jain 最大 0.32%。与 HAPropsSI 的湿空气差异见报告第 3.1 节（模型口径）。
  制冷循环 ASHRAE 表锚点 h ≤0.06 kJ/kg、s ≤0.003 kJ/(kg·K)（报告第 7 节）。
  局部阻力：附录5 管件查表抽样 14 点与锚点 4 点（08K106 条缝罩 ζ=2.34 + 附录5 管件 3 例）ζ→Z 复算
  0.000%，/meta duct_fittings 目录抽查 5 项通过（报告第 6 节）。
- 性能（本机）：制冷剂单点 0.25 ms、湿空气 0.05 ms、干空气 0.3 ms、101 行 P-T 表 0.112 s。

## 打包

```bash
.venv\Scripts\pyinstaller.exe --noconfirm --clean hvac.spec
```

one-folder 输出位于 `dist/HVACThermoQuery/`：包体 70 MB，进程启动到端口可访问约 0.43 s
（本机热缓存实测；物性库在页面加载后后台预热）。计时：`python scripts/startup_bench.py --runs 5`。
详见 `docs/交付说明.md` 与 `docs/启动提速方案.md`。

## 明确的口径与假设

1. **焓基准**：默认 IIR（0 ℃ 饱和液 h = 200 kJ/kg、s = 1 kJ/(kg·K)），可在界面切换
   ASHRAE / NBP / 库默认，切换时 h、s 整体平移；结果区固定显示当前基准。
2. **蒸汽**：状态点计算器支持水/水蒸气；V2.0 起提供独立饱和水蒸气表页，按压力或温度查询单点与整表。
3. **对照数据**：IF97 使用官方校验值；制冷剂与制冷循环使用 ASHRAE/NIST 公开表锚点。
   “每个工质 20 点”公开表对照仍可由 `scripts/validate.py` 继续追加，不依赖教材扫描页。
4. **工程数据**：风管规格/壁厚、管材系列为常用系列录入，发布前需与 GB 50243 等原文核对；
   数据文件可编辑，版本号在 `backend/app/core/data/version.json`。
5. **不预生成物性表**：所有热力物性由状态方程/模型实时计算；规格、壁厚、推荐流速等工程数据以 CSV 内嵌，
   查表类 ζ（08K106 排气罩、《通风工程》附录5 风道管件）同样以 CSV 内嵌并逐行标注图集/书页出处。

## 已知限制

- 规范类数据（壁厚、管材系列、推荐流速）尚未与标准原文逐条核对；界面标注“待核对”。
- 工程数据的界面内编辑/导入/恢复默认（NFR-04）尚未实现，当前通过编辑 CSV 并重启生效。
- A4 计算书导出、h-d 图、气象库、保温校核、水泵/风机选型、负荷估算尚未开放。
- 制冷剂逐工质 20 点公开表对照可继续补充（见上）。
- 当前离线结论来自本地资源与无外部请求核验，尚未在物理断网环境做端到端复测。
