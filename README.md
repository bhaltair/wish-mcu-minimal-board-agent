# 许愿式 MCU 最小系统板生成 Agent

> 参赛话题：`#嘉立创EDA AI生态热身赛`

用自然语言描述一块 MCU 最小系统板的需求，Agent 在明确的白名单、工艺和检查规则下，生成可编辑的嘉立创 EDA `.eprj3` 工程，并输出 BOM、检查记录和交付报告。

> 当前状态：**以 Skill 交付**（见根目录 `SKILL.md`）。许愿 → 规则门禁 → 官方 CLI 写 `.eprj3` 工程 → ReAct 自纠正 → 原生 DRC 全链路已跑通；PCB 与生产文件尚未实现。

## 1. 项目解决什么问题

硬件初学者和快速原型开发者经常需要重复搭建一整套 MCU 最小系统电路：USB-C 供电、稳压、主控、时钟、复位、SWD 调试口和串口。本项目的目标不是让 AI 自由发挥任意硬件，而是验证一条受约束的流程：

```text
自然语言需求
  → 需求拆解与确认
  → 白名单器件选型
  → 原理图生成与检查
  → PCB 生成、布局与布线
  → DRC / 一致性 / 交付文件核验
  → 可编辑 .eprj3 工程与验收报告
```

## 2. 第一版范围

第一版只支持这类板卡：

- 单颗白名单 MCU
- USB-C 5V 输入
- 3.3V 稳压输出
- 时钟、复位、启动配置
- SWD 调试接口
- UART 串口
- 双层 PCB
- 用户可指定板框尺寸和安装孔

第一版明确不支持高压、大电流、电机、射频、DDR、BGA、四层以上复杂板卡，也不承诺直接量产。

## 3. 目标用户

- 熟悉需求但不熟悉 EDA 操作的硬件初学者
- 需要快速制作原型的学生和创客
- 希望验证 AI 硬件开发流程的开发者
- 需要复用基础 MCU 电路的工程人员

## 4. 核心功能

- [ ] 需求解析与缺失字段追问
- [ ] 器件白名单选型
- [ ] Datasheet 关键参数核对
- [ ] 原理图生成与规则检查
- [ ] PCB 生成、布局和布线
- [ ] DRC、未布线网络和一致性核验
- [ ] 导出 Gerber、BOM 和贴片坐标
- [ ] 保存后重新打开工程进行回读验证
- [ ] 生成中文验收报告
- [ ] 支持有限改版并输出变更记录

## 5. 当前已完成

- 已验证嘉立创 EDA 专业版 CLI 连接
- 已验证原理图器件读取、网表读取和原理图 DRC
- 已验证 BOM 数据导出
- 已建立独立本地测试工程
- 已验证原理图放置 LED、保存、重新打开后器件保留
- 已验证本地工程 PCB 打开与 PCB DRC
- 已整理第一版设计基线和规则文件
- **需求解析 → 设计稿（BoardDesign）→ 规则检查 → Markdown 报告** 全链路可跑（`python -m wish_mcu_agent`）
- **Web 原理图**：`--html` 输出自包含 HTML（内联 SVG），6 个功能区块、30 器件、20 网络，悬停网络标签可高亮
- **design.json**：`--design-json` 输出中间产物（器件 + 网络表），作为渲染与后续写工程的唯一事实来源
- **Skill 交付**：根目录 `SKILL.md` 供 Agent 安装后直接许愿生成工程；自带 `templates/blank-e2e.zip`（干净 A4 图框 + 18 个白名单器件库文档）与 `resources/devs.json`（补齐本地库缺失的 4 个 LCSC 编号）
- **一键生成 `.eprj3`**：`python -m wish_mcu_agent "<需求>" --eprj3 <输出目录>`，经官方 `easyeda-cli` skill 检测器与 `--mode offline` 会话驱动
- **ReAct 自纠正**：`svg_check` 五类图面检测 → 按违规类型调布局参数 → 清页重写，trace 落盘 `reports/delivery.json`
- 单元测试 10/10 通过（`python tests/test_agent.py`）
- 参考 openLuat/airhardware 的做法：中间层 + 门禁 + 回读比对（见下“技术方案”）

## 6. 技术方案

```text
用户自然语言
  → 结构化需求单（BoardRequest）
  → 器件白名单与 datasheet 参数
  → 设计稿 BoardDesign（器件 + 网络表）
  → 规则检查
  → Web 原理图 / 嘉立创 EDA 工程
  → 保存、重开、回读比对
  → 检查与报告
```

关键原则：

- 模型负责理解需求和解释结果
- 白名单与规则负责约束硬件选择
- **设计稿（BoardDesign → design.json）是唯一事实来源**：Web 渲染、写工程、验收比对都以它为准
- 检查脚本负责核验结果
- 未执行的检查不能声称通过

