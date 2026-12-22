# 兼容性与环境要求

按要完成的任务准备环境。能运行离线示例，并不意味着已经具备绘图条件。

| 任务 | 需要准备 | 如何确认 |
| --- | --- | --- |
| 源码离线试算 | Python ≥ 3.11，完整源码和示例 | 运行[首页试算](index.md)，检查 50 mA 余量 |
| Windows 工作台 | 可写目录；原生窗口用 pywebview 6.2.1 和 Edge WebView2 | `python ALECE.pyw`；源码环境未安装 webview 时会尝试默认浏览器 |
| 首板核对 | 嘉立创专业版 `.epcb2` 文件 | 选择板文件，查看已匹配和待核对的尺寸；不需要启动 EDA |
| 新板设计与绘制 | 模型服务、已登录且带 CLI 的嘉立创 EDA 专业版 | 先运行 `python -X utf8 -m alece health`，再分别测试模型和实际会话 |
| 已生成工程编辑 | 完整 `project` 目录及专业版客户端 | 打开副本里的 `.eprj3`，确认图纸与 PCB 都在 |

当前桌面流程以 Windows 为目标。源码的 Python 版本要求不等于对其他操作系统、任意 EDA 版本或标准版工程格式的兼容承诺。Windows 便携包不需要另装 Python；请按对应版本说明使用。

## 选择模型接口

- **Chat Completions 或 Responses**：选择服务实际提供的协议。模型名称填服务返回的 ID，不填界面昵称。
- **本地模型 · 结构化输出**：先启动支持 JSON Schema 和思考开关的服务，再填回环地址。未启用鉴权才可留空密钥。普通 Chat 连接不会自动转换为这种格式。

连接测试后再用一个简短需求验证方案能否完整返回。详见[接入模型](preview.md#接入模型)。

## 可选工具

源码环境在虚拟环境中运行 `python -m pip install .` 可安装项目及 Windows 桌面依赖。需要制造层读取或串口诊断时改用 `python -m pip install ".[delivery]"`，分别包含 Gerbonara 和 pySerial。FreeCAD、Blender、ngspice 是独立程序，按机械检查、渲染或高级分析需要准备。离线试算不需要这些工具。
