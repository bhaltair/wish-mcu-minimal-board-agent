# Changelog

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