## 7. 目录结构

```text
wish-mcu-minimal-board-agent/
├── README.md
├── LICENSE
├── CHANGELOG.md
├── .gitignore
├── docs/
│   ├── design-baseline.md
│   ├── datasheet-template.md
│   └── datasheet-notes/
├── rules/
│   ├── process-capability.yaml
│   ├── schematic-rules.yaml
│   ├── pcb-rules.yaml
│   └── selection-whitelist.yaml
├── prompts/
│   └── minimal-system-board-v1.md
├── src/
│   └── wish_mcu_agent/
│       ├── cli.py          # 命令行入口（--html / --design-json）
│       ├── requirements.py # 需求解析
│       ├── whitelist.py    # 白名单加载
│       ├── design.py       # 设计稿生成（BoardDesign）
│       ├── rules_check.py  # 规则检查
│       ├── svg.py          # BoardDesign → Web 原理图 HTML
│       ├── eda_writer.py   # 写入嘉立创 EDA 工程（需 lceda-pro）
│       └── agent.py        # 编排 + 报告
├── web/
│   ├── easyeda-viewer.html # 官方离线查看器（Apache-2.0 单文件，内嵌）
│   └── viewer-embed.html   # 自动化入口：把工程喂给 viewer 并导出
├── tools/
│   └── viewer_export.mjs   # headless Chrome 驱动 viewer 导出 SVG/PNG
├── tests/
│   ├── cases/
│   └── fixtures/
└── reports/
```

## 7.1 官方查看器 easyeda-viewer（离线预览 .eprj3）

`easyeda-viewer` 是嘉立创 EDA 官方的离线查看器（Apache-2.0，单文件 HTML，浏览器内解析/渲染，不联网、不上传）。我们用它做两件事：

- **不打开 EDA 客户端**就能查看/评审 `.eprj3`、`.epro2`、`.zip` 工程
- **脚本化导出**：`tools/viewer_export.mjs` 用 headless Chrome 打开工程并导出 SVG/PNG

```bash
# 直接打开（浏览器）
start web/easyeda-viewer.html
# 把工程拖进去，或加载 web/viewer-embed.html

# 自动化导出（需要本机 Chrome/Edge；Node >= 18）
node tools/viewer_export.mjs --zip blank-eprj3.zip --out reports/viewer-test.svg
```

实测结论（`tests` 之外，见 `reports/viewer-test.svg`）：加载 airhardware 的 `.eprj3` 模板 zip，识别出 3 个文档 `P1(SCH_PAGE) / PCB1(PCB) / Panel1(PANEL)`，导出 1202×857 的 SVG。

**边界**：viewer 只认 EasyEDA 原生文件，不认我们自己的 `design.json`。所以本项目的设计稿预览仍用 `--html` 生成的 Web 原理图；等 EDA 后端能产出 `.eprj3` 后，再走 viewer 做“工程级回看”。

## 8. 快速开始

### 环境要求

- 嘉立创 EDA 专业版桌面客户端
- CLI 推荐版本：`v4.1.118+`
- Node.js / Python 视后续实现而定
- Git

### 检查 CLI 连接

```bash
lceda-pro doctor
```

期望看到：

```json
{
  "connected": true,
  "versionMatch": true
}
```

### 查看可用命令

```bash
lceda-pro --help
```

### 用一句话生成设计稿与 Web 原理图

需求解析、白名单、规则检查和 Web 原理图渲染都不依赖 EDA 客户端：

```bash
PYTHONPATH=src python -m wish_mcu_agent \
  "生成一块 STM32F103C8T6 最小系统板，USB-C 5V 供电，3.3V 输出，8MHz 晶振，复位、SWD 调试口、UART 串口和电源指示灯，双层板 60x45mm，4 个 M3 安装孔" \
  --html reports/schematic-preview.html --design-json reports/design.json
```

会得到：

- `reports/design.json`：中间产物，器件清单 + 网络表（唯一事实来源）
- `reports/schematic-preview.html`：自包含的 Web 原理图，用浏览器打开即可（内联 SVG，悬停网络标签高亮）
- `reports/report-YYYYMMDD-HHMMSS.md`：Markdown 报告（需求确认单 / 问题清单 / BOM 草稿 / 网络表 / 统计）

### 运行测试

```bash
PYTHONPATH=src python tests/test_agent.py
```

当前 10 个测试：覆盖正常/异常需求、40 MHz 晶振拦截、板框尺寸、器件库统计、Web 原理图完整性、库符号字号归一化、布局参数覆盖、SVG 五类检测、ReAct 参数规划与字号归一化落盘。

### 以 Skill 方式安装并一键生成原理图（推荐）

把本仓库作为 Skill 安装给 Agent（WorkBuddy 等），Agent 读根目录 `SKILL.md` 后即可替用户生成。手动执行等价命令：

