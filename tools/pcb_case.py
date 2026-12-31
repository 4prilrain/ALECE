"""Run or audit one real, three-turn PCB acceptance case from a source checkout."""

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from alece import (
    board_study,
    codec_output,
    electrical,
    model_review,
    pcb_delivery,
    pcb_request,
    providers,
    review_readback,
    system_export,
    system_firmware,
    system_preflight,
    workbench,
)
from alece.circuit import require
from alece.workflow import fingerprint, read

# Inputs and assertions stay outside the product and its model prompts.
CASES = {
    "timer": (
        "我想做一个放在书桌上的番茄钟，按一下开始倒计时，时间到了亮红灯，别响。用 USB 供电。",
        "每次25分钟就好。电路板做成 90×100 毫米，板厚 1 毫米，双层板。",
        "红灯亮了以后，再按一下就重新开始计时。",
    ),
    "buttons": (
        "我想做一个两个人一起玩的小灯盒，放在桌上，每个人面前一个按钮和一盏红灯。",
        "按住自己的按钮就亮自己的灯，松手就灭，两个人互不影响。",
        "两个按钮可以一起按，也可以一起松开，用 USB 供电就好，不要声音。",
    ),
    "drum": (
        "我想用手指敲出架子鼓的声音。",
        "在宿舍，室友都睡了，鼓声只能我听见。",
        "那就做个口袋鼓机，按键大点，插上耳机别外放。",
    ),
}
PROVIDER = "deepseek"


def _save(path, value):
    with path.open("x", encoding="utf-8") as out:
        json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)


def _check_intent(case, spec, record, manifest):
    """Check behavior against the physical plan, without running firmware."""
    panel = manifest["panel"]
    keys = spec["control_panel"]["refs"]
    require(
        panel["controls"] == len(set(keys)) == len(keys)
        and set(keys) == {r for r, v in panel["reserved"].items() if not v["service"]},
        "用户操作键与维护键分区不一致",
    )
    if case == "drum":
        pins = system_firmware.bindings(spec)
        inputs, _ = system_firmware.switch_inputs(spec, pins)
        paths = spec["electrical_review"]["headphone_paths"]
        route = codec_output.route(spec, inputs, pins)
        require(
            len(keys) >= 2
            and set(inputs) == set(keys)
            and len(set(inputs.values())) == len(keys)
            and set(inputs.values()).isdisjoint(route["gpio"].values())
            and len(paths) == 2
            and {p["terminal"] for p in paths} == {"tip", "ring"}
            and {p["jack"] for p in paths} == {route["jack"]}
            and {p["pin"] for p in paths} == set(route["output"])
            and len({p["capacitor"] for p in paths}) == 2
            and all(p["nominal_uf"] > 0 for p in paths),
            "敲击输入、数字音频或耳机两个声道不完整",
        )
        return {"keys": len(keys), "headphone_channels": len(paths)}
    lamps = {p["ref"] for p in spec["items"] if p["mpn"] in electrical.INDICATORS}
    states = spec["interaction"]["states"]
    require(states == record["program"] and not states[0]["lit"], "初态或动作表不一致")

    def step(state, key, edge):
        matches = [
            e["target"]
            for e in states[state]["events"]
            if (e["key"], e["edge"]) == (key, edge)
        ]
        require(
            len(matches) == 1 and 0 <= matches[0] < len(states),
            "动作没有唯一的有效后继",
        )
        return matches[0]

    if case == "timer":
        require(
            len(keys) == len(lamps) == 1
            and manifest["board"]["board_mm"] == [90, 100]
            and manifest["process"]["nominal_mm"] == 1.0
            and manifest["request"]["layers"] == 2,
            "计时板的操作件、尺寸或板厚与输入不符",
        )
        on = step(0, keys[0], "press")
        end = states[on]["target"]
        require(
            states[on]["after_ms"] == 1_500_000
            and not states[on]["lit"]
            and 0 <= end < len(states)
            and set(states[end]["lit"]) == lamps
            and step(end, keys[0], "press") == on,
            "未验证 25 分钟后亮灯并可重新计时",
        )
        return {"keys": 1, "lights": 1, "minutes": 25}
    require(
        len(keys) == len(lamps) == 2 and not any(s["after_ms"] for s in states),
        "按键或灯数量不符，或动作自行超时",
    )
    own = {k: panel["lamp_pairs"][k]["lamp"] for k in keys}
    require(set(own.values()) == lamps, "灯与板面操作位置不符")
    for a, b in (keys, keys[::-1]):
        one = step(0, a, "press")
        both = step(one, b, "press")
        require(
            set(states[one]["lit"]) == {own[a]} and set(states[both]["lit"]) == lamps,
            "按键不独立",
        )
        for first, second in (keys, keys[::-1]):
            last = step(both, first, "release")
            require(
                set(states[last]["lit"]) == {own[second]}
                and not states[step(last, second, "release")]["lit"],
                "松手后的灯状态错误",
            )
        require(not states[step(one, a, "release")]["lit"], "单键松开未熄灭")
    return {"keys": 2, "lights": 2, "press_release_orders": 4}


