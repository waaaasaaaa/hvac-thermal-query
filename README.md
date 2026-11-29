# 暖通热力参数查询工具

Windows 本地离线工具：暖通设计、调试、运维中的“参数—选型—校核”随手查。
输入已知量，直接给出结果；每个结果附来源与基准，不做黑箱。

- 前端：原生 HTML + CSS + ES Module，无构建步骤，由后端同源托管
- 后端：FastAPI（只做校验/错误映射/序列化）
- 内核：纯 Python，SI 单位，只抛 `DomainError`
- 物性：CoolProp 实时计算（制冷剂、IF97 水/蒸汽），湿空气自写 ASHRAE 模型

## 已实现（V1.0，P0）

| 模块 | 内容 |
| --- | --- |
| 状态点计算器 | 湿空气 / 制冷剂 / 水 / 水蒸气，任选两个独立参数，显示介质、相区、焓基准 |
| 制冷剂 M2 | 饱和性质（混合物泡点/露点）、过热、两相区、P-T 对照表；10 种工质 |
| 湿空气 M3 | 任意两参数状态点、湿球迭代、反查温度；φ>100% 提示过饱和 |
| 风系统 M4 | 圆形/矩形风管规格吸附、比摩阻、三量反查；壁厚与压力等级 |
| 水系统 M5 | 冷热量—流量—温差、管径选型与比摩阻；水物性随温度修正 |
| 局部阻力计算器 | 变径类构件 ζ 公式推导（突扩/突缩/渐扩/渐缩）+ 自定义构件手填 ζ + 排气罩（08K106 图集数据）+ 风道管件查表（《通风工程》王汉青 附录5：67 个管件 1708 行，参数轴精确匹配不插值，书页逐行标注）；清单逐条累加 ΔP，ζ 不跨动压基准相加 |
| 单位换算 M7 | 单位表由 `/api/v1/meta` 下发，冷吨分美制/日制 |
| 页面生命周期 | 关闭最后一个页面后停止本地服务，可在右上角切换；设置记忆在本机 |

V1.1（P1）未开放：制冷循环、饱和水蒸气表页、气象库、保温校核、计算书导出。
蒸汽介质本身已可在“状态点”中查询。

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
.venv\Scripts\pip install CoolProp fastapi uvicorn pytest pyinstaller httpx
.venv\Scripts\python backend\run.py --port 8765 --no-browser
```

打开 <http://127.0.0.1:8765/>；接口文档 <http://127.0.0.1:8765/api/docs>。

## 目录

```
backend/
  app/
    main.py            应用装配、错误映射、静态托管、打包启动
    lifecycle.py       页面存活检测与关页退出策略
    api/v1/            路由与 Pydantic 模型（契约层）
    core/              计算内核（无 Web 依赖）
      data/            工程数据 CSV/JSON（带版本号）
      errors.py        DomainError
      fluid.py         空气物性、Colebrook-White、Darcy-Weisbach
      duct.py          风系统
      moist_air.py     湿空气
      refrigerant.py   制冷剂
      steam.py         IF97 水/蒸汽
      water_pipe.py    水系统
      state.py         通用状态点
      metadata.py      单位表、版本、能力目录
  tests/               内核单测 + 接口测试 + 解耦检查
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
  实施计划.md
  接口契约.md
  校验报告.md
  决策记录.md
```

## 测试与校验

```bash
cd backend
..\.venv\Scripts\python -m pytest -q
cd ..
.venv\Scripts\python scripts\validate.py
```

- 184 项测试：数值锚点、边界错误、参数对一致性、接口契约、内核无 Web 依赖、前端零公式扫描、
  无前端时 API 可用、页面生命周期策略与退出逻辑。
- 校验报告：IF97 官方值偏差 0.000%；水/蒸汽 20 点对 iapws 独立实现 0.000%；
  制冷剂公开表锚点 33 点最大 0.22%；湿空气锚点 h 0.009 kJ/kg、d 0.002 g/kg；
  风管 20 工况对 Swamee-Jain 最大 0.32%。与 HAPropsSI 的湿空气差异见报告第 3.1 节（模型口径）。
  局部阻力：附录5 管件查表抽样 14 点与锚点 4 点（08K106 条缝罩 ζ=2.34 + 附录5 管件 3 例）ζ→Z 复算
  0.000%，/meta duct_fittings 目录抽查 5 项通过（报告第 6 节）。
- 性能（本机）：制冷剂单点 0.25 ms、湿空气 0.05 ms、101 行 P-T 表 0.112 s。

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
2. **蒸汽**：V1.0 状态点计算器支持蒸汽；M6 独立饱和表页按计划放 V1.1。
3. **对照数据**：IF97 使用官方校验值；制冷剂使用公开表锚点。PRD 要求的“每个工质 20 点教材比对”
   需用户提供教材扫描页后补录（见实施计划 6.3），校验脚本可直接追加锚点。
4. **工程数据**：风管规格/壁厚、管材系列为常用系列录入，发布前需与 GB 50243 等原文核对；
   数据文件可编辑，版本号在 `backend/app/core/data/version.json`。
5. **不预生成物性表**：所有热力物性由状态方程/模型实时计算；规格、壁厚、推荐流速等工程数据以 CSV 内嵌，
   查表类 ζ（08K106 排气罩、《通风工程》附录5 风道管件）同样以 CSV 内嵌并逐行标注图集/书页出处。

## 已知限制

- 规范类数据（壁厚、管材系列、推荐流速）尚未与标准原文逐条核对；界面标注“待核对”。
- 工程数据的界面内编辑/导入/恢复默认（NFR-04）尚未实现，当前通过编辑 CSV 并重启生效。
- A4 计算书导出、h-d 图、制冷循环属 P1/P2，未开放。
- 制冷剂逐工质 20 点教材比对待补（见上）。