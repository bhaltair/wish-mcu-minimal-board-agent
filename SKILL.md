---
name: wish-mcu-minimal-board-agent
description: >-
  许愿式 MCU 最小系统板生成 Agent。用一句话描述需求，在白名单、工艺和检查规则约束下，
  驱动嘉立创 EDA 专业版官方 CLI 生成可编辑的 .eprj3 原理图工程，并通过 ReAct 自纠正
  循环（SVG 五类图面检测 + 客户端原生 DRC）自动修正布局。触发词："许愿生成原理图"、
  "生成 STM32 最小系统板"、"MCU 最小系统板"、"生成嘉立创 EDA 工程"、
  "wish mcu"、"画一块最小系统板"。范围是白名单内的 STM32F103C8T6 最小系统板原理图；
  不做任意电路、功率/射频/BGA 电路，也不生成 PCB 与生产文件。
---

# 许愿式 MCU 最小系统板生成 Agent

**先给结论，再给证据。** 所有参数、器件数、违规数、DRC 结果必须从实际输出和磁盘文件核实，不得编造；未执行的检查如实标明。

## 前置依赖

| 依赖 | 用途 | 缺失时 |
|---|---|---|
| 嘉立创 EDA 专业版客户端（已验证 4.1.148） | 官方 CLI、器件库、原生 DRC | 只能生成设计稿与 Web 原理图，不能出 `.eprj3` |
| 官方 `easyeda-cli` skill（推荐） | 跨平台检测器 `detect-easyeda-cli.*` | 自动降级为 `EASYEDA_CLI_BIN` / PATH / 常见安装路径探测；skill 装在非默认目录时设 `EASYEDA_CLI_SKILL_DIR` |
| Python 3.10+、Node.js | 执行 Agent 与离线查看器 SVG 导出 | 必需 |

本地 `.eprj3` 工程一律用 `--mode offline` 打开：4.1.148 的 ONLINE 模式把路径塞进在线服务页 URL hash 导入，本地工程恒 `notLoaded`；offline / half_offline 均可正常装载、查库与取符号几何。

## 按意图路由

| 用户意图 | 怎么做 | 边界 |
|---|---|---|
| "一句话生成最小系统板原理图 / 出 EDA 工程" | 走下方「标准生成流程」 | 仅白名单器件与已定义功能块 |
| "只看设计稿 / 先不改 EDA 工程" | `python wish.py "<需求>" --html out.html --design-json design.json` | 零 EDA 依赖 |
| "需求超出白名单 / 要 PCB / 要 Gerber" | 如实说明不支持，并给出可支持范围 | 不硬凑、不编造 |

## 标准生成流程

用仓库根目录的自举入口 `wish.py`（自带 `src/` 路径，不用 `pip install`、不用设 `PYTHONPATH`，任意 cwd 可调用）：

```bash
python <skill-dir>/wish.py \
  "生成一块 STM32F103C8T6 最小系统板，USB-C 5V 供电，双层板，板框 60x40mm，四角 M3 安装孔，需要 SWD 和串口" \
  --eprj3 <输出目录> --react 2
```

Windows 可用 `wish.cmd`，macOS/Linux 可用 `wish.sh`，参数一致。

单次调用内部完成：

1. **规则门禁**：需求解析 → 白名单选型 → `BoardDesign`（器件 + 网表，唯一事实来源）；不通过则直接报错，不写工程。
2. **建工程**：从 `templates/blank-e2e.zip` 解压干净模板（标准 A4 图框、已补齐图框属性、内嵌 18 个白名单器件的符号/封装/设备文档，无种子器件）。
3. **官方 CLI 会话**：检测器 → `open --mode offline` → 轮询 `waitForReady` + 页树 → `openDocument(page.uuid)` 取 `tabId` → `waitForDocumentReady(tabId)` → `activateDocument(tabId)`。
4. **Act**：写器件/连线/区块 → 保存 → 归一化 CH340E 式库符号字号与引脚号位置。
5. **Observe → Reason → Act（ReAct）**：离线查看器导出 SVG → `svg_check` 五类检测（文字压文字、网名压文字、网名压图形、文字压图形、出框）→ 按违规类型调布局参数 → 清页重写，直到零违规或达到轮数上限。每轮参数、违规、动作记入 `reports/delivery.json`。
6. **客户端原生 DRC**：`sch_Drc.check(true, false, true)`。
7. **回收**：只关闭本 Agent 创建的会话（`--destroy`），绝不关 `origin:user` 的会话。

**需求里的显式否定会真正删掉功能块**（四个开关默认全开，不要替用户脑补关闭）：

| 说法 | 原理图变化 |
|---|---|
| `不要串口` / `无需 CH340E` | 去掉 U3、J3、USB_DP/USB_DN、USART1_TX/RX；USB-C 仅作供电 |
| `不带指示灯` | 去掉 D2、R6、LED_A |
| `不要晶振` | 同时去掉 HSE(Y1/C8/C9) 与 LSE(Y2/C10/C11) |
| `不要 32.768kHz 低速晶振` | 只去掉 LSE |

板框尺寸、安装孔、层数、供电方式、晶振频率只进需求确认单与规则门禁，不影响原理图（属 PCB 阶段参数）。

## 交付物与验收

| 文件 | 内容 |
|---|---|
| `<输出目录>/<name>.eprj3` | 可编辑嘉立创 EDA 工程（30 器件 / 20 网络） |
| `<输出目录>/reports/delivery.json` | 检测信息、每轮 ReAct trace（参数/违规/动作）、原生 DRC 结果 |
| `<输出目录>/reports/react-r0.svg`、`react-r1.svg`… | 每轮导出的 SVG，供目视复核 |

**验收口径**（以实际输出为准）：

- ReAct `round 0`（或最后一轮）`n_violations = 0`、`action = pass`；
- 原生 DRC 只剩 `warn:CHECKFLOATPIN` 2 组（STM32 BOOT0 与 SWD 预期悬空），无 `OBJECTOUTSIDESHEET`；偶发 1 条 `warn:SHOWDANDLING` 是悬空导线显示告警，非错误；
- 标题栏/图框可见，器件不压边框、不出图纸。

## 本地已验证 vs 客户端必须复核

| 本 Skill 已自动验证 | 仍需人工/客户端复核 |
|---|---|
| 白名单选型、规则门禁、网表与器件数 | 实际电气功能与参考设计一致性 |
| SVG 五类图面碰撞与出框（ReAct 闭环） | 丝印可读性、人工审美与分区习惯 |
| 客户端原生原理图 DRC（悬空引脚/出框） | PCB 布局布线、回流路径、EMC、生产公差 |
| 图框/标题栏渲染与属性完整性 | 打样与贴片前由工程师最终签核 |

## 已知限制

- 仅支持白名单内 18 个器件、已定义的 STM32F103C8T6 最小系统板结构；不支持任意电路改版。
- `resources/devs.json` 补齐客户端本地库缺失的 4 个 LCSC 编号（F1/D1/Y1/J2/J3）；换环境时随仓库保留。
- 仅生成原理图；PCB、BOM 导出、Gerber 与贴片坐标尚未实现。
- headless 下 `sch_Document.save()` 可能返回 `true` 但未真正落盘；对落盘敏感的操作必须回读磁盘核验。