def _requests(case, root, record):
    """Reconcile the input, call budget and received review before accepting a run."""
    require(read(root / "messages.json") == list(CASES[case]), "原始三轮输入不一致")
    meter = [
        json.loads(line)
        for line in (root / "meter.jsonl").read_text("utf-8").splitlines()
    ]
    require(
        [row["op"] for row in meter]
        == ["preview"] * 3 + ["plan_design", "prepare_system", "start"]
        and not any(row["calls"] for row in meter[4:]),
        "须保留三轮原话和一次确认，绘图阶段不得补调模型",
    )
    preview = [call for row in meter[:3] for call in row["calls"]]
    plan = meter[3]["calls"]
    model = providers.TARGETS[PROVIDER].model
    require(
        all(
            row["calls"] and row["calls"][0]["stage"] == "system_outline"
            for row in meter[:3]
        )
        and 0 < len(plan) <= 4
        and plan[0]["stage"] == "system_bom"
        and plan[-1]["stage"] == "system_review"
        and all(
            c["provider"] == PROVIDER
            and c["requested"] == model
            and (
                c["returned"] == model
                or (c["status"] != "ok" and c["returned"] is None)
            )
            for c in preview + plan
        ),
        "预览、选料、接线或复核请求记录不完整，或超出整机四次请求预算",
    )
    reviews = [
        c
        for r in record["model_reviews"]
        if r["status"] != "skipped"
        for c in r["usage"]
    ]
    require(
        reviews
        and reviews == [c for c in plan if c["stage"] == "system_review"]
        and all(r["receipt"] in plan for r in record["review_inputs"])
        and fingerprint(read(root / "server-design.json")) == fingerprint(record),
        "申请绘制的初稿、原模型复核或请求记录与已关闭工程不符",
    )
    return {
        "provider": PROVIDER,
        "model": model,
        "preview_calls": len(preview),
        "design_calls": len(plan),
        "review_calls": len(reviews),
        "design_stages": [c["stage"] for c in plan],
        "design_statuses": [c["status"] for c in plan],
    }


