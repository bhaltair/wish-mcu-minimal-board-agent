# 许愿式 MCU 最小系统板生成 Agent

装上这个 Skill，对你的 Agent 说一句话，直接拿到一份可编辑的嘉立创 EDA 原理图工程。

仓库：<https://github.com/bhaltair/wish-mcu-minimal-board-agent>

> 这是给 **Agent 安装的 Skill**，不是命令行工具，也不是 Python 库。Agent 读根目录 `SKILL.md` 决定怎么做；下面的命令只是手动复现用。

## 能做什么 / 不能做什么

| ✅ 能做 | ❌ 不做 |
|---|---|
| 一句话描述需求，生成 `STM32F103C8T6` 最小系统板原理图（默认 30 器件 / 20 网络，按需求增减） | 任意电路、白名单外器件 |
| 输出可编辑的嘉立创 EDA `.eprj3` 工程 | PCB 布局布线、Gerber、贴片坐标、BOM 导出 |
| ReAct 自纠正：自动检测并修正文字压线、网名重叠、器件出框 | 电气功能保证、打样/焊接/上电测试 |
| 官方 CLI 原生原理图 DRC + 每轮 SVG 可目视复核 | 高压、大电流、电机、射频、DDR、BGA、四层以上板 |

范围固定：18 类白名单器件、单颗 MCU、USB-C 5V 输入、3.3V 稳压、时钟/复位/启动配置、SWD、UART、双层板。

## 安装

### 1. 本机前置

