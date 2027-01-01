# 开发入门

在仓库根目录用 Python 3.11 或更高版本运行。以下 PowerShell 示例只用源码和标准库，不需要模型密钥、桌面窗口或嘉立创会话。

```powershell
python --version
python -B -X utf8 -m unittest tests.test_console tests.test_product
$out = Join-Path ([IO.Path]::GetTempPath()) ('alece-' + [guid]::NewGuid())
python -B -X utf8 -m alece plan-bus examples/i2c.json --out $out
Get-Content -Encoding utf8 "$out/request.json", "$out/proposal.json"
```

预期看到 `i2c.fanout/1` 请求和对应的设计提案。对照 [输入样例](../../examples/i2c.json) 检查端口与网络。这里停下，不执行输出中的 `build` 命令。再次预览需换新目录。

## 核对选型与按需代理

以下命令分别检查选型与接线规则、复算已公开的 DeepSeek 和只读查库记录。均不产生模型请求。

```powershell
python -B -X utf8 -m unittest tests.test_part_selection tests.test_specialists
python -B -X utf8 docs/validation/2027-01-01/verify.py
```

要重新采样，请先查阅[真实测试步骤和计费范围](../validation/2027-01-01/README.md)。在线测试要求显式传入 `--live`，只使用公开案例和全新输出目录。不要提交原始运行目录。

## 第一个调试练习

在 [fanout.py](../../alece/fanout.py) 的 `Fanout.parse` 和 `propose_fanout` 设置断点，跟踪输入如何变成设计。然后读 [test_console.py](../../tests/test_console.py) 的 `test_changed_proposal_is_not_executable` 和 `test_one_fault_same_counts`：前者检查提案变更，后者说明数量相同仍可能接错。工作台的模拟选型与停机条件见 [test_product.py](../../tests/test_product.py)。这些测试不证明真实设备或在线模型可用。

## 何时需要额外依赖

在独立虚拟环境中执行 `python -m pip install -e .` 安装命令行入口和平台依赖；Windows 桌面依赖由 [pyproject.toml](../../pyproject.toml) 声明。需要 Gerbonara 和串口支持时改用 `python -m pip install -e ".[delivery]"`。安装 Python 包不会安装嘉立创 EDA。

接入本机工具前运行 `python -X utf8 -m alece health`。真实写入前按 [CLI 指南](../cli.md) 核对预览、目录和授权；打包见[构建说明](../build.md)。继续阅读[接口](../architecture/interfaces.md)和[扩展指南](extensions.md)。