```bash
cd <skill-dir>
PYTHONPATH=src python -m wish_mcu_agent \
  "生成一块 STM32F103C8T6 最小系统板，USB-C 5V 供电，双层板，板框 60x40mm，四角 M3 安装孔，需要 SWD 和串口" \
  --eprj3 out/board --react 2
```

输出 `out/board/board.eprj3`、`out/board/reports/delivery.json`（ReAct trace + 原生 DRC）与各轮 SVG。检测客户端优先走官方 `easyeda-cli` skill，未安装时自动降级为 PATH 探测；本地工程固定 `--mode offline`。

### 写入嘉立创 EDA 工程并回读校验（v10 历史记录）

```bash
PYTHONPATH=src python -m wish_mcu_agent.eda_writer \
  --session <lceda-pro 会话> --project <工程 UUID> \
  --design-json reports/design.json --out v10_write.json --verify
```

v10 实测（工程 `wish-mcu-v10-1798776630000`）：

- 写入 30 器件 / 103 条带网名 stub（103/103 成功）/ 6 个功能区块
- 回读网表逐引脚比对：103 个已接引脚与 design.json **0 差异**；20 个网络 0 差异，0 个单端口网络
- 原理图 DRC：仅 2 组 `CHECKFLOATPIN`（设计上未使用的 34 个引脚：U1 未用 IO、J1 SBU1/SBU2、U2.4、U3 RTS#/CTS#/TNOW），无越界、无网格告警、无网络冲突
- 文字/图形冲突检查：按真实字宽复核，SVG 中全部文字两两互比 **0 重叠**（v9 有 5 处网名压引脚号/型号、另有多处末字贴引脚号）、蓝色网名压图形线段 0 处（v9 有 10 处）；黑字压图形仅剩标题栏 `Board1` 1 处（非布局，U3 引脚号压线已随字号归一化消除）
- `tools/viewer_export.mjs` 导出 `reports/v10-schematic.svg`（1155×816），30 个位号齐全

版式要点（`eda_writer.py`）：

- stub 长度不再固定 50：`text_width()` 按 Arial 字宽表算真实文字宽（0.56em 恒宽会低估大写/数字约 15%），
  `compute_stub_lengths()` 对每个已接引脚取“本侧最长网名 + 引脚号占位 + 本体边缘”所需长度
  `2×(w + keep + dx)`（向上取 5 网格）再取器件最大值，基础 `STUB_LEN=35`。本设计：U1=100、J1=100、J3=95、
  C11=85、C10/C9/Y2/U2/U3=65、J2=60、C5/D1/R6=50、C8/Y1/SW1=45、R2/R3=40，其余 35
- 网名画在 stub 中点并向右生长，所以左侧引脚的 stub 必须 ≥ 2×（网名宽 + 引脚号占位），这是 v9 网名压引脚号的根因
- 相邻器件间距 `GAP_X=20` 定义为两侧 stub 尖端之间的净空（stub 更短、间距反而更大），不会看成一条线连过去；
  `ROW_GAP=8 / BLOCK_GAP=8 / BLOCK_PAD=8` 腾版面，6 区块仍在 A4 内且不压标题栏
- 区块标题带 `BLOCK_TITLE_H=32` + 基线 `BLOCK_TITLE_DY=13`：标题字顶离上框线 ~3，同时给伸出本体的首行位号留位置
- 单列排针（J2/J3）整列引脚位于符号左侧，stub 必须向左引出（旧逻辑误判成向右、穿进符号本体）
- 轻触开关：位号上移 26（避开顶排引脚号）、型号（`Name`）下移 40（避开下方 GND 网名）；LED 位号定位在符号右侧
- 属性 y 与渲染基线差 3.2：短本体器件（TVS/晶振/稳压）`Name` 下移到本体下沿以下 12.5（净空 ~3）；
  连接器/排针/MCU 的 `Name` 摆到位号右侧同一行（`NAME_BESIDE_CATEGORIES`），不再挂在本体下方压下一行位号
- 库符号引脚字号归一化 `normalize_symbol_fonts()`：系统库 CH340E 把 `Pin Name`/`Pin Number` 的 `fontSize`
  写成 9.72222（默认 8）、引脚号 y 还设成 `引脚 y + 1`（默认 `引脚 y - 0.915`），而引脚间距只有 10 →
  序号字顶越过上一根引脚线 2.47，看上去“引脚序号和引脚重叠”。写入落盘后对工程内嵌符号副本（`sch/*/*.esch2`）
  做两条归一化：字号 >8 钳到 8；引脚号坐标比引脚高的挪回 `引脚 y - 0.915`（居中）。不显示（`x:null`）的属性不动。
  单测 `test_symbol_pin_font_normalized` 覆盖。注意：该步必须在保存之后执行，执行后同一会话不要再 save
