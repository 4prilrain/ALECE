# Windows 预览版发布

[工作流](../.github/workflows/release.yml) 只接受手动触发，默认仅构建。它复用
[Windows 构建器](../tools/build_windows.py)，不另写打包规则，不创建标签，不公开发布。
**dev17.5 是历史发行版**，当前源码虽仍带这个版本号，也不能覆盖旧标签或附件。

## 版本与前置检查

以 `pyproject.toml` 的 `M.N.dev0` 为准。新预览先递增 N（或升级 M），同一变更同步以下字段：

| 文件 | 预期值 |
| --- | --- |
| `tools/build_windows.py` | `NAME = "ALECE-devM.N-windows-x64"` |
| `tools/windows-version.txt` | `filevers` 和 `prodvers` 均为 `(M,N,0,0)`；FileVersion 为 `M.N.0.0`，ProductVersion 为 `devM.N`，FileDescription 为 `ALECE devM.N` |
| `tools/quickstart.txt` | 首行以 `ALECE M.N ·` 开头 |
| `alece/desk/desk.js` | 版本标识 `DEV M.N` |

标签必须为 `devM.N`，不加 v、不补零。其他版本格式须先扩展检查和测试。
历史下载链接和 CI 夹具不随版本批量替换。确认 [CI](../.github/workflows/ci.yml)
在候选提交上通过（包括 Chrome 回归），核对所有依赖源码已跟踪，在干净检出中复跑。
升级打包依赖时同步 CI、发布工作流、检查脚本、测试、[构建指南](build.md)和[第三方清单](../THIRD_PARTY_NOTICES.md)。

## 本地演练（不访问 GitHub Releases）

Windows x64、Python 3.12，使用新的虚拟环境和空的 `dist`。示例标签仅用于当前源码的本地校验。
逐条执行，任一步非零即停止：

```powershell
$env:PYTHONUTF8 = '1'
$tag = 'dev17.5'
python tools/release.py check $tag
python tools/check_public.py
python tools/easyeda_index.py
python -m unittest discover -s tests -t .
python ALECE.pyw --check
py -3.12 -m venv .venv
$p = '.\.venv\Scripts\python.exe'
& $p -m pip install pyinstaller==6.22.3 pywebview==6.2.1
& $p -m pip install --no-deps gerbonara==1.6.3
& $p tools/build_windows.py
& $p tools/release.py stage $tag
```

构建器在含中文和空格的临时路径解压并运行 `ALECE.exe --check`，通过后才写 ZIP。
`stage` 核对目录与文件白名单、许可、非空、CRC、EXE 文件头和 BUILD 名称。
必须紧接构建在同一个隔离环境执行，不要拿旧包配新环境。已有 ZIP 或暂存目录不会被覆盖；
失败后检查日志，另用干净目录重试。自检不代表真实 EDA、付费模型或实板验证。

`dist/release/` 仅有原 ZIP、`*.cdx.json`、`THIRD_PARTY_NOTICES.md` 和 `SHA256SUMS.txt`。
CycloneDX 1.5 JSON 记录 ZIP 摘要、Python、OpenSSL、索引修订和构建环境所有 Python 发行包，
包括构建工具，不是 EXE 内逐文件清单。人工复核实际打包的 DLL、桥接组件和许可，缺少声明时停止发布。
校验文件覆盖其余三项，不含自身；不保证跨构建逐字节一致，也不是签名。
在下载目录执行 `sha256sum --strict --check SHA256SUMS.txt`，或用 PowerShell
`Get-FileHash -Algorithm SHA256 .\*.zip, .\*.json, .\THIRD_PARTY_NOTICES.md` 逐项比对。

## 从已审核标签生成草稿

1. 确认工作流已进入默认分支，受保护的新标签已指向审核过的提交，且不存在同名发行版或草稿。
2. 使用有权限的 GitHub CLI，设置 `$tag` 为新标签，执行 `gh workflow run release.yml --ref $tag -f draft=false`。下载 `windows-preview` 工作流产物（保留 7 天），解开外层包，验证摘要和内容。
3. 确认后以 `-f draft=true` 再运行。该次会重新构建；只有独立草稿任务有 `contents: write`，它复核传输摘要和标签提交，使用 `--verify-tag --draft --prerelease`。不自动发布。
4. 重新下载草稿四个附件，以本次摘要验收，核对源码标签、许可和变更说明，补充已知限制。由维护者另行决定是否公开。失败或附件不全时保留草稿排查，不直接覆盖；需要改代码时使用新版本和新标签。
