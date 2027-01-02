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

## 三条铁律（不需要理解 EDA，也不需要推理）

1. **先跑 `python <skill-dir>/wish.py doctor`**，只看输出最后一行「下一步（照抄这条命令）」。
2. **任何失败只读「错误码」和「照抄这条命令修复」两行**，按错误码查下方决策表执行，**不要猜原因、不要改源码、不要翻 traceback**。
3. 生成完跑 `inspect` 验收；`--json` 输出的 stdout 是纯 JSON，可直接解析。

| 命令 | 什么时候用 | 是否需要客户端 |
|---|---|---|
| `python wish.py doctor` | 安装后第一次、任何报错后 | 是（自动预检） |
| `python wish.py validate "<需求>"` | 生成前确认需求过门禁、看功能块开关 | 否 |
| `python wish.py inspect <输出目录>` | 生成后离线核对器件/网络/图框 | 否 |

无参数运行 `wish.py` 等价于 `doctor`。`doctor` 会自动修两件小事（残留浏览器锁、失效的 CLI 检测器缓存）并记在「已自动处理」里，不用管。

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
| "装好了但用不了 / 报错了" | 跑 `doctor`，按它的「下一步」照抄；再查下方排障决策表 | 不猜、不改源码 |

## 排障决策表（错误码 → 固定动作）

失败输出统一是四行：`错误码` / `现象` / `照抄这条命令修复` / `修好后照抄这条命令重跑`。按错误码执行，**不需要判断**：

| 错误码 | 固定动作 |
|---|---|
| `EDA_CLIENT_NOT_FOUND` | 装客户端，或设 `EASYEDA_CLI_BIN` 指向 `lceda-pro.exe`，再跑 `doctor` |
| `EDA_CLIENT_NOT_RUNNING` | 启动客户端并保持窗口打开，再跑 `doctor` |
| `EDA_OPEN_FAILED` | 确认客户端已启动、路径无中文空格，再跑 `doctor` |
| `EDA_SESSION_FAILED` | 关掉客户端重新打开，跑 `doctor` 全绿后重跑生成 |
| `TEMPLATE_MISSING` | 仓库不完整，重新 `git clone` |
| `NODE_MISSING` | 装 Node.js 18+，`node --version` 确认 |
| `BROWSER_MISSING` | 装 Chrome 或 Edge |
| `VIEWER_MISSING` / `RULES_MISSING` | 仓库不完整，重新 `git clone` |
| `SVG_EXPORT_FAILED` | 跑 `doctor`，按 VIEWER / NODE / BROWSER 三行的 `fix` 处理 |
| `REQUIREMENT_REJECTED` | 跑 `validate "<需求>"`，按 issues 里的 code 改需求 |
| `REACT_NOT_CONVERGED` | 把 `--react` 调大（如 `--react 4`）重跑 |
| `DRC_FAILED` | 跑 `doctor` 确认客户端，再重跑生成 |
| `BAD_USAGE` | 跑 `--help` 或 `doctor` |
| `UNKNOWN` | 跑 `doctor`；仍失败把错误码与 `reports/delivery.json` 交给维护者 |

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
- 标题栏/图框可见，器件不压边框、不出图纸；
- `python wish.py inspect <输出目录>` 返回 `ok: true`、图框属性空值 0 个、位号数与 `delivery.json` 的 `design.components` 一致。

**给程序读的契约**：加 `--json` 时 stdout 是纯 JSON（进度日志自动关闭）；成功含 `ok: true` 与 `next_action`，失败含 `ok: false`、`code`、`what_happened`、`how_to_fix`、`next_action`。模型只需读 `next_action` 并照抄。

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
