"""Host resource planning from accepted daughterboards. This never writes a host PCB."""

import json
from pathlib import Path
from uuid import uuid4

from .eda.client import LCEDA, write
from .host_verify import check, check_catalog, verify_assignment
from .workflow import audit, fingerprint, read, single_writer

# Complete hardware pairs, no partial remaps. Try cheaper routes first, backtrack on conflict.
ROUTES = {
    "swd": (("SWDIO", "SWCLK"), (("SWD", "PA13", "PA14"),)),
    "usb": (("USB_DM", "USB_DP"), (("USB", "PA11", "PA12"),)),
    "bus": (("I2C_SCL", "I2C_SDA"), (("I2C1", "PB6", "PB7"), ("I2C2", "PB10", "PB11"))),
    "encoder": (
        ("ENC_A", "ENC_B"),
        (("TIM2", "PA0", "PA1"), ("TIM3", "PA6", "PA7"), ("TIM4", "PB6", "PB7")),
    ),
    "serial": (
        ("UART_TX", "UART_RX"),
        (
            ("USART1", "PA9", "PA10"),
            ("USART2", "PA2", "PA3"),
            ("USART3", "PB10", "PB11"),
        ),
    ),
}
INPUTS = [
    "PB12",
    "PB13",
    "PB14",
    "PB15",
    "PB0",
    "PB1",
    "PB5",
    "PB8",
    "PB9",
    "PA4",
    "PA5",
    "PA8",
    "PA0",
    "PA1",
    "PA2",
    "PA3",
    "PA6",
    "PA7",
    "PA9",
    "PA10",
]


def catalog(root):
    root = root.resolve()
    with single_writer():
        root.mkdir(parents=True, exist_ok=False)
        index = root / f"ALECE-Catalog-{uuid4().hex[:8]}.eprj3"
        write(index, {})
        client = LCEDA(root, index)
        with client.session("catalog") as sid:
            data = client.invoke("catalog", {"name": index.stem})
        check_catalog(data)
        write(
            root / "capture.json",
            {"schema": "alece.catalog/1", "session": sid, "sha256": fingerprint(data)},
        )
    return load_catalog(root)


def load_catalog(root):
    data = read(root / "catalog.json")
    capture = read(root / "capture.json")
    check_catalog(data)
    events = [
        json.loads(line)
        for line in (root / "events.jsonl").read_text("utf8").splitlines()
    ]
    check(
        capture["schema"] == "alece.catalog/1"
        and capture["sha256"] == fingerprint(data)
        and [e["event"] for e in events] == ["open", "invoke", "closed"]
        and events[1]["operation"] == "catalog"
        and all(e["session"] == capture["session"] for e in events),
        "器件库快照已变更或会话未完整关闭。",
    )
    return data


def allocate(spec, catalog):
    check_catalog(catalog)
    numbers = {p["name"].split("-")[0]: int(p["number"]) for p in catalog["pins"]}
    groups = [route for k, route in ROUTES.items() if k == "swd" or spec[k]]
    bind = spec["bind"]
    reserved = set(spec["reserve"])
    signals = set(spec["keys"]).union(*(g[0] for g in groups))
    eligible = set(INPUTS).union(
        *(r[1:] for _, routes in ROUTES.values() for r in routes)
    )
    check(
        reserved <= eligible and len(reserved) == len(spec["reserve"]),
        "保留引脚重复或不在本配置可分配范围。",
    )
    check(
        set(bind) <= signals and set(bind.values()) <= eligible,
        "锁定的信号或脚位不在本次方案。",
    )
    check(
        len(set(bind.values())) == len(bind) and not set(bind.values()) & reserved,
        "锁定脚位重复或已保留。",
    )
    check(
        all(bind.get(s, INPUTS[0]) in INPUTS for s in spec["keys"]),
        "按键绑定到不支持的 GPIO。",
    )
    fixed = {v: k for k, v in bind.items()}

    def assign(i, used, solution):
        if i == len(groups):
            # Unbound keys have the same domain. Fixed pins are excluded from the free pool.
            free = iter(p for p in INPUTS if p not in used and p not in fixed)
            for signal in spec["keys"]:
                pin = bind.get(signal) or next(free, None)
                if not pin or pin in used:
                    return None
                solution[signal] = {
                    "resource": "GPIO_IN",
                    "pin": pin,
                    "pad": numbers[pin],
                }
            return solution
        pair, options = groups[i]
        for resource, *pins in options:
            if used.intersection(pins) or any(
                bind.get(s, p) != p or fixed.get(p, s) != s for s, p in zip(pair, pins)
            ):
                continue
            rows = {
                s: {"resource": resource, "pin": p, "pad": numbers[p]}
                for s, p in zip(pair, pins)
            }
            result = assign(i + 1, used.union(pins), {**solution, **rows})
            if result is not None:
                return result
        return None

    solution = assign(0, reserved, {})
    if solution is None:
        choices = "；".join(
            "/".join(signals) + ": " + ", ".join("/".join(r[1:]) for r in options)
            for signals, options in groups
        )
        raise ValueError("无可用的完整引脚组合，未覆盖锁定或保留脚。候选：" + choices)
    verify_assignment(spec, solution)
    return solution


