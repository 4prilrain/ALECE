# 选型与按需代理改动清单

[实测结论与限制](README.md) · [器件资料](../../preferred-parts.md) · [使用说明](../../preview.md) · [复算脚本](verify.py)

基线为 `4ebfc50`。此次保留一个主流程、一个最终接线底稿和既有绘图授权。独立选型可在没有整机需求时运行。专业、超能模式按任务内容和剩余请求数调用线束或引脚专员，复核与生成分开。程序从实接重新检查，不把模型判断作为工程签核。

## 改动文件

同一行的文件均相对于第一列目录。

| 目录 | 文件 | 作用 |
|---|---|---|
| `alece/` | `part_selection.py`、`selection_catalog.py`、`part_evidence.py`、`trusted_parts.py` | 选型、准入与复核，六项补充资料，原厂脚表、编号与封装绑定 |
| `alece/` | `component_preferences.py`、`design_preference.py`、`settings.py` | 采纳摘要、跨重启复用和后续选型偏好 |
| `alece/` | `providers.py`、`workbench.py`、`hardware_design.py`、`product.py` | 模式预算、请求计量、传输副本处理、独立选型入口、整机架构复用 |
| `alece/` | `architecture.py`、`synthesis.py`、`wiring_requirements.py`、`acceptance.py` | 无源独立按键板分流、复杂脚序提取、逐键偏置与组合检查 |
| `alece/` | `pin_specialist.py`、`system_design.py`、`button_events.py`、`model_review.py`、`indicator_repair.py` | 引脚分配、逐脚表、动作试算、启动条件与指示灯支路复核 |
| `alece/desk/` | `desk.css`、`desk.js`、`settings.js`、`modes.js`、`projects.js` | 独立选型与扩库、来源及拒绝说明、请求次数、建议与实接对照 |
| `tests/` | `test_part_selection.py`、`test_specialists.py`、`test_system_outputs.py` | 独立的软件回归与物理反例 |
| `tests/` | `check_agents_live.py`、`check_selection_live.py`、`check_selection_live.cjs`、`fixtures/selection_scenarios.json` | 显式启用的真实 DeepSeek 试验和 Chrome 选型流程 |
| 仓库根目录 | `README.md`、`README.en.md`、`CHANGELOG.md`、`PRIVACY.md` | 中英文入口、变更说明和数据边界 |
| `docs/` | `development/README.md`、`preferred-parts.md`、`preview.md`、`system-design.md`、`validation/README.md` | 开发验证、准入标准、用户流程、编排与验证索引 |

本次新增的 `docs/validation/2027-01-01/` 包含下列文件。

| 记录 | 文件 |
|---|---|
| 结论、清单与复算 | `README.md`、`changes.md`、`verify.py`、`SHA256SUMS` |
| 改造与复测 | `calls.csv`、`lookups.csv`、`harness.csv`、`boards.csv`、`bindings.csv`、`edits.csv`、`rechecks.csv` |
| 选型与复用 | `evidence.csv`、`selection.csv`、`reuse.csv`、`architecture.csv`、`chrome.csv`、`selection.png`、`reuse.png` |
| `baseline/` 基线与对照 | `calls.csv`、`contracts.csv`、`designs.csv`、`lookups.csv`、`prompts.csv`、`revisions.csv`、`signals.csv`、`wiring.csv`、`history.json`、`totals.json`、`wiring-scores.json` |

## 2027-01-01 本地验证

| 范围 | 实际结果 |
|---|---|
| 真实模型与 EDA | 共 459 条完整 DeepSeek 回执，另一次选型丢失计量，见[计量说明](README.md)。63 个全新临时空工程会话，269 行查库，逐批核对操作和关闭状态。 |
| 真实底稿重新检查 | 50 份按键图重建实体对应关系。10 份完整流程底稿及 1 份失败后单独复核的底稿通过本地复编。两次原始整机停止均保留。 |
| 工作台实测 | 三轮 Chrome 独立选型、采纳、应用、重载、复用及取消恢复默认。另在无网络的 Chrome 页面用工作台渲染函数读取真实批次 04、05 结果，核对每次请求数、各六项引脚和拒绝状态。 |
| Python 3.12.10 | 标准环境发现 1,312 项，1,296 项通过，16 项因可选几何依赖跳过。在已安装 Gerbonara 1.6.3 的环境重跑，1,312 项全部通过。 |
| 代码和桌面 | Ruff 0.17.7 检查与格式、mypy 1.18.2 的 CI 指定三文件、器件索引、文档链接工具单测、工作台自检和 Node 脚本检查均通过。 |
| 既有界面回归 | Chrome 的 preferences、modes、parts、guidance、interface、io、measurement、welcome、workbench 共九组通过。这里使用项目原有的模拟传输，结果只计入软件回归。 |
| 暂存区检查 | 913 个 Git 文件通过公开内容检查。50 份文档的本地链接无断链，差异无空白错误。核对 70 个改动文件和 28 个文件摘要，另查 23 份 CSV 与 JSON 的脱敏情况。 |
| 公开资料 | 复算脚本核对文件集合和摘要、用量、分组与预算、采购记录、线束拓扑、入库与复用、整机状态及复核修订。公开表无法代替本机原生记录。 |

GitHub 的[首个实现提交检查](https://github.com/4prilrain/ALECE/actions/runs/53119509423)覆盖 Windows Python 3.11、3.12、Chrome 与 Windows ZIP 构建解压自检，三项均通过。此后补充的[耗时分解](README.md#等待时间花在哪里)和复算依据使用同一批原始回执，没有追加模型请求。

## 审查范围与剩余风险

- 用户提出应用场景、同意分工并授权 DeepSeek 与临时空工程查库。Codex 负责设计、编码、资料核对、运行验证和整理文档。DeepSeek 参与在线生成与独立上下文复核。尚无人类硬件工程师签核。
- 人工复核时，建议先对照完整订货号、商城号、手册版本、封装及裸焊盘，再从实际开关、LED 极性与 USB 两侧触点追至主控，检查每项原话是否兑现。对被拒案例，请连同初稿和停止原因一起审查。
- 新型号的采购及应用证据须独立维护。表外器件即使查到，也可能因缺证暂缓。库存为当日采样。相同条件复用不会刷新库存。已采纳的型号仍要在具体设计中重新查库复核。
- 仅测 DeepSeek Flash。相同模型多次请求可能重复错误。语义检查覆盖有限，数据包含调试、重复采样和针对已知问题的修正，不能外推总体成功率或提速幅度。
- 本次没有操作用户工程、执行超能自动绘图、绘板、板级重开、ERC、DRC、制造、固件烧录或实板测试。所有整机底稿仍不可下单。
