# Changelog

## [0.8.0] - 2027-01-02

### Added（排障靠查表，不靠模型推理）

目标：任何 Agent / 模型（包括指令遵循较弱的国产模型）装了就能用，失败时按错误码照抄即可。

- 新增 `diagnose.py`：15 个错误码的唯一事实来源（`what_happened` + 可照抄的 `how_to_fix`）、
  `WishError` 结构化异常、`render_failure()` 四行式失败输出（错误码 / 现象 / 照抄修复 / 照抄重跑）
- 三个自检命令：`wish.py doctor`（9 项体检 + 自动自愈 + 给出下一步完整命令）、
  `wish.py validate "<需求>"`（只跑门禁，不碰客户端）、
  `wish.py inspect <目录>`（离线解析 esch2，列位号/网络/导线/图框属性，不需要客户端）
- `doctor` 可自愈两项：残留 `.chrome-profile` 浏览器锁、失效的 CLI 检测器缓存；
  其余失败项各自给出确切修复命令，不需要判断原因
- `--eprj3` 主链路自动预检；`delivery.generate()` 按阶段把底层异常翻译成
  `TEMPLATE_MISSING` / `EDA_CLIENT_NOT_FOUND` / `EDA_OPEN_FAILED` / `EDA_SESSION_FAILED` /
  `SVG_EXPORT_FAILED` / `REACT_NOT_CONVERGED` / `DRC_FAILED` 等错误码
- `SKILL.md` 补「三条铁律」与「错误码 → 固定动作」决策表；README 补自检命令与排障契约

### Fixed

- `--json` 时进度日志污染 stdout 导致输出不是合法 JSON；改为 `verbose=not as_json`
- 无参数运行原来会阻塞读 stdin；改为默认跑 `doctor` 并给出下一步
- argparse 英文报错改为中文 `BAD_USAGE` + 照抄修复命令
- `inspect` 曾把库符号文档（docType=SYMBOL）里的占位图框属性空值误报为
  `OBJECTOUTSIDESHEET` 风险；改为只统计 `SCH_PAGE` 段
- 单测 11 → 15，新增体检结构、结构化错误、离线门禁、离线 inspect 四组

## [0.7.0] - 2027-01-02

### Added（需求真正驱动设计 + 自举入口）

- `BoardRequest` 增加 `hse` / `lse`，连同已有 `uart` / `led` 共四个可选功能块开关；
  `requirements.feature_switches()` 识别"不要串口/不带指示灯/不要晶振/不要 32.768kHz 低速晶振"
  这类紧贴关键词的显式否定，默认全开，不替用户脑补关闭
- `design.py` 按开关整块生成/删除器件与网络：不要串口时去掉 U3/J3/USB 数据线/串口交叉
  （USB-C 退化为供电-only），不要晶振时 HSE 与 LSE 及其负载电容一起去掉，
  不要指示灯时 R6/D2/LED_A 一起去掉。设计稿规模随需求在 20~30 器件 / 11~20 网络间变化，
  六档组合全部通过规则门禁
- 根目录自举入口 `wish.py` + `wish.cmd` / `wish.sh`：把 `src/` 塞进 `sys.path`，
  去掉 `PYTHONPATH=src` 隐性契约，任意 cwd 可调用；仓库内所有资源仍按 `__file__` 定位
- `cli_bridge` 去掉硬编码 `~/.workbuddy/skills/easyeda-cli`：按 `EASYEDA_CLI_SKILL_DIR`
  与多种 Agent 宿主目录探测官方检测器，兜底链增加 `EASYEDA_CLI_BIN` / `LCEDA_PRO_BIN`

### Fixed

- `clear_page()` 原按"本次 design 的位号集合"删器件，换更小需求复用同一输出目录时
  旧设计独有器件会残留成悬空器件；改为删除所有能读到位号的组件，
  读不到位号的 A4 图框/标题栏组件仍保留
- 功能区块标题去掉写死的 "8MHz / 32.768kHz" 与 "串口排针"，避免只开部分功能块时标题失实

### Verified

- 单元测试 11/11（新增 `test_feature_switches_change_design`）

## [0.6.0] - 2027-01-01

### Added（ReAct 自纠正循环：写工程 → 导 SVG 检测 → 调参数 → 重写）

- 新模块 `react.py`（循环本体）+ `svg_check.py`（Observe 层检测器）+ `eda_writer.py`
  参数化改造（`set_layout_params()/reset_layout_params()/P(name)`，16 个布局参数可运行时覆盖）：
  布局生成是确定性的，但参数与符号几何、网名宽度的相互作用无法一次算对——v9→v10 踩的每个
  坑（stub 太短、标题贴框、本体出框、行高不够）都属于这一类，现在变成自动闭环，
  CLI `--react N` 开启，每轮参数/违规/动作记入 trace
