# Changelog

## [0.5.0] - 2027-01-01

### Fixed（网名/文字与元件重叠）

- 网名压引脚号/本体（根因）：蓝色网名画在 stub 中点并向右生长，左侧引脚的网名会越过 stub 压到引脚号。
  新增 `compute_stub_lengths()` 逐器件计算 stub 长度：对每个已接引脚取
  `2 × (网名宽 + 引脚号占位 + dx)`（向上取 5 网格）再取器件最大值；`STUB_NUM_GAP` 3.5 → 7（约 1.5 字符宽）
  - 本设计结果：U1=85、J1=100、J3=85、C11=70、C10/Y2/U2/U3=60，其余 50（v9 全部为 50，仅 J1=100）
  - 带宽残留影响：`GAP_X` 20 → 5（占位宽已含 stub 与网名，行间距只作视觉留白），6 个区块仍全在 A4 内、不压标题栏
- 单列排针方向画反：`_stub_for` 对 `min(cxs)==max(cxs)` 误走“左右任选安全方向”，J2/J3 整列引脚在符号左侧
  却向右引出、穿进符号本体并压住引脚号；改为整列在中心轴左侧即向左，仅 `px == cx` 的竖直两脚符号按上下伸出
- 轻触开关 SW1：型号文字（`Name`）默认画在下方两排引脚上压住 `GND` 网名 → 下移 34；
  位号默认与顶排引脚号挤一行 → 上移 26（新增 `SWITCH_DESIGNATOR_RAISE`）
- LED D2 位号定位在符号右侧 `(x+15, y)`；`place_components` 已固化（v9 时该修正仅手工做过）
- 型号文字压本体边框：库符号默认 `Name` 基线只在本体下沿下方约 4.4，而字顶高约 6.2 →
  D1(TVS)/Y1、Y2(晶振)/U2(稳压) 的型号文字压住本体下边框；新增 `NAME_BELOW_CLEAR=9`，
  `place_components` 对 `NAME_BELOW_CATEGORIES={"tvs","crystal_hse","crystal_lse","regulator"}`
  把 `Name` 下移到本体下沿以下 9、x 对齐本体左沿

### Verified

- v10 工程 `wish-mcu-v10-1798776630000`：30 器件 / 103 条 stub（103/103）/ 6 区块
- 回读网表：103 个已接引脚 0 差异、20 网络 0 差异、0 单端口网络；DRC 仅 2 组 `CHECKFLOATPIN`（34 个未用脚）
- `reports/v10-schematic.svg`：全部文字两两互比 **0 重叠**（v9 为 5 处），蓝色网名压图形 **0 处**（v9 为 10 处）；
  黑色文字压图形仅剩库符号自带的引脚号贴引脚线（U2/U3）与标题栏 `Board1` 字形盒贴表格线（非布局问题），
  型号文字压本体边框 4 处 → 0
- 工程标题栏项目名已修正为 `wish-mcu-v10-1798776630000`（复制工程时沿用了 v9 名称）
- 单元测试 6/6 通过

## [0.4.0] - 2026-12-31

### Fixed（逐块深度评审批次）

- 电路设计修正：`U2.CE` 接 `VBUS_R`（不再悬空）、`U3.3 GND` 接地、`C2.2/C3.2` 接地、
  `SW1` 并在 `NRST`/`GND` 之间（复位按键）、删除串联的 R7、晶振负载电容改为 10pF 并注明 CL 计算
- `rules_check.py` 新增 4 类检查：`COMPONENT_OPEN`、`REGULATOR_CE_FLOATING`、
  `RESET_BUTTON_OPEN`、`LED_OPEN_CIRCUIT` / `LED_LIMITER_MISSING`
- 布局重写（`eda_writer.py`）：
  - 器件全部横放，占位半宽统一含两侧 `STUB_LEN=50` 的 stub 与网名文字；`STUB_LEN` 必须是 GRID 整数倍，
    否则 DRC 报 `NETOBJECTONGRID`
  - 行内按宽度贪心折行，`GAP_X=20 / ROW_GAP=16`，区块内不再出现上下重叠的竖放容阻
  - J1（USB-C 长引脚号 A1B12…）单独用 `STUB_OVERRIDES={"J1":100}` 加长 stub，网名不再压引脚号
  - J2/J3 排针移入左下角 F 区块（`col=-1`，宽 400，避开右下角标题栏），并按 header 类多留 12 行高
  - `block_layout` 增加标题栏避让检查（`TITLE_BLOCK=(460,10,1160,190)`），区块压住标题栏直接报错

### Verified

- v9 工程 `wish-mcu-v9-1798728693557`：30 器件、103/103 stub、6 区块
- 回读网表：103 个已接引脚与 design.json 0 差异，20 网络 0 差异，0 单端口网络
- DRC：仅 2 组 `CHECKFLOATPIN`（34 个设计上未用引脚）
- `reports/v9-schematic.svg`：1155×816，30 个位号齐全，无网名/引脚号重叠，无区块压标题栏
- 单元测试 6/6 通过

## [0.3.3] - 2026-12-31

### Changed

- 原理图自动布局改为**按功能分块**（`FUNCTION_BLOCKS`）：
  - 左列：A 电源输入 USB-C 5V / B 稳压 3.3V / D 时钟 8MHz+32.768kHz
  - 右列：C 主控 STM32F103C8T6（含去耦/BOOT/NRST）/ E 接口与指示
  - 每块写入一条矩形边框 + 一行区名（`sch_SourcePrimitiveRectangle.add` / `Text.add`），
    器件只排在自己块内，块内仍按外接高度折行并吸附 5 网格
  - 两列各占一半可用宽度（535），块内自动折行；未列入的器件进“其他”块兜底