def read_child(root, kind):
    report = audit(root)
    record = read(root / "request.json")
    check(
        report["status"] == "pass"
        and record["schema"]
        == {"panel": "console.keys/1", "bus": "i2c.fanout/1"}[kind],
        f"{kind} 需要对应类型且独立验收通过的子板。",
    )
    pins = {
        k: v["pads"] for k, v in report["connections"].items() if k.startswith("J1.")
    }
    check(pins["J1.1"] == "VCC_3V3" and pins["J1.2"] == "GND", "子板电源脚序不匹配。")
    return {
        "request_sha256": report["request_sha256"],
        "manifest": fingerprint(read(root / "manifest.json")),
        "connector": pins,
    }, record


def compose(request):
    sources = request["sources"]
    check(
        request["schema"] == "alece.host/1"
        and set(request)
        == {"schema", "sources", "usb", "encoder", "serial", "reserve", "bind"}
        and set(sources)
        in ({"catalog", "panel"}, {"catalog", "bus"}, {"catalog", "bus", "panel"}),
        "请提供已验收的按键板或总线板。",
    )
    check(
        all(type(request[k]) is bool for k in ("usb", "encoder", "serial"))
        and isinstance(request["bind"], dict)
        and isinstance(request["reserve"], list),
        "主控约束格式错误。",
    )
    data = load_catalog(Path(sources["catalog"]))
    children = {}
    links = {}
    budget = None
    keys = []
    for role in ("panel", "bus"):
        if role not in sources:
            continue
        child, record = read_child(Path(sources[role]), role)
        children[role] = child
        for endpoint, signal in sorted(child["connector"].items()):
            if signal not in ("VCC_3V3", "GND"):
                links[signal] = f"{role}:{endpoint}"
                if role == "panel":
                    keys.append(signal)
        if role == "bus":
            budget = {
                "limit_ma": record["host"]["budget_ma"],
                "declared_peak_ma": sum(p["peak_ma"] for p in record["ports"]),
                "ports": record["ports"],
            }
    spec = {
        "keys": keys,
        "bus": "bus" in children,
        **{k: request[k] for k in ("usb", "encoder", "serial", "reserve", "bind")},
    }
    assignments = allocate(spec, data)
    return {
        "format": "alece.host-plan/1",
        "status": "planning_only",
        "part": data["mpn"],
        "code": data["code"],
        "catalog_sha256": fingerprint(data),
        "children": children,
        "constraints": spec,
        "assignments": assignments,
        "links": links,
        "external_bus": budget,
        "not_verified": [
            "主控供电、去耦与启动电路",
            "USB 物理接口及外部时钟",
            "总线上拉、时序和实际负载",
            "固件、整板布线及生产放行",
        ],
    }


def render(plan):
    lines = [
        "# ALECE 主控引脚规划",
        "",
        "**规划草案，非主板工程或生产文件。**",
        "",
        f"候选：{plan['part']} · {plan['code']} · LQFP48。保留 SWD，使用默认复用映射。",
        "",
        "| 信号 | 功能 | 主控引脚 | 封装脚号 | 对端 |",
        "|---|---|---|---:|---|",
    ]
    for signal, row in sorted(
        plan["assignments"].items(), key=lambda item: item[1]["pad"]
    ):
        lines.append(
            f"| {signal} | {row['resource']} | {row['pin']} | {row['pad']} | {plan['links'].get(signal, '预留')} |"
        )
    lines += ["", "子板 J1.1 为 3.3 V、J1.2 为地，不分配给 GPIO。"]
    if budget := plan["external_bus"]:
        lines += [
            "",
            f"外设峰值之和 {budget['declared_peak_ma']} mA / 声明预算 {budget['limit_ma']} mA，仅计扩展板外设，不是整机功耗。",
        ]
        for i, p in enumerate(budget["ports"], 2):
            lines.append(
                f"- 扩展板 J{i}：{p['role']}，地址 0x{p['address']:02X}，声明 {p['peak_ma']} mA。"
            )
    lines += ["", "待验证：" + "；".join(plan["not_verified"]) + "。", ""]
    return "\n".join(lines)


def plan_host(
    root,
    catalog,
    *,
    panel=None,
    bus=None,
    usb=False,
    encoder=False,
    serial=False,
    reserve=(),
    bind=(),
):
    sources = {
        k: str(p.resolve(strict=True))
        for k, p in {"catalog": catalog, "panel": panel, "bus": bus}.items()
        if p is not None
    }
    check(
        all(not root.resolve().is_relative_to(Path(p)) for p in sources.values()),
        "不能写入来源目录。",
    )
    locks = {}
    for item in bind:
        signal, _, pin = item.partition("=")
        check(
            signal and pin and signal not in locks,
            "锁定格式为 信号=引脚，同一信号只能指定一次。",
        )
        locks[signal] = pin
    request = {
        "schema": "alece.host/1",
        "sources": sources,
        "usb": usb,
        "encoder": encoder,
        "serial": serial,
        "reserve": list(reserve),
        "bind": locks,
    }
    plan = compose(request)
    root.mkdir(parents=True, exist_ok=False)
    write(root / "host-request.json", request)
    write(root / "host-plan.json", plan)
    with (root / "host.md").open("x", encoding="utf8", newline="\n") as f:
        f.write(render(plan))
    write(root / "host-check.json", {"sha256": fingerprint(request, plan)})
    return audit_host(root)


def audit_host(root):
    request = read(root / "host-request.json")
    plan = read(root / "host-plan.json")
    expected = compose(request)
    verify_assignment(expected["constraints"], plan["assignments"])
    check(
        fingerprint(request, expected)
        == fingerprint(request, plan)
        == read(root / "host-check.json")["sha256"]
        and (root / "host.md").read_text("utf8") == render(expected),
        "引脚规划、来源或报告已变化。",
    )
    return plan