- `svg_check.py`：五类几何检查（文字互压 / 网名压文字 / 网名压图形 / 黑字压图形 / 越出 A4 图框），
  全部按 Arial 真实字宽；单跑 `python -m wish_mcu_agent.svg_check <svg>`
- `place_components/write_project/refine` 接受符号几何缓存 `devs`：OFFLINE 会话查不了元件库
  （`lib_Device.getByLcscIds` 需要 ONLINE），且每轮重写不必重复查库
- E2E 实测：故意用坏参数（ROW_GAP=0 / GAP_X=5 / MIN_HALF_H=10）写一轮 → round 0 检出 17 处违规 →
  自动调整 4 个参数（ROW_GAP 0→4、MIN_HALF_H 10→14、SWITCH_EXTRA_H 16→20、BLOCK_TITLE_DY 13→16）→
  round 1 零违规通过
- 规则设计的实测教训：TEXT_VS_GRAPHICS 的杠杆是**扩行高**（ROW_GAP/MIN_HALF_H/SWITCH_EXTRA_H），
  不是把文字推得更远——`NAME_BELOW_CLEAR/SWITCH_VALUE_DROP` 增大只会把型号推进下方边框/网名，
  E2E 第一版按"推文字"调了 4 轮不收敛，改成"扩行高"后 1 轮收敛

### Fixed（react 循环不再破坏图框/标题栏）

- 图框/标题栏是页面上的一个无位号组件（partId `pid8a…`）+ A4 图框符号文档（`Drawing-Symbol_A4`）：
  无差别清页把它删掉后，客户端保存时连符号文档一起丢，SVG 从此无边框无标题栏
- `clear_page()` 只删 designators 集合内的器件（`sch_SourcePrimitiveComponent.get` 逐个读位号，
  读不到的保留）；冒烟验证：清页重写后 `svg_check` 0 违规、标题栏在
- `write_project` 的 `waitForAllDocsConsistent` 加 8s 上限（部分会话状态下会永久挂起）；
  新会话需轮询 `getCurrentProjectInfo()` 到非空再做画布操作

## [0.5.2] - 2027-01-01

### Fixed（器件伸出区块边框）

- E 区 U3 本体伸出区块下边框 5（上轮只修了文字，框没框住器件）：
  `_symbol_half_sizes()` 只按引脚 span 算占位半高，而 CH340E 本体 ±32、引脚只有 ±20，
  行高被低估 24 → 改为引脚范围与 `bodyBBox` 取 max（U1 本体 ±125 同理修正）
- 左列总高随之超出可用高度，F 块被顶出图纸下沿：`_side_label_pad()` 对"单列引脚全在中心轴一侧"
  的器件（J2/J3 排针整列在左）只在该侧加长留白（原来两侧都加，J2+J3 一行放不下被迫折两行）；
  现在 J2/J3 同排一行，F 块高度 204 → 122
- SW1 型号下移 40 后压到下一行 C4 的 GND 网名：`parts_of()` 给 switch 类别加 `SWITCH_EXTRA_H=16`
  行高补偿，型号落在行间空隙里，上下都有净空

### Verified

- 重排后（工程 `wish-mcu-v10-1798776630000`）回读：30 器件 / 103/103 引脚 / 20 网络 0 差异 / 0 单端口，
  DRC 仍仅 2 组 `CHECKFLOATPIN`
- 脚本断言 + 渲染复核：6 个区块内所有器件本体 + 103 条 stub 全部在区块边框内，无一出框
- `reports/v10-schematic.svg`：文字两两 0/361 重叠、蓝字压图形 0、黑字压图形仅剩标题栏 `Board1` 1 条
- 单元测试 7/7 通过

## [0.5.1] - 2027-01-01

### Fixed（U3 引脚序号压引脚线）

- E 区 U3（CH340E）引脚序号 1~10 与引脚重叠（根因在系统库符号，不在布局）：
  - 该符号把 `Pin Name` / `Pin Number` 的 `fontSize` 写成 **9.72222**（其它符号默认 8），引脚间距只有 10；
  - 引脚号属性 y 设成 `引脚 y + 1`（STM32/ME6211 等默认符号是 `引脚 y - 0.915`），字顶离上一根引脚线只剩负值；
  - 两条叠加：9.72 字号时序号字顶越过上一根引脚线 **2.47**，缩到 8 后仍只贴线（净空 0.07）
- 新增 `eda_writer.normalize_symbol_fonts()`：写入落盘后对工程内嵌符号副本（`sch/*/*.esch2`）做归一化
  ① 引脚名/号字号 >8 钳到 8；② 引脚号属性 y 比引脚高的挪回 `引脚 y - 0.915`（与库默认符号居中对齐）；
  不显示（`x:null`）的属性（如 LED 的隐藏引脚号）不动；幂等（二次调用 0 改写）