- 新增 `block_layout()`（返回器件坐标 + 区块边框），保留旧 `auto_layout()` 作为无分区行布局

### Verified

- v6 工程：31 器件 / 5 区块（边框+区名）/ 102 stub 写入成功
- 21 网络与 v5 完全一致；DRC 仍是 2 组 `CHECKFLOATPIN`（与 v5 同批未用引脚）
- `reports/v6-schematic.svg`：easyeda-viewer 导出 1155×671，5 个区块标题全部渲染

## [0.3.2] - 2026-12-31

### Fixed

- `eda_writer.py` 连线改为“网络名 stub”方案：每个引脚写一条带 net 名的短导线，
  同名网络由 EDA 自动合并（实测 v3：31 器件、102/102 stub、21 网络对账一致），
  不再画横跨整图的网络车道（旧方案网表对不上、DRC 15 条）
- 自动布局改为按符号外接高度分行，并吸附到 5 的网格：
  - 旧版固定 6 列、y=720 起，U1 外接高 230，顶端 835 > A4 图框 825，报 5 条 `OBJECTOUTSIDESHEET`
  - 新版用 `lib_Symbol.getGeometry` 的引脚/本体范围算半宽半高，行高=本行最高器件；高器件独占一行
  - 中心坐标吸附到 5 的倍数（不吸附会报 `NETOBJECTONGRID`，实测多出 63 条）
- 保存后等待落盘：`waitForPersistReady({projectId})`（无参报 `PARAM_REQUIRED`）

### Verified

- v4 工程（旧布局）：DRC 2 条 `CHECKFLOATPIN` + 63 条 `NETOBJECTONGRID`
- v5 工程（新布局 + 网格吸附）：DRC 仅 2 条 `CHECKFLOATPIN`（设计上未用的引脚），
  31 器件、21 网络与设计稿完全一致，0 条越界 / 0 条网格告警

## [0.3.1] - 2026-12-31

### Added

- 接入 EasyEDA 官方离线查看器 `easyeda-viewer` v0.7.17（Apache-2.0，单文件 HTML）
  - `web/easyeda-viewer.html`：原样内嵌，浏览器内离线解析/渲染 `.eprj3/.epro2/.zip`
  - `web/viewer-embed.html`：自动化入口（`loadProjectFiles` / `exportCurrentSvg`）
  - `tools/viewer_export.mjs`：headless Chrome + CDP 驱动，工程 → SVG/PNG
- `NOTICE`：记录第三方组件许可（viewer Apache-2.0）与参考项目（airhardware / easyeda-eprj3-skill，MIT）
- `reports/viewer-test.svg`：用 `blank-eprj3.zip` 实测导出（P1/PCB1/Panel1 三个文档，1202×857）

### Notes

- 无头/后台标签页的 iframe 里 `requestAnimationFrame` 会被节流，viewer 的加载流程依赖它；
  直接 `node tools/viewer_export.mjs`（headless Chrome）不受影响
- viewer 只认 EasyEDA 原生文件，不认 `design.json`；本项目的设计稿预览仍用 `--html`

## [0.3.0] - 2026-12-31

### Added

- `src/wish_mcu_agent/svg.py`：BoardDesign → 自包含 HTML 原理图（内联 SVG，零依赖）
  - 5 个功能区块（电源输入 / 稳压 / 主控 / 时钟 / 接口指示），区块与器件尺寸自适应
  - 每个引脚画短引线 + 网络标签，同网名同色；悬停高亮同名网络
  - 校验：31 个器件本体 0 重叠、102 个网络标签均在画框内
- CLI 新增 `--html FILE`（输出 Web 原理图）与 `--design-json FILE`（输出 design.json 中间产物）
- 单元测试新增 `test_web_schematic_html`（器件齐全、网络标签数一致、无重叠）
- 方案结论：参考 openLuat/airhardware 的“design.json 唯一事实来源 + 门禁 + 回读比对”，
  走 `BoardDesign → design.json → 渲染/写工程 → 回读比对` 的中间层路线

### Changed

- README 更新“当前已完成”“快速开始”“测试案例”三节

## [0.2.0] - 2026-12-31

### Changed

- 确定第一版 MCU：STM32F103C8T6（立创 C8734，LQFP-48）
- 新增 datasheet 核对卡 `docs/datasheet-notes/stm32f103c8t6.md`
- 白名单从占位更新为部分可用，补全 MCU 引脚、晶振、电源和调试信息
- 提示词模板主控与晶振改为 STM32F103C8T6 和 8 MHz + 32.768 kHz
- 设计基线 MCU 与晶振条目同步更新

### Fixed

- 纠正了原提示词中 40 MHz 晶振不适用于 STM32F103 的问题

## [0.1.0] - 2026-12-31

### Added

- 初始化仓库结构
- 添加中文 README
- 添加设计基线文档
- 添加工艺能力、原理图和 PCB 规则草案
- 记录第一阶段 CLI 能力验证结果

### Verified

- `lceda-pro doctor` 连接成功
- 原理图器件与网表读取可用
- 原理图 DRC 可用
- BOM 导出可用
- 本地工程创建、保存、重开后器件保留
- 本地工程 PCB 打开与 DRC 可用