| 依赖 | 用途 | 缺了会怎样 |
|---|---|---|
| 嘉立创 EDA 专业版客户端（已验证 4.1.148，需**保持启动**） | 官方 CLI、器件库、原生 DRC | 只能出设计稿，不能出 `.eprj3` |
| Python 3.10+ | 执行 Agent | 必需 |
| Node.js 18+ 与本机 Chrome/Edge | 离线查看器导出 SVG，供 ReAct 检测 | ReAct 无法工作 |
| 官方 [`easyeda-cli` skill](https://github.com/easyeda/easyeda-cli-skill)（推荐） | 跨平台 CLI 检测器 | 自动降级为 `EASYEDA_CLI_BIN` / PATH / 常见安装路径探测 |

### 2. 装 Skill

把仓库克隆到你的 Agent 的 skills 目录。WorkBuddy 示例：

```bash
git clone https://github.com/bhaltair/wish-mcu-minimal-board-agent.git \
  ~/.workbuddy/skills/wish-mcu-minimal-board-agent

# 推荐一并安装官方 CLI skill
git clone https://github.com/easyeda/easyeda-cli-skill.git \
  ~/.workbuddy/skills/easyeda-cli
```

其它 Agent 同理：克隆到它自己的 skills 目录，入口是仓库根目录的 `SKILL.md`。无需 `pip install`，无需构建。

### 3. 验证

```bash
python ~/.workbuddy/skills/wish-mcu-minimal-board-agent/wish.py doctor
```

期望「体检：全部通过」，最后一行「下一步（照抄这条命令）」给出可直接执行的生成命令。`doctor` 一次查完 Python、Node、浏览器、模板、几何缓存、规则文件与 EDA 客户端连接，并自动清理残留的浏览器锁和失效的检测器缓存。

## 使用

对你的 Agent 说（触发词："许愿生成原理图"、"生成 STM32 最小系统板"、"生成嘉立创 EDA 工程"）：

> 许愿生成原理图：生成一块 STM32F103C8T6 最小系统板，USB-C 5V 供电，3.3V 输出，8MHz 晶振，复位、SWD 调试口、UART 串口和电源指示灯，双层板 60x40mm，四角 M3 安装孔。

Agent 自动完成：需求解析 → 白名单/规则门禁 → 解压自带干净模板 → 官方 CLI 以 `offline` 模式打开工程 → 写器件与连线 → 导出 SVG 做五类图面检测 → 按违规调布局参数并重写，直到零违规 → 客户端原生 DRC → 落盘报告。

需求里的**显式否定会真正删掉功能块**（默认全开，Agent 不会替你脑补关闭）。下面是同一条基础需求加不同否定词后的设计稿统计：

| 需求里说 | 原理图变化 | 器件 / 网络 |
|---|---|---|
| 全都要（默认） | 完整最小系统板 | 30 / 20 |
| `不要串口` | 去掉 CH340E、串口排针与 USB 数据线，USB-C 仅作供电 | 28 / 16 |
| `不带指示灯` | 去掉电源 LED 与限流电阻 | 28 / 19 |
| `不要 32.768kHz 低速晶振` | 只去掉 LSE 及其负载电容 | 27 / 18 |
| `不要晶振` | 同时去掉 HSE 与 LSE | 24 / 16 |
| 串口、指示灯、晶振都不要 | 仅剩电源、主控、复位、SWD | 20 / 11 |

MCU 型号限白名单（当前只有 STM32F103C8T6）。板框尺寸、安装孔、层数、供电方式、晶振频率会被解析并写进需求确认单与规则门禁，但本版只交付原理图，这些属于 PCB 阶段参数，不影响输出。超出白名单或要求 PCB/生产文件时，Agent 会直接说明不支持，不会硬凑。

## 输出与验收

`<输出目录>` 下：

| 文件 | 内容 |
|---|---|
| `<目录名>.eprj3` | 可编辑嘉立创 EDA 工程，在客户端打开即可修改 |
| `reports/delivery.json` | 检测信息、每轮 ReAct trace（参数/违规/动作）、原生 DRC 结果 |
| `reports/react-r0.svg`、`react-r1.svg`… | 每轮导出的原理图 SVG，供目视复核 |

合格口径：最后一轮 `n_violations = 0` 且 `action = pass`；DRC 仅剩 2 组 `warn:CHECKFLOATPIN`（BOOT0 与 SWD 预期悬空），无 `OBJECTOUTSIDESHEET`；图框与标题栏可见，器件不出图纸。偶发 1 条 `warn:SHOWDANDLING` 是客户端悬空导线显示告警，非错误，重跑通常消失。

## 手动执行（不通过 Agent）

用仓库根目录的自举入口，不用 `pip install`、不用设 `PYTHONPATH`，任意工作目录都能调用：

```bash
python <skill-dir>/wish.py \
  "生成一块 STM32F103C8T6 最小系统板，USB-C 5V 供电，双层板，板框 60x40mm，四角 M3 安装孔，需要 SWD 和串口" \
  --eprj3 out/board --react 2
```

Windows 可用 `wish.cmd`，macOS/Linux 可用 `wish.sh`，参数一致。

- `--react N`：自纠正最大轮数，默认 2。
- `--devs-cache FILE`：符号几何缓存，默认 `resources/devs.json`（补齐客户端本地库缺失的 LCSC 编号）。
- `--json`：stdout 为纯 JSON（自动关闭进度日志），含 `ok` 与 `next_action`，可直接被程序解析。

三个自检命令，**装完和报错时都先跑 `doctor`**：

```bash
python wish.py doctor              # 一键体检 + 给出下一步命令
python wish.py validate "<需求>"   # 只跑门禁，不碰客户端，看功能块开关
python wish.py inspect out/board   # 离线核对位号、网络、图框属性
```

失败不会抛英文 traceback，而是输出「错误码 / 现象 / 照抄这条命令修复 / 修好后照抄这条命令重跑」四行；错误码到固定动作的映射表在 `SKILL.md`。加 `--json` 时同样结构化为 `code` / `what_happened` / `how_to_fix` / `next_action`。

不想开客户端、只看设计稿：

```bash
python <skill-dir>/wish.py "<需求>" \
  --html reports/schematic-preview.html --design-json reports/design.json
```

产出 `design.json`（器件 + 网表，唯一事实来源）、自包含 Web 原理图 HTML，以及中文 Markdown 报告。

## 常见问题

| 现象 | 处理 |
|---|---|
| 任何报错 | 先跑 `wish.py doctor`，只读「下一步」照抄；再按 `SKILL.md` 的错误码决策表执行，不需要判断原因。 |
| 工程一直 `notLoaded` / `project not loaded` | 客户端没启动，或误用 ONLINE。本 Skill 强制 `--mode offline`（4.1.148 的 ONLINE 无法装载本地 `.eprj3`）。 |
| 找不到 `lceda-pro` | 装官方 `easyeda-cli` skill，或把 `lceda-pro` 加入 PATH 后重跑 `doctor`。CLI 不在 PATH 时设 `EASYEDA_CLI_BIN` 指向可执行文件；官方 skill 装在非默认目录时设 `EASYEDA_CLI_SKILL_DIR`。 |
| SVG 导不出 / ReAct 报错 | 检查 Node.js ≥18 与本机 Chrome/Edge 是否可用。 |
| 想重跑同一个输出目录 | 直接重跑同名命令；会复用已有 `.eprj3`，清掉所有有位号的旧器件后重写，图框/标题栏保留。换个更小的需求也不会残留旧器件。 |
| 会话残留 | 只关闭本 Agent 自建的会话；不要动 `origin:user` 的会话。 |
| `format validate` 报历史错误 | 模板历史遗留，不影响工程装载与 DRC，可忽略。 |

## 边界与限制

- 只有原理图。PCB、Gerber、贴片坐标、BOM 导出均未实现。
- 不自动保证电路电气正确，不替代打样、焊接和上电测试；未执行的检查不会声称通过。
- 白名单与核心结构固定，仅串口/指示灯/HSE/LSE 四个功能块可增减，不支持任意改版；`resources/devs.json` 需随仓库保留。
- headless 下 `sch_Document.save()` 可能返回 `true` 但未真正落盘，对落盘敏感的操作必须回读磁盘核验。
- 丝印可读性、分区习惯、EMC、生产公差需工程师最终签核。

## 开发者文档

- `SKILL.md` — Agent 入口、标准流程、已验证 vs 必须复核项
- `CHANGELOG.md` — 实现细节、踩坑记录与实测数据
- `docs/`、`rules/` — 设计基线、白名单与工艺/原理图/PCB 规则
- `tests/test_agent.py` — 单元测试

许可：MIT（见 `LICENSE`）；内嵌官方离线查看器的第三方声明见 `NOTICE`。

参赛：AI 驱动硬件开发工具生态热身赛 · AI Agent 赛道 · `#嘉立创EDA AI生态热身赛`
