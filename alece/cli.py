"""中文命令行。自然语言设计需要明确指定模型；已有工程可独立复核。"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import benchmark, health, host, investigation, station
from .assembly import assemble, audit_assembly
from .dialog import ask, compare
from .eda.client import write
from .eda.npth import verify_drills
from .providers import TARGETS
from .repair import audit_repair, repair
from .replay import replay
from .workflow import audit, build, plan_bus, plan_core, read


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="alece", description="ALECE · 控制台与环境站硬件模块"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    bundle = commands.add_parser(
        "check-pcb-package", help="离线核对 PCB 资料包和原始回执，不解压或启动 EDA"
    )
    bundle.add_argument("archive", type=Path)
    bundle.add_argument(
        "--sha256", required=True, help="从原工作台取得的整包 SHA-256 摘要"
    )
    bundle.add_argument(
        "--reopen-record",
        type=Path,
        help="同时离线复查已保存的独立重开目录，不启动 EDA",
    )
    native = commands.add_parser(
        "check-pcb-format",
        help="核对资料包，用嘉立创 EDA CLI 严格检查原生文档，不打开编辑器或改写原件",
    )
    native.add_argument("archive", type=Path)
    native.add_argument("--sha256", required=True, help="从原工作台取得的整包 SHA-256")
    native.add_argument("--out", dest="root", type=Path, required=True)
    revisions = commands.add_parser(
        "compare-pcb-packages",
        help="离线比较两份 PCB 的板框、物料、逐脚连接、位置、走线和过孔",
    )
    revisions.add_argument("before", type=Path, help="前一份 PCB 资料包")
    revisions.add_argument("after", type=Path, help="后一份 PCB 资料包")
    revisions.add_argument(
        "--before-sha256", required=True, help="前一份独立回执的 SHA-256"
    )
    revisions.add_argument(
        "--after-sha256", required=True, help="后一份独立回执的 SHA-256"
    )
    revisions.add_argument(
        "--out", dest="root", type=Path, required=True, help="全新的本机对照目录"
    )
    copy_pcb = commands.add_parser(
        "copy-pcb-project",
        help="离线核对可信资料包，在全新目录创建可编辑的嘉立创 EDA 工程副本",
    )
    copy_pcb.add_argument("archive", type=Path)
    copy_pcb.add_argument("--sha256", required=True, help="独立取得的整包 SHA-256")
    copy_pcb.add_argument("--out", dest="root", type=Path, required=True)
    reopen = commands.add_parser(
        "reopen-pcb-package",
        help="核对可信 PCB 资料包，用嘉立创 EDA 在全新目录重开原生工程副本",
    )
    reopen.add_argument("archive", type=Path)
    reopen.add_argument(
        "--sha256", required=True, help="原工作台提供的独立 SHA-256 回执"
    )
    reopen.add_argument(
        "--out", dest="root", type=Path, required=True, help="尚不存在的本机私有目录"
    )
    lookup = commands.add_parser(
        "knowledge", help="离线查询官方与可选第三方资料，不访问模型或 EDA"
    )
    lookup.add_argument("query", help="完整或部分型号、立创编号、模块关键词")
    lookup.add_argument(
        "--primary-only", action="store_true", help="本次仅查官方资料，不修改偏好"
    )
    diagnostic = commands.add_parser(
        "health", help="检查工作台环境和 EDA CLI，不请求模型"
    )
    diagnostic.add_argument("--json", action="store_true", help="输出脱敏的 JSON 结果")
    bus = commands.add_parser("plan-bus", help="预览主控端上拉的 3.3 V I2C 无源扩展板")
    bus.add_argument("spec", type=Path, help="i2c.fanout/1 规格文件")
    bus.add_argument("--out", dest="root", type=Path, required=True)
    interpret = commands.add_parser(
        "ask",
        aliases=["plan"],
        help="由指定模型理解按键需求，生成待确认提案，不调用 EDA",
    )
    interpret.add_argument("text")
    interpret.add_argument("--provider", choices=tuple(TARGETS), required=True)
    interpret.add_argument(
        "--interactive", action="store_true", help="允许最多两次补充说明"
    )
    interpret.add_argument("--out", dest="root", type=Path)
    evaluate = commands.add_parser(
        "compare", help="用固定三题比较需求理解，每家最多 3 次调用"
    )
    comparisons = (*TARGETS, "both") if len(TARGETS) == 2 else tuple(TARGETS)
    evaluate.add_argument("--provider", choices=comparisons, default="deepseek")
    evaluate.add_argument("--out", dest="root", type=Path)
    review = commands.add_parser(
        "replay", help="离线复算既有对照，分列原始、当时和当前结果"
    )
    review.add_argument("root", type=Path, help="compare 产生的目录")
    review.add_argument(
        "--against", type=Path, help="可选：用已通过验收的工程快照核对明确方案"
    )
    review.add_argument("--out", type=Path, help="可选：在原记录外新建 JSON 报告")
    execute = commands.add_parser("build", help="在独立工程中生成并重开核验")
    execute.add_argument("root", type=Path)
    execute.add_argument("--approve", required=True, help="预览时产生的确认码")
    commands.add_parser("audit", help="离线复核记录，不启动 EDA").add_argument(
        "root", type=Path
    )
    drill = commands.add_parser(
        "audit-npth", help="核对环境站原型的 LCEDA 非金属钻孔导出，不放行整板"
    )
    drill.add_argument("root", type=Path)
    drill.add_argument("drill", type=Path)
    fix = commands.add_parser("repair", help="在新副本检查单点错接；默认只给建议")
    fix.add_argument("base", type=Path, help="已验收的运行目录")
    fix.add_argument("candidate", type=Path, help="待检查副本的 .eprj3 索引")
    fix.add_argument("--out", dest="root", type=Path, required=True)
    fix.add_argument(
        "--apply", action="store_true", help="允许在输出副本中修订最多一处 J1 信号连接"
    )
    commands.add_parser("audit-repair", help="离线复核修订证据").add_argument(
        "root", type=Path
    )
    agent = commands.add_parser(
        "agent", help="由指定模型调查已验收工程或修订快照，不写工程"
    )
    agent.add_argument("source", type=Path)
    agent.add_argument("--out", dest="root", type=Path, required=True)
    agent.add_argument(
        "--limit", type=int, choices=(1, 2), default=2, help="最多决策次数，含失败请求"
    )
    resume = commands.add_parser(
        "agent-resume", help="从完整步骤恢复调查，不重发未确认的请求"
    )
    resume.add_argument("root", type=Path)
    for cmd in (agent, resume):
        cmd.add_argument(
            "--provider",
            choices=tuple(TARGETS),
            required=True,
            help="发送按键与信号摘要到所选模型，可能产生费用",
        )
        cmd.add_argument("--step", action="store_true", help="最多新增一次决策后暂停")
    commands.add_parser("agent-audit", help="离线复核调查记录和原始证据").add_argument(
        "root", type=Path
    )
    bench = commands.add_parser("agent-check", help="同证据对照；每个渠道最多 3 次请求")
    bench.add_argument("--provider", choices=comparisons, required=True)
    for case in benchmark.CASES:
        bench.add_argument("--" + case, type=Path, required=True)
    bench.add_argument("--out", dest="root", type=Path)
    commands.add_parser(
        "agent-check-audit", help="离线重算调查对照，不请求模型"
    ).add_argument("root", type=Path)
    apply = commands.add_parser(
        "agent-apply", help="核对确认码并在新副本执行一次受限修订"
    )
    apply.add_argument("root", type=Path)
    apply.add_argument("--base", type=Path, required=True)
    apply.add_argument("--out", type=Path, required=True)
    apply.add_argument("--approve", required=True)
    catalog = commands.add_parser(
        "host-catalog", help="在全新空会话读取并核对主控符号和封装"
    )
    catalog.add_argument("--out", dest="root", type=Path, required=True)
    controller = commands.add_parser(
        "plan-host", help="从已验收子板规划主控资源，不生成主板"
    )
    controller.add_argument("--out", dest="root", type=Path, required=True)
    controller.add_argument("--catalog", type=Path, required=True)
    controller.add_argument("--panel", type=Path)
    controller.add_argument("--bus", type=Path)
    for option in ("usb", "encoder", "serial"):
        controller.add_argument("--" + option, action="store_true")
    controller.add_argument(
        "--reserve", action="append", default=[], help="不允许占用的 GPIO，如 PB6"
    )
    controller.add_argument(
        "--bind", action="append", default=[], help="固定信号，例如 I2C_SCL=PB10"
    )
    commands.add_parser(
        "host-audit", help="复核主控规划与源工程，不启动 EDA"
    ).add_argument("root", type=Path)
    core = commands.add_parser(
        "plan-core", help="从环境站主控规划生成原理图，可选四层初始布局或受限布线"
    )
    core.add_argument("host_plan", type=Path)
    core.add_argument(
        "--pcb-layout",
        action="store_true",
        help="生成四层 PCB 初始布局，未布线，不可投产",
    )
    core.add_argument(
        "--prototype",
        action="store_true",
        help="搭配 --pcb-layout：7628 叠层、四个安装孔和 QT 转接单（限定 4.1.128）",
    )
    core.add_argument(
        "--route",
        action="store_true",
        help="搭配 --pcb-layout --prototype：限定脚位布线、重开及导出制造复核包（禁止投产）",
    )
    core.add_argument("--out", dest="root", type=Path, required=True)
    pack = commands.add_parser(
        "assembly", help="从已验收主板副本导出装配资料和离线预览，不下单"
    )
    pack.add_argument("source", type=Path)
    pack.add_argument("--out", dest="root", required=True, type=Path)
    confirm = commands.add_parser(
        "audit-assembly", help="离线复核主板与装配资料，不启动 EDA"
    )
    confirm.add_argument("source", type=Path)
    confirm.add_argument("root", type=Path)
    draft = commands.add_parser("station", help="用中文预览环境站或改版，不启动 EDA")
    draft.add_argument("text")
    draft.add_argument("--base", type=Path)
    draft.add_argument("--answer", choices=("yes", "no"))
    draft.add_argument(
        "--provider",
        choices=tuple(TARGETS),
        required=True,
        help="发送需求和功能选项到所选模型，可能产生费用",
    )
    draft.add_argument("--draft", type=Path, help="将待确认方案另存为新文件")
    generate = commands.add_parser(
        "station-create", help="确认后生成独立环境站工程及装配预览"
    )
    generate.add_argument("draft", type=Path)
    generate.add_argument("--base", type=Path)
    generate.add_argument("--out", dest="root", type=Path, required=True)
    generate.add_argument("--approve", required=True)
    commands.add_parser(
        "station-status", help="离线核对环境站版本，绝不重放"
    ).add_argument("root", type=Path)
    ports = commands.add_parser(
        "devices", help="枚举串口；仅显式指定时监听 2 秒，打开串口可能引起复位"
    )
    ports.add_argument("--listen", metavar="USB_PORT")
    ac = commands.add_parser(
        "audio-ac", help="高级：对已回读的无源耳机电路运行 ngspice 小信号分析"
    )
    ac.add_argument("project", type=Path)
    ac.add_argument("--out", dest="root", type=Path, required=True)
    ac.add_argument("--approve", action="store_true", required=True)
    esp = commands.add_parser(
        "esp-inputs",
        help="从已独立复开的 WROOM-32E 板生成 ESP-IDF 输入诊断源码，不烧录",
    )
    esp.add_argument("project", type=Path)
    esp.add_argument("--out", dest="root", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "health":
        return health.run(Path.cwd() / "runs", as_json=args.json)
    root = (
        getattr(args, "root", None)
        or Path("runs") / f"{args.command}-{datetime.now():%Y%m%d-%H%M%S-%f}"
    ).resolve()
    try:
        if args.command == "check-pcb-package":
            from . import pcb_delivery, pcb_reopen

            expected = args.sha256.lower()
            receipt = (
                pcb_reopen.audit(args.archive, expected, args.reopen_record)
                if args.reopen_record is not None
                else pcb_delivery.inspect_file(args.archive, expected)
            )
            print(
                json.dumps(
                    receipt,
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if args.command == "check-pcb-format":
            from .eda import format_review

            report = format_review.package(args.archive, args.sha256.lower(), root)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return {"passed": 0, "errors": 1, "incomplete": 2}[report["status"]]
        if args.command == "compare-pcb-packages":
            from . import pcb_changes

            pcb_changes.run(
                args.before,
                args.before_sha256.lower(),
                args.after,
                args.after_sha256.lower(),
                root,
            )
            print("两份资料已分别核对，请查看差异", root / "index.html")
            print("完整对照记录", root / "changes.json")
            return 0
        if args.command == "copy-pcb-project":
            from . import pcb_delivery, pcb_edit

            raw = pcb_delivery._bytes(
                args.archive.resolve(strict=True), pcb_delivery.MAX_BYTES
            )
            copy = pcb_edit.create(raw, args.sha256.lower(), root)
            print(json.dumps(copy, ensure_ascii=False, indent=2))
            return 0
        if args.command == "reopen-pcb-package":
            from . import pcb_reopen

            report = pcb_reopen.reopen(args.archive, args.sha256.lower(), root)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == "esp-inputs":
            from .esp_inputs import generate

            print(
                json.dumps(generate(args.project.resolve(), root), ensure_ascii=False)
            )
            return 0
        if args.command == "audio-ac":
            from .audio_ac import analyze

            print(
                json.dumps(
                    analyze(args.project.resolve(), root, approve=args.approve),
                    ensure_ascii=False,
                )
            )
            return 0
        if args.command == "devices":
            from .serial_devices import devices

            info = devices(args.listen)
            print(json.dumps(info, indent=2))
            return 0
        if args.command == "knowledge":
            from . import knowledge
            from .settings import ConfigError, Settings

            enabled = False
            if not args.primary_only:
                try:
                    prefs = Settings(health.settings_root(Path.cwd() / "runs")).public()
                    enabled = prefs["options"]["general"]["third_party"]
                except ConfigError:
                    print("无法读取设置，本次仅查官方资料。", file=sys.stderr)
            with knowledge.sources(enabled):
                print(
                    json.dumps(
                        knowledge.search(args.query), ensure_ascii=False, indent=2
                    )
                )
            return 0
        if args.command in ("station", "station-create", "station-status"):
            if args.command == "station":
                result = station.preview(
                    args.text,
                    base=args.base,
                    answer=args.answer,
                    provider=args.provider,
                )
                if args.draft is not None and result["state"] == "confirm":
                    if args.draft.suffix.lower() != ".json":
                        raise ValueError("请使用新的 JSON 文件保存提案。")
                    if args.base and args.draft.resolve().is_relative_to(
                        args.base.resolve()
                    ):
                        raise ValueError("不能将提案写入旧版本。")
                    write(args.draft, result)
            elif args.command == "station-create":
                result = station.create(
                    root, read(args.draft), approval=args.approve, base=args.base
                )
            else:
                result = station.status(root)
            print(
                json.dumps(
                    result,
                    ensure_ascii=(
                        getattr(sys.stdout, "encoding", None) or "utf-8"
                    ).lower()
                    not in ("utf-8", "utf8"),
                    indent=2,
                )
            )
            return {"confirm": 0, "unchanged": 0, "review": 3, "failed": 1}.get(
                result["state"], 2
            )
        if args.command in ("assembly", "audit-assembly"):
            action = assemble if args.command == "assembly" else audit_assembly
            summary = action(args.source.resolve(), root)
            print(
                f"主板 {summary['parts']} 件 · {len(summary['materials'])} 种物料 · 装配数据已核对，仍须人工复核，禁止投产。"
            )
            print("双击打开离线预览：", root / "index.html")
            return 3
        if args.command == "audit-npth":
            result = audit(root)
            if (
                result["status"] != "review"
                or result.get("prototype", {}).get("comparison") != "pass"
            ):
                raise ValueError("需通过叠层和安装孔预检的环境站原型。")
            verify_drills(
                args.drill.read_text("utf-8-sig"),
                read(root / "proposal.json")["prototype"],
            )
            print(
                "非金属钻孔与方案一致：4 个安装孔、2 个 USB-C 定位孔。仅核对所给文件，禁止投产。"
            )
            return 0
        if args.command == "plan-core":
            _, design, token = plan_core(
                root,
                args.host_plan,
                pcb_layout=args.pcb_layout,
                prototype=args.prototype,
                route=args.route,
            )
            if args.prototype:
                print(
                    "JLC04161H-7628 · 4 个直径 2.4 mm 的非金属孔 · 扩展板不可同号直连 QT，请先核对：",
                    root / "assembly.md",
                )
            scope = "不生成 PCB"
            if args.pcb_layout:
                w, h = design["board_mm"]
                scope = f"四层 PCB 初始布局 {w} × {h} mm · 未布线，禁止投产"
                if args.route:
                    scope = f"四层 PCB {w} × {h} mm · L2 地、L3 3.3 V · {len(design['routing']['vias'])} 过孔 · 布线及制造资料草案，禁止投产"
            print(
                f"环境站原理图 · {len(design['parts'])} 器件 · USB-C 仅供电 · HSI · {scope}"
            )
            print(
                "3.3 V 预算（含主控预留，非实测）：",
                design["budget"]["allocated_ma"],
                "mA",
            )
            print(f'确认后执行：python -m alece build "{root}" --approve {token}')
            return 0
        if args.command == "host-catalog":
            data = host.catalog(root)
            print(data["mpn"], data["code"], "48 个符号脚和 48 个焊盘逐号核对通过。")
            return 0
        if args.command in ("plan-host", "host-audit"):
            result = (
                host.audit_host(root)
                if args.command == "host-audit"
                else host.plan_host(
                    root,
                    args.catalog,
                    panel=args.panel,
                    bus=args.bus,
                    usb=args.usb,
                    encoder=args.encoder,
                    serial=args.serial,
                    reserve=args.reserve,
                    bind=args.bind,
                )
            )
            print("主控规划，非主板工程：", root / "host.md")
            for signal, row in result["assignments"].items():
                print(f"{signal} → {row['pin']} / {row['pad']} ({row['resource']})")
            return 0
        if args.command in ("agent-check", "agent-check-audit"):
            if args.command == "agent-check":
                report = benchmark.check(
                    root,
                    {k: getattr(args, k) for k in benchmark.CASES},
                    args.provider,
                )
            else:
                report = benchmark.audit(root)
            return benchmark.show(root, report)
        if args.command == "agent-apply":
            result = investigation.apply(root, args.base, args.out, args.approve)
            print(result["status"], result["reason"])
            print("报告：", args.out.resolve() / "report.json")
            return 0 if result["status"] == "repaired" else 1
        if args.command in ("agent", "agent-resume", "agent-audit"):
            if args.command == "agent-audit":
                result = investigation.run(root)
            else:
                print(
                    f"仅发送按键要求、接口网络和相关端点摘要至 {TARGETS[args.provider].host}；最多两次付费请求。"
                )
                if args.command == "agent":
                    result = investigation.start(
                        args.source,
                        root,
                        provider=args.provider,
                        limit=args.limit,
                        step=args.step,
                    )
                else:
                    result = investigation.run(
                        root, provider=args.provider, step=args.step
                    )
            status = result["status"]
            print(
                f"{status} · {result['steps']} 步 · 模型请求 {result['calls']} 次。",
                result.get("reason", ""),
            )
            print("任务：", root)
            if status == "active" and result["provider"] in TARGETS:
                print(
                    f'继续：python -m alece agent-resume "{root}" --provider {result["provider"]}'
                )
            if status == "proposed":
                edit = result["edit"]
                print(
                    f"建议：{edit['endpoint']} {edit['before']} → {edit['after']}。未在调查阶段写入。"
                )
                if "approval" not in result:
                    print("只读对照，不生成执行确认码。")
                elif (root / "application.json").exists():
                    print("已登记执行，不要重放，请核对执行目录。")
                else:
                    print("核对提案后可使用 agent-apply，确认码：", result["approval"])
            return {"clean": 0, "rejected": 1, "provider_error": 2}.get(status, 3)
        if args.command in ("repair", "audit-repair"):
            result = (
                repair(args.base, args.candidate, root, apply=args.apply)
                if args.command == "repair"
                else audit_repair(root)
            )
            print(result["status"], result["reason"])
            if edit := result["edit"]:
                print(
                    f"修订方案：{edit['endpoint']} {edit['before']} → {edit['after']}，执行 {result['writes']} 次。"
                )
            print("报告：", root / "report.json")
            return {
                "unchanged": 0,
                "repaired": 0,
                "proposed": 3,
                "blocked": 3,
                "failed": 1,
            }[result["status"]]
        if args.command == "replay":
            return replay(root, args.against, args.out)
        if args.command == "compare":
            return compare(root, args.provider)
        if args.command == "plan-bus":
            spec, design, code = plan_bus(root, read(args.spec))
            print(
                f"I2C 无源扩展板 · {design['board_mm'][0]} × 34 mm · {len(design['parts'])} 个器件"
            )
            print(
                "J1 接主控，所有接口：1=3V3 2=GND 3=SCL 4=SDA。仅适用于此脚序，板上不含上拉。"
            )
            for i, port in enumerate(spec.ports, 2):
                print(
                    f"J{i}：{port.role}  0x{port.address:02X}  峰值 {port.peak_ma} mA"
                )
            print(
                f"按声明的外设峰值计算，余量 {design['external']['remaining_ma']} mA；不代表实测。外设不随板安装。"
            )
            print(f'确认后执行：python -m alece build "{root}" --approve {code}')
            return 0
        if args.command in ("plan", "ask"):
            print(
                f"将把本次需求发送给 {args.provider}（{TARGETS[args.provider].host}），不会发送工程。"
            )
            proposal = ask(root, args.text, args.provider, args.interactive)
            if proposal is None:
                print("没有生成工程提案。")
                return 3
            panel, design, code = proposal
            print(
                f"{len(panel.keys)} 键输入子板 · {design['board_mm'][0]} × 34 mm · {len(design['parts'])} 个器件"
            )
            print(
                "J1.1 接 3.3 V，J1.2 接地。按下有效低电平。主控、USB、固件不在本次范围。"
            )
            for i, action in enumerate(panel.keys, 1):
                print(f"从左第 {i} 键：{action} → J1.{i + 2}")
            print(f'确认后执行：python -m alece build "{root}" --approve {code}')
            return 0
        result = build(root, args.approve) if args.command == "build" else audit(root)
        labels = {
            "pass": "工程检查通过",
            "review": "有警告，待复核",
            "fail": "不符",
            "incomplete": "证据不足",
        }
        status = result["status"]
        if result.get("scope") in ("schematic_only", "station_layout"):
            if result["scope"] == "station_layout":
                layout = result["layout"]
                if data := result.get("prototype"):
                    print(
                        f"{data['profile']} · 叠层与装配预检 {data['comparison']} · 非金属孔 {data['npth_count']} · 外设候选 {data['module_count']}，须用转接线"
                    )
                labels["review"] = "初始布局已核对，工程待布线及复核"
                print(
                    f"铜层顺序：{layout['copper']} · 飞线 {layout['ratlines']} · 走线 {layout['traces']} · DRC 报告 {layout['drc_count']} 项"
                )
                if "routing" in result:
                    labels["review"] = "布线已检查，仍需工程复核"
                    print(
                        f"布线核验 {layout['routing']} · 过孔 {result['routing']['vias']} · 制造复核包 {result['routing']['export']} · 禁止投产。"
                    )
                else:
                    print("仅核对初始布局，未布线，禁止投产。")
            else:
                print("仅核对原理图，未生成 PCB，未做实物验证。")
            sheet = result["sheet"]
            print(
                f"图页：{sheet['checked'].get('section', 0)} 个分区 · 版面问题 {len(sheet['errors'])} 项"
            )
        print(
            f"{labels[status]} · 预期 {result['expected_endpoints']} 个端点 · 回读 {result['read_endpoints']}"
        )
        for key in ("errors", "missing", "warnings"):
            for item in result[key][:4]:
                print(str(item)[:300])
        print("工程：", root / result["project"])
        print("报告：", root / "report.json")
        print("仅限设计数据核验，未做实测，不代表允许投产。")
        return {"pass": 0, "review": 3, "fail": 1, "incomplete": 2}[status]
    except (
        EOFError,
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        print(f"已停止：{exc}", file=sys.stderr)
        return 2