- 占位半高取引脚范围与 `bodyBBox` 较大者：CH340E 本体 ±32、引脚 ±20，只按引脚算会把行高估小 24，
  器件本体伸出区块边框（U1 本体 ±125 同理）；`_side_label_pad()` 对单列引脚全在一侧的排针（J2/J3）
  只在该侧加长留白，两根排针才能排进一行；switch 类别行高加 `SWITCH_EXTRA_H=16`，
  给下移 40 的型号（`TS-1187A-B-A-B`）在行间留出落点，不压下一行的网名

### ReAct 自纠正循环（v10.1，`react.py` + `svg_check.py`）

布局参数与符号几何、网名宽度的相互作用无法一次算对（stub 太短、标题贴框、本体出框、行高不够——
v9→v10 的每个问题都属于这一类）。写入链路现在是闭环：

1. **Act**：清页 → `write_project` 按当前布局参数重写 → 归一化符号字号；
2. **Observe**：`viewer_export.mjs` 导出 SVG → `svg_check.check_svg` 报 5 类违规
   （文字互压 / 网名压文字 / 网名压图形 / 黑字压图形 / 越出图框），全部按 Arial 真实字宽；
3. **Reason**：`plan_fixes` 按违规类型映射到参数的单向调整（加净空规则不收缩、越界只收缩，
   同方向两轮无改善即停，防震荡）；`set_layout_params()` 覆盖 `eda_writer` 的 16 个可调布局参数；
4. **再 Act**，最多 N 轮（CLI `--react N`），每轮参数/违规/动作记入 trace 落盘。

```bash
PYTHONPATH=src python -m wish_mcu_agent.eda_writer \
  --session <会话> --project <工程 UUID> --design-json reports/design.json \
  --react 4 --svg-out reports/react.svg --out write.json
```

- OFFLINE 会话查不了元件库：`place_components/write_project/refine` 接受符号几何缓存
  `devs`（ONLINE 会话查询一次即可复用），这也是每轮重写不重复查库的提速手段
- 检测器单跑：`PYTHONPATH=src python -m wish_mcu_agent.svg_check reports/v10-schematic.svg`
  （当前 v10：texts=361 / segments=667 / violations=0）


## 9. 测试案例

仓库须包含至少 3 个可运行测试案例。当前 3 个案例都有自动化测试或可复现命令：

| 案例 | 输入 | 运行 | 预期 | 实际 |
|---|---|---|---|---|
| case-01 正常需求 | STM32F103C8T6 最小系统板，USB-C 5V，60x40mm | `python tests/test_agent.py`（`test_valid_request` / `test_basic_vs_extended` / `test_web_schematic_html`） | 通过；30 器件 / 20 网络 / Web 原理图完整 | 通过 |
| case-02 异常需求 | 24V 供电 + 无线 + 电机驱动 + 主控随便选 | 同上（`test_invalid_request_blocked` / `test_40mhz_crystal_rejected`） | 拒绝生成，返回问题清单 | 通过 |
| case-03 改版 | 改板框 60x45mm、加安装孔 | 同上（`test_board_size_override`） | 需求字段更新，设计仍可生成 | 通过 |

测试案例的详细说明见 `tests/cases/` 下的 markdown。

## 10. 验收标准

| 验收项 | 标准 |
|---|---|
| 工程可编辑 | `.eprj3` 能在嘉立创 EDA 中打开和修改 |
| 保存可回读 | 保存后重新打开，关键器件和连接保留 |
| 规则可复现 | ERC/DRC、未布线网络和一致性检查有实际记录 |
| 异常可处理 | 缺需求或不支持的需求不会强行生成 |
| 改版可追溯 | 变更内容、影响范围和复验结果有记录 |
| 边界明确 | 未打样、未上电测试的项目主动标注 |

## 11. 模型接入

本项目属于 **AI Agent 赛道**，须接入大模型。第一版计划：

- 接入至少一家模型厂商
- 记录模型名称、版本、输入、输出、运行命令
- 同一版本作品验证不同厂商模型时，附兼容性对比

最终以实测记录为准，不虚构兼容性。

## 12. 已知限制

- 第一版只支持白名单 MCU 和有限板卡类型
- 不会自动保证电路电气正确
- 不会替代打样、焊接和上电测试
- 未执行或未确认的检查必须写入报告
- 嘉立创工艺参数和报价会变化，需以下单时官方页面为准

## 13. 开发记录

项目开发期间保留真实、连续的 Commit / PR 记录。提交作品时仓库必须公开。

## 14. 参赛信息

- 赛事：AI 驱动硬件开发工具生态热身赛
- 赛道：AI Agent 赛道
- 参赛话题：`#嘉立创EDA AI生态热身赛`
