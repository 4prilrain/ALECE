# PCB 图纸与工艺核对

在输入区点 **首板核对**。已打开 PCB 时可直接检查当前版本；也可选一份嘉立创专业版 `.epcb2`，不依赖模型或 EDA 进程。不要选择项目索引 `.eprj3`。所有导入内容仅交给本机工作台处理，不执行板文件脚本，不回写工程。页面支持保存带输入、规则和板数据摘要的逐项 JSON 报告。

**试用：** 选 `mixed-board.json`，展开“添加器件图纸或自定义工艺”，选 `mixed-rules.json`，不要勾双层候选。该合成六层 FPC 用于测试同一封装同时含两种孔径、槽孔、非金属化孔和贴片焊盘，不是实际厂商能力。把 A 脚孔径从 1.00 改成 1.01，成品上限从 1.05 增至 1.06 mm，核对应定位到 X101.A。请勿用示例参数加工。

## 数据协议

- 直接读入单板文本 `.epcb2`（已实测 LCEDA Pro 4.1.128）、ALECE 的 `observe.json`，或自定义 `alece.pcb/1`；板文件最大 12 MB，规则 512 KB。新工程优先复用同版 CLI 回读，无须重启编辑器。旧版工程缺少完整测量时才选同版唯一板文件。新回读校验失败不切换文件；层与孔信息相互矛盾时标为待核对。单独导入旧回读时只检查已有信息。其他 EDA 只需转换为示例中的毫米结构，不必声明项目用途。原生解析器依据本地实存格式实现，不是对所有历史版本的兼容承诺。
- 毫米制 `components` 中位号不可重复。`pads[].id` 是字符串；`xy` 为板级坐标，`size` 是封装局部宽高。`pth/npth` 配 `hole`，`slot/npth_slot` 配 `slot`（短轴、长轴），`smd` 不带孔，缺失几何用 `unknown`。圆孔仅在 `centered: true` 且有外形尺寸时计算同心焊环。`tracks` 是直线宽度列表，`vias` 是普通通孔过孔的孔径与外径对，`mounts` 是圆形独立非金属化孔径列表。没有数据时省略字段，确认没有对象才填空数组。
- 自定义 `drawings` 按 `code` + `mpn` 双键匹配，可加 `package`。每份须写明 `source`。`pads` 的键为脚号，`*` 为默认；区间包含两端。`pin_max` 取矩形引脚两边最大值，取对角线与最小孔径比较。`pitch` 用于单排所有相邻节距，阵列请用 `pairs` 指定两点距离。不得覆盖已有图纸。程序不自动从 PDF 生成可信尺寸或验证外部规则真实性。
- `process` 要求来源、层数、板材、板厚和外层铜厚同时匹配。`pth_delta`、`npth_delta`、`slot_delta`、`npth_slot_delta` 是不同的带符号偏差区间，不能借用。仅完整落入推荐区间才算尺寸满足。原生文件未明确的工艺参数可以在规则根部另加 `assume` 显式补充 `material`、`thickness`、`outer_oz`；不得覆盖已有数据或猜层数。双层候选取自前版工艺筛查，仅在选中时启用。
- `blocked` 表示发现冲突，`pending` 表示缺依据，`checked` 只表示这份规则覆盖的局部尺寸已核对。每类最多显示和保存 150 条明细，总数独立统计。工艺、图纸或几何不全时，未核对项不能当作成功。大型板超过 1000 个圆形插件孔时不计算全部两两间距，超过 256 脚建议明确指定脚对。底面镜像、特殊焊盘、盲埋孔和铜皮轮廓等需额外复核。**不是**全板 DFM、SI/PI、热、电气、配合件、供应链或板厂审核。原操作板的控制板接线、STEP 插拔仿真不外推到其他板。

```powershell
python -X utf8 -m alece.pcb_review PCB1.epcb2 --out review.json
python -X utf8 -m alece.pcb_review docs/pcb-rules/mixed-board.json --rules docs/pcb-rules/mixed-rules.json
```

输出文件独占创建；退出码 0 局部尺寸符合，1 输入错误，2 存在冲突，3 需要补证。`--jlc-2l` 显式选择双层候选。所有报告保留 `factory_reviewed=false` 和 `production_ready=false`。
