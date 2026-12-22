# 扩展指南：在哪里接入新能力

目前没有扫描插件目录或通过 Python entry points 自动加载第三方驱动的机制。下面的“插件”指随源码审查、测试和打包的实现。不要把用户输入的模块名、脚本或路径当成扩展入口。

## 新增整机执行器

先读 [product.py](../../alece/product.py) 的 `adapter`、`proposal`、`build`、`result`，再读 [panel_native.py](../../alece/panel_native.py)。按调用顺序实现以下成员：

| 成员 | 最低契约 |
| --- | --- |
| `matches(hardware)` | 只接受确实支持的已选硬件。`adapter` 排除空选型和已退役型号后取首个匹配项，测试中应排除重叠匹配。 |
| `propose(text, plan, provider, spacing, hardware, prior)` | 返回功能规格 `spec`；`audio` 必须与选型的音频路径一致。 |
| `SCHEMA`、`validate(text, inputs)`、`layout(spec)` | 构建时从 `SCHEMA["properties"]` 提取输入，存在 `grid_rows` 时一并传入。重新验证的规格和重新计算的布局必须分别等于确认卡中的值。 |
| `bind_controller(panel, pins, assigned)` | 返回 `xy, pins`，用于构造原生图。不得替换查库得到的主控。 |
| `read_controller(panel, part, geometry, position, anchor)` | 从实际几何和位置恢复 USB 和 GPIO 信息，不能直接返回计划值。 |
| `firmware.generate(path, spec, actual)`、`firmware.inspect(dest, bindings)` | 根据回读结果生成绑定，再检查固件。回读失败时不能继续生成。 |

先在测试中临时替换 `product.ADAPTERS`，验证无匹配、退役型号、错误主控、布局变化、错误回读和 GPIO 冲突。再检查历史工程 `result` 的行为，确认不会把旧记录变成新授权。只有完整链路可验证后才考虑加入源码元组；新增选型不要求同时启用整机执行器。

## 新增命令行规格

以 `plan_bus` 为例：在领域模块定义带版本的记录、解析器和确定性提案函数；在 [cli.py](../../alece/cli.py) 接入命令，在 [workflow.py](../../alece/workflow.py) 同步实现预览、`approved` 重建、`build` 分派及 `review` 分支。检查新文件是否需要纳入 `evidence`。未知版本、修改后的提案和连接错误必须分别有拒绝测试。不能让新类型落到默认按键面板分支。

## 新增 EDA 步骤或模型协议

- **EDA**：在 `alece/eda/` 添加固定名称的 JS，在 `LCEDA.invoke` 白名单显式登记。客户端将数据序列化为 `const input`，依次拼接 `common.js` 和步骤文件。返回值必须是含有效 `identity` 的对象。脚本用独占创建写入运行目录，同目录不能重复使用同一步骤名。测试未授权步骤、无身份返回和不确定会话；核对安装包包含 JS。
- **模型**：沿 [providers.py](../../alece/providers.py) 的 `payload`、`post`、`decode` 和 `request` 检查协议差异。用模拟响应验证模型身份、截断和字段错误；保留调用方的领域解析与纠正次数限制。不要在协议层决定主控或直接触发 EDA。测试数据不得包含真实密钥。