def audit(case, root):
    """Offline only. Refuse open studies and do not resume or repair anything."""
    (path,) = (root / "workbench").glob("study-*")
    require(
        (path / "reviewed.json").is_file()
        and not (path / "pending-review.json").exists(),
        "尚无已关闭的工程记录",
    )
    decision = read(path / "decision.json")
    spec = decision["spec"]
    record = decision["system_record"]
    description = "；补充：".join(CASES[case])
    require(
        decision["description"] == record["description"] == description
        and spec["pcb_request"] == pcb_request.parse(description)
        and not any(decision["outputs"].values())
        and decision["pcb_files"] is True
        and not (path / "outputs").exists()
        and not record["order_ready"],
        "原始输入或输出范围不符",
    )
    model_review.verify_record(record)
    usage = _requests(case, root, record)
    review = record["model_reviews"][-1]
    require(
        review["status"] in ("reviewed", "applied") and not record.get("gaps"),
        "原模型复核未完成",
    )
    require(
        review["usage"]
        and review["usage"][-1]["status"] == "ok"
        and all(
            u["provider"] == PROVIDER
            and u["requested"] == u["returned"] == providers.TARGETS[PROVIDER].model
            for u in review["usage"]
            if u["status"] == "ok"
        ),
        "缺少指定模型的复核记录",
    )
    checked = board_study.result(path)
    study = checked["study"]
    require(
        study["routing_complete"]
        and study["sheet_errors"] == study["drc"] == study["ratlines"] == 0
        and (not checked["layout_check"] or checked["layout_check"]["passed"])
        and read(path / "reviewed.json") == board_study.closed_evidence(path),
        "原生图纸、几何或布线未通过",
    )
    sessions = read(path / "core/sessions.json")
    require(
        sessions["writer"]
        and sessions["reader"]
        and sessions["writer"] != sessions["reader"],
        "未独立重开",
    )
    observed = read(path / "core/observe.json")
    pins = system_export.review_pins(spec, observed)
    proof = review_readback.physical(record, spec, observed)
    require(
        not pins["required_bias"]
        and not pins["other_rules"]
        and not proof["open_checks"]["unassessed"]
        and pins["float_count"] == proof["open_checks"]["float_count"]
        and all(
            e["type"] == "warn" and e["rule"] == "CHECKFLOATPIN"
            for e in observed["erc"]
        ),
        "仍有未说明的 ERC 结果",
    )
    report = system_preflight.status(path, checked["version"])
    require(
        report
        and report["status"] == "review"
        and not report["order_ready"]
        and not report["failed"]
        and report["model_readback"] == proof,
        "制造预审未完成",
    )
    receipt = report["package"]
    folder = pcb_delivery.location(system_preflight.location(path))
    archive = folder / receipt["filename"]
    require(
        receipt["status"] == "verified"
        and receipt["version"] == checked["version"]
        and archive.is_file()
        and archive.stat().st_size <= pcb_delivery.MAX_BYTES,
        "缺少对应版本资料包",
    )
    raw = archive.read_bytes()
    pcb_delivery.verify(raw, receipt["sha256"])
    with ZipFile(BytesIO(raw)) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
    require(
        manifest["request"] == spec["pcb_request"]
        and manifest["version"] == checked["version"]
        and not manifest["order_ready"],
        "交付版本或板框要求不符",
    )
    drawing = read(path / "core/compose.json")
    transfer = drawing.get("transfer")
    imported = None
    if transfer or "transfer_check" in spec:
        board_study.verify_transfer(board_study.compose(spec), drawing, keep=False)
        imported = {
            "acknowledged": transfer["flag"],
            "reads": 2 if "confirmed" in transfer else 1,
            "parts": len(transfer["parts"]),
            "pads": sum(len(p["pads"]) for p in transfer["parts"]),
            "duration_ms": drawing["durationsMs"]["importChanges"],
        }
        require(
            imported["parts"] == study["parts"]
            and imported["pads"] == study["pads"]
            and type(imported["duration_ms"]) is int
            and imported["duration_ms"] >= 0,
            "导入记录与重开后实际器件和焊盘数不符",
        )
    lettering = manifest.get("silk")
    if "silk_version" in spec:
        require(
            lettering
            and lettering["designators"] == study["parts"]
            and lettering["legends"] == manifest["panel"]["recessed"],
            "丝印位号或维护键文字与原生板不符",
        )
    return {
        "case": case,
        "status": "review",
        "order_ready": False,
        **usage,
        "review": review["status"],
        "format": manifest["format"],
        "transfer": imported,
        "silk": lettering,
        "pin_revisions": len(manifest.get("repairs", [])),
        "part_revisions": len(manifest.get("part_review", [])),
        "acceptance_items": len(manifest["acceptance"]),
        "board": manifest["board"],
        "nominal_mm": report["pcb_process"]["nominal_mm"],
        "intent": _check_intent(case, spec, record, manifest),
        "erc_warning_groups": len(observed["erc"]),
        "reviewed_open_pins": pins["float_count"],
        "cam_warnings": len(report["warnings"]),
        "package": archive.relative_to(root).as_posix(),
        "sha256": receipt["sha256"],
        "version": checked["version"],
    }


