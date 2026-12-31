# Changelog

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
