# 版本记录

下载包以标签为准，`main` 不是已发布版本。

## [尚未发布](https://github.com/4prilrain/ALECE/compare/dev17.5...main)

- **升级注意**：当前源码不再内置历史工程。保留旧工程副本，先按[天线布局说明](docs/layout-review.md)复核旧 ESP32 设计，不要直接打样。
- **选型变化**：已移除 Pico H 整机执行路径。缺少执行器时保留选型，不再替换主控来生成工程；历史工程仍可[复核](docs/interaction.md)。
- 新增首次启动引导、环境诊断、可编辑器件偏好和可关闭的第三方资料。结构化方案支持控制思考模式。
- 修复窗口拖动和任务栏标识问题；修订需求时不再把已放弃的硬件当作新方案依据。
- 增加离线故障复现、浏览器回归和 Windows 构建检查。装配与制造资料检查不能替代实板测试。

## [dev17.5](https://github.com/4prilrain/ALECE/releases/tag/dev17.5) · 2026-12-17

新增自定义工作模式，更新阻焊绿工作台。发行包保留六个示例；校验值见发行页。

## [dev17.4.3](https://github.com/4prilrain/ALECE/releases/tag/dev17.4.3) · 2026-12-16

首个可运行的公开预览版。