def live(case, root):
    """Use the public Desk operations with their ordinary permissions and budgets."""
    root.mkdir(parents=True, exist_ok=False)
    log = root / "events.jsonl"

    def event(stage, **fields):
        with log.open("a", encoding="utf-8") as out:
            print(
                json.dumps(
                    dict(at=datetime.now(UTC).isoformat(), stage=stage, **fields),
                    ensure_ascii=False,
                ),
                file=out,
            )
        print(stage, fields.get("message", ""), flush=True)

    def measured(stage, action, *args, **kwargs):
        with providers.measure() as usage:
            try:
                return action(*args, **kwargs)
            finally:
                event(stage, calls=usage)
                operation = "preview" if stage.startswith("preview-") else stage
                with (root / "meter.jsonl").open("a", encoding="utf-8") as out:
                    print(json.dumps({"op": operation, "calls": usage}), file=out)

    messages = CASES[case]
    _save(root / "messages.json", messages)
    event(
        "start", case=case, provider=PROVIDER, model=providers.TARGETS[PROVIDER].model
    )
    try:
        require(
            os.environ.get(providers.TARGETS[PROVIDER].env),
            "请在本机设置 ALECE_DEEPSEEK_API_KEY。",
        )
        require(workbench.has_eda(), "未找到嘉立创 EDA 专业版 CLI。")
        desk = workbench.Desk(root, root / "prefs", follow_settings=True)
        desk.configure("standard", PROVIDER, True)
        key = None
        for i in range(1, len(messages) + 1):
            turn = measured(
                f"preview-{i}",
                desk.preview,
                "；补充：".join(messages[:i]),
                provider=PROVIDER,
                work_mode="standard",
                continuation=key,
            )
            key = turn.get("save_key")
            _save(
                root / f"turn-{i}.json",
                {
                    k: turn[k]
                    for k in (
                        "brief",
                        "architecture",
                        "hardware",
                        "alignment",
                        "message",
                    )
                    if k in turn
                },
            )
            require(
                key and turn.get("architecture"),
                "本轮未得到可续聊的架构，原记录已保留。",
            )
        require(turn.get("hardware"), "三轮后未完成选型，未追加专业回答。")
        proposal = measured("plan_design", desk.plan_design, key, PROVIDER)
        design = proposal["system_design"]
        _save(root / "server-design.json", design)
        require(
            design.get("devices") and not design.get("gaps"),
            "接线或原模型复核未通过，详见 server-design.json。",
        )
        model_review.verify_record(design)
        view = measured("prepare_system", desk.prepare_system, proposal["save_key"])
        ticket = view.pop("ticket")
        _save(root / "preview.json", view)
        require(
            view["pcb_files_available"]
            and not view["implementation_gaps"]
            and not any(view["outputs"].values())
            and not view["order_ready"],
            "尚不能交付 PCB 资料或输出范围有变，未创建工程。",
        )
        print(
            f"{view['title']} · {view['parts']} 件 · {view['board_mm']} mm · 板厚 {view['nominal_mm']} mm"
        )
        print("请先查看本机目录中的 preview.json，包含器件接线和待核对事项。")
        print(root / "preview.json", flush=True)
        if (
            input(
                "输入 DRAW 确认用嘉立创 EDA 新建工程并导出 PCB 评审资料，其他输入取消。"
            ).strip()
            != "DRAW"
        ):
            event("cancelled")
            return {"case": case, "status": "cancelled", "order_ready": False}
        event("confirmed", preview=fingerprint(view))
        job = measured("start", desk.start, ticket, pcb_files=True)
        last = None
        while True:
            state = desk.progress(job["id"]).copy()
            if state != last:
                event(
                    state["state"],
                    step=state.get("stage"),
                    message=state.get("message", ""),
                )
                last = state
            if state["state"] != "building":
                break
            time.sleep(2)
        require(
            state["state"] == "review", "绘制或重开未完成，已保留现场，请勿重复写入。"
        )
        result = audit(case, root)
        _save(root / "result.json", result)
        event("verified", sha256=result["sha256"])
        return result
    except Exception as error:
        event("failed", error=type(error).__name__)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="显示三轮原话。只有 --live 才会调用付费模型和本机嘉立创 EDA。"
    )
    parser.add_argument("case", choices=CASES)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--live",
        type=Path,
        metavar="NEW",
        help="付费实测，指定全新私有输出目录，绘图前需确认",
    )
    group.add_argument(
        "--audit",
        type=Path,
        metavar="RUN",
        help="只读复核本机已关闭的案例目录，不调用模型或 EDA",
    )
    args = parser.parse_args(argv)
    if not (args.live or args.audit):
        print(*CASES[args.case], sep="\n")
        return 0
    try:
        result = (
            live(args.case, args.live.resolve())
            if args.live
            else audit(args.case, args.audit.resolve(strict=True))
        )
    except FileExistsError:
        print("目录已存在，未覆盖任何案例。", file=sys.stderr)
        return 1
    except (
        ValueError,
        workbench.Notice,
        EOFError,
        KeyError,
        IndexError,
        OSError,
        RuntimeError,
        TypeError,
    ) as error:
        print(
            "未完成核对。",
            str(error)
            if isinstance(error, (workbench.Notice, ValueError))
            else type(error).__name__,
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "review" else 2


if __name__ == "__main__":
    raise SystemExit(main())