- `eda_writer` CLI 写入后自动执行，`--out` JSON 的 `summary.symbol_font_fixed` 记录改写条数（本工程 30 条 = 10 名 + 10 号 + 10 号位置）

### Verified

- v10 工程 `wish-mcu-v10-1798776630000` 重新回读：30 器件 / 103/103 引脚 0 差异 / 20 网络 0 差异 / 0 单端口，DRC 仍仅 2 组 `CHECKFLOATPIN`（34 个未用脚）
- `reports/v10-schematic.svg` 重新导出（125419 字节）：文字两两 0/361 重叠、蓝字压图形 0；
  黑字压图形从 9 条降到 **1 条**（仅标题栏 `Board1`，非布局）；U3 引脚号与引脚线 6 倍放大复核已居中不压线
- 单元测试 7/7 通过（新增 `test_symbol_pin_font_normalized`）

## [0.5.0] - 2027-01-01

### Fixed（网名/文字与元件/框线重叠、相邻器件视觉粘连）

- 网名压引脚号/本体（根因）：蓝色网名画在 stub 中点并向右生长，左侧引脚的网名会越过 stub 压到引脚号。
  新增 `text_width()`（Arial/Helvetica 字宽表，CJK 1em）与 `compute_stub_lengths()`：
  对每个已接引脚取 `2 × (网名宽 + 引脚号占位 + dx)`（向上取 5 网格）再取器件最大值；`STUB_LEN` 降到 35 作基础值
  - 旧版按 0.56em 恒宽估算，低估大写/数字约 15%（`USART1_TX` 实测 46.2 而非 40.3），故 v10 前半段仍有“网名末字贴引脚号”
  - 本设计最终 stub：U1=100、J1=100、J3=95、C11=85、C10/C9/Y2/U2/U3=65、J2=60、C5/D1/R6=50、C8/Y1/SW1=45、R2/R3=40，其余 35
- 相邻器件引脚“连成一条线”：`GAP_X` 改为两侧 stub 尖端之间的净空并固定 20（之前只留 5）；
  同时 `ROW_GAP=8 / BLOCK_GAP=8 / BLOCK_PAD=8` 腾出版面，6 个区块仍在 A4 内（D 底 223 > 标题栏顶 190，F 底 51）
- 区块标题压框线：标题字顶离上框线只有 0.36 → `BLOCK_TITLE_H=32`（标题带同时容纳伸出本体的首行位号，
  U1/U3 位号在本体上方 ~23）、标题基线 `BLOCK_TITLE_DY=13`（字顶净空 ~3）
- 单列排针方向画反：`_stub_for` 对 `min(cxs)==max(cxs)` 误走“左右任选安全方向”，J2/J3 整列引脚在符号左侧
  却向右引出、穿进符号本体并压住引脚号；改为整列在中心轴左侧即向左，仅 `px == cx` 的竖直两脚符号按上下伸出
- 轻触开关 SW1：型号（`Name`）压 GND 网名 → 下移 40；位号与顶排引脚号挤一行 → 上移 26（`SWITCH_DESIGNATOR_RAISE`）
- 属性坐标与渲染基线差 3.2（viewer 在属性锚点上方 3.2 落笔），旧值实际净空只有 0.4：
  - 短本体器件（TVS/晶振/稳压）型号压本体下边框 → `NAME_BELOW_CLEAR=12.5`（`NAME_BELOW_CATEGORIES`）
  - 连接器/排针/MCU 的型号默认挂在本体下方，会压下一行的位号/网名 → 改为摆到位号右侧同一行
    （`NAME_BESIDE_CATEGORIES={"connector","header","mcu"}`，`NAME_BESIDE_GAP=8`）
- LED D2 位号定位在符号右侧 `(x+15, y)`（`place_components` 固化）
- 工程标题栏项目名沿用 v9 → 修正为 `wish-mcu-v10-1798776630000`

### Verified

- v10 工程 `wish-mcu-v10-1798776630000`：30 器件 / 103 条 stub（103/103）/ 6 区块
- 回读网表：103 个已接引脚 0 差异、20 网络 0 差异、0 单端口网络；DRC 仅 2 组 `CHECKFLOATPIN`（34 个未用脚）
- `reports/v10-schematic.svg`：全部文字两两互比（按真实字宽）**0 重叠**，蓝色网名压图形 **0 处**；
  黑字压图形仅剩库符号自带的引脚号贴引脚线（U2/U3）与标题栏 `Board1` 字形盒贴表格线（非布局问题）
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
