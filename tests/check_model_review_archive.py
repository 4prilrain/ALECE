"""Offline checks on real, locally archived model receipts, never sample replies."""

import argparse
from copy import deepcopy
from pathlib import Path

from alece import (
    bias_review,
    bill_review,
    branch_review,
    design_agent,
    electrical,
    endpoint_review,
    hardware_design,
    model_review,
    open_passives,
    open_pin_review,
    output_review,
    pad_review,
    pin_plan,
    port_access,
    rail_review,
    reference_caps,
    review_evidence,
    selector_review,
    shared_sample,
    signal_migration,
    strap_review,
    supply_review,
    system_design,
    usb_port,
)
from alece.circuit import require
from alece.workflow import fingerprint, read


def rejects(record, field):
    try:
        model_review.verify_record(record)
    except ValueError:
        return
    raise AssertionError(f"未拦截已变化的复核资料 {field}")


def original_bill(record, entry):
    """Reconstruct the material list paired with the actual pre-review wiring."""
    draft = deepcopy(record)
    reference_caps.restore(draft, entry)
    for added in reversed(entry.get("added_pulls", [])):
        assert draft["instances"].pop(added["ref"]) == added["code"]
        assert draft["assignments"].pop()["refs"] == [added["ref"]]
    branch_review.restore(draft, entry)
    if direct := entry.get("direct_selector"):
        selector_review.restore(draft, direct)
    if "bill_before" in entry and not record.get("download_key"):
        assert model_review.bill_digest(draft) == entry["bill_before"]
    return draft


def check_pull_evidence(original, entry):
    """Exercise the original input table and catalog, without a provider or a reply fixture."""
    before = original_bill(original, entry)
    raw = before["wiring_inputs"][-1]
    proposed = before["review_inputs"][-1].get("bias_proposals", [])
    answer = entry["response"]
    lib = design_agent.inventory(before["catalog"], system=True)
    order = system_design.pin_order(lib)
    offered = None
    if answer.get("changes") or entry.get("direct_selector"):
        # Several independent defects may be fixed in one model response.
        # Follow production ordering and check the whole corrected graph.
        codes = hardware_design.controller_codes(before["hardware"], lib)
        (root,) = [r for r, c in before["instances"].items() if c in codes]
        contract = pin_plan.profile(lib[before["instances"][root]])
        program = before["review_inputs"][-1]["program"]
        checks, groups = system_design.initial_checks(
            before, raw, lib, codes, root, contract, program
        )
        data = model_review.payload(
            before,
            raw,
            checks,
            program,
            before.get("voices"),
            groups=groups,
            existing=True,
            proposed=proposed,
        )
        raw, _ = model_review.check_response(
            answer, data, before, lib, codes, root, contract, groups
        )
        if direct := entry.get("direct_selector"):
            selector_review.withdraw(before, direct)
        if entry.get("selected_parts"):
            assert (
                branch_review.select(before, raw, answer, existing=True)
                == entry["selected_parts"]
            )
        offered = data.get("bias_review", {}).get("candidates")
        before["wiring_inputs"][-1] = raw

    def eligible(draft, wiring, extra):
        return system_design.can_review_pulls(
            draft, wiring, extra, order, draft["pin_contract"]
        )

    def rejects_change(draft, wiring, extra):
        prior = deepcopy(draft)
        try:
            bias_review.apply(draft, wiring, answer, extra, offered=offered)
        except ValueError:
            require(draft == prior, "拒绝后残留部分新增电阻")
        else:
            raise AssertionError("对失效原始资料应用了补件")

    verified = deepcopy(before)
    revised, changes = bias_review.apply(
        verified, raw, answer, proposed, offered=offered
    )
    assert changes == entry["added_pulls"] and not model_review.single_nets(revised)
    complete = deepcopy(original)
    reference_caps.restore(complete, entry)
    assert verified["assignments"] == complete["assignments"]
    if proposed:
        assert eligible(before, raw, proposed)
    count = 0
    # Use only the real revision and its original assignments. On private
    # copies, limit pending to one existing branch. Nothing may be dropped.
    sites = bias_review.inspect(before, raw)["candidates"]
    if len(changes) > 1:
        for change in changes:
            assigned = [
                row for row in complete["assignments"] if row["refs"] == [change["ref"]]
            ]
            assert len(assigned) == 1
            if not eligible(before, raw, assigned):
                continue
            remaining = [sites[p["pin"]] for p in changes if p != change]
            if all(bias_review.required_site(site) for site in remaining):
                copied = deepcopy(before)
                bound, parts = bias_review.apply(
                    copied, raw, answer, assigned, offered=offered
                )
                assert bound == revised and parts == changes
                assert assigned[0] in copied["assignments"]
                assert not model_review.single_nets(bound)
            else:
                rejects_change(deepcopy(before), raw, assigned)
            count += 1
    if any(q.get("origin", {}).get("purpose") == "usb_debug" for q in changes):
        explicit = deepcopy(before)
        explicit["description"] += "。需要 USB 调试。"
        assert bias_review.apply(explicit, raw, answer, proposed, offered=offered) == (
            revised,
            changes,
        )
        for constraint in (
            "仅下载",
            "不用USB调试",
            "保留空脚",
            "使用外部 JTAG",
            "固定电平",
        ):
            altered = deepcopy(before)
            altered["description"] += "。" + constraint
            rejects_change(altered, raw, proposed)
            count += 1
        altered = deepcopy(before)
        altered["hardware"]["topology"] = "原生 USB 下载"
        for row in altered["assignments"]:
            if any(
                q.get("origin", {}).get("path", {}).get("port") in row["refs"]
                for q in changes
            ):
                row["reason"] = "原生 USB 下载"
        rejects_change(altered, raw, proposed)
        count += 1
    for instruction in (
        "不要改变电路",
        "禁止加电阻",
        "不更换原件",
        "Don't add parts.",
        "No changes.",
    ):
        changed = {**before, "description": before["description"] + "。" + instruction}
        rejects_change(changed, raw, proposed)
        count += 1
    for part in changes:
        pin = part["pin"]
        operator = part.get("origin", {}).get("purpose") == "operator"
        if operator and (offered or {}).get(pin, {}).get("requires_connection"):
            for defect in (
                "unverified",
                "different_load",
                "duplicate",
                "wrong_level",
                "missing_change",
                "old_net",
            ):
                bad = deepcopy(offered)
                changed = deepcopy(answer)
                change = next(c for c in changed["changes"] if c["pin"] == pin)
                if defect == "unverified":
                    bad[pin].pop("requires_connection")
                elif defect == "different_load":
                    bad[pin]["loads"] = []
                elif defect == "duplicate":
                    changed["changes"].append(change)
                elif defect == "wrong_level":
                    change["active"] = 1
                elif defect == "missing_change":
                    changed["changes"].remove(change)
                else:
                    change["before"] = part["net"]
                attempt = deepcopy(before)
                try:
                    bias_review.apply(attempt, raw, changed, proposed, offered=bad)
                except ValueError:
                    require(attempt == before, "错误接回时仍补件")
                    count += 1
                else:
                    raise AssertionError("错误接受空脚与补件组合 " + defect)
        if operator:
            # An operator is already a software input. Check a renamed input
            # against the original receipt, and separately introduce an actual
            # conflicting role and a second declaration on the isolated graph.
            damaged = deepcopy(original)
            declared = next(
                s for s in damaged["wiring_inputs"][-1]["signals"] if s["pin"] == pin
            )
            declared["role"] = (
                "用户按键输入" if declared["role"] != "用户按键输入" else "按键输入"
            )
            rejects(damaged, "按键输入原始声明已被改写")
            for role in ("按键复用 PWM 输出", "矩阵按键输入", "下拉输入", ""):
                altered = deepcopy(before)
                wiring = altered["wiring_inputs"][-1]
                next(s for s in wiring["signals"] if s["pin"] == pin)["role"] = role
                rejects_change(altered, wiring, proposed)
            count += 5
        for defect in (
            "未查到型号",
            "重复记录",
            "型号冲突",
            "共用软件输入",
            "丢失维护键",
            "重复机械记录",
            "多余负载",
            "主控接错电源",
        ):
            altered = deepcopy(before)
            wiring = altered["wiring_inputs"][-1]
            item = next(
                d for d in altered["catalog"] if d["part"]["code"] == part["code"]
            )
            if defect == "未查到型号":
                item["status"] = "unavailable"
            elif defect == "重复记录":
                altered["catalog"].append(item)
            elif defect == "型号冲突":
                item["mpn"] += "!"
            elif defect == "共用软件输入":
                if not operator:
                    wiring["signals"] = [
                        s for s in wiring["signals"] if s["pin"] != pin
                    ]
                wiring["signals"].append({"pin": pin, "role": "用户按键输入"})
            elif defect == "丢失维护键":
                wiring["mechanical"] = []
            elif defect == "重复机械记录":
                wiring["mechanical"] *= 2
            else:
                owner = pin.split(".")[0]
                if defect == "主控接错电源":
                    row = next(r for r in wiring["connections"] if r["ref"] == owner)
                    row["nets"] = [
                        v.replace("=" + part["rail"], "=GND") for v in row["nets"]
                    ]
                else:
                    row = next(
                        r
                        for r in wiring["connections"]
                        if r["ref"] != owner and len(r["nets"]) == 2
                    )
                    row["nets"][0] = row["nets"][0].split("=")[0] + "=" + part["net"]
            rejects_change(altered, wiring, proposed)
            count += 1
    if proposed:
        for defect in (
            "串网",
            "漏器件",
            "非法网络名",
            "别的孤网",
            "丢失位号",
            "禁止下拉",
            "无资料",
            "重复位号",
            "重复用途",
        ):
            extra = deepcopy(proposed)
            wiring = deepcopy(raw)
            if defect == "串网":
                wiring["connections"][0]["nets"] *= 2
            elif defect == "漏器件":
                wiring["connections"].pop()
            elif defect in ("非法网络名", "别的孤网"):
                nets = wiring["connections"][0]["nets"]
                nets[0] = nets[0].split("=")[0] + (
                    "=!" if defect == "非法网络名" else "=NO_PEER"
                )
            elif defect == "丢失位号":
                extra[0]["refs"] = []
            elif defect == "禁止下拉":
                extra[0]["reason"] += "下拉"
            elif defect == "无资料":
                extra[0]["mpn"] += "!"
            elif len(extra) < 2:
                continue
            elif defect == "重复位号":
                extra[1]["refs"] = extra[0]["refs"]
            else:
                extra[1]["reason"] = extra[0]["reason"]
            require(
                not eligible(before, wiring, extra),
                "不完整的表仍消耗补件复核机会，" + defect,
            )
            count += 1
    return count


def check_selection_evidence(original, entry):
    before = original_bill(original, entry)
    raw = before["wiring_inputs"][-1]
    (change,) = entry["selected_parts"]
    options = branch_review.reset_candidates(before, raw, existing=True)
    require(
        change["after"] in options[change["ref"]]["inspected"], "无法重建原始复位支路"
    )
    count = 0
    if "timing_lookup" in before["review_inputs"][-1]:
        evidence = before["review_inputs"][-1]["timing_lookup"]
        require(
            evidence["part"]["code"] == change["after"], "补查料号与实际复位电容不一致"
        )
        # A projected hardware role is not permission to leave the wrong
        # component installed. Exercise the real selection gate without a reply.
        saved = deepcopy(before)
        try:
            branch_review.select(before, raw, {}, existing=True)
        except ValueError:
            require(before == saved, "未提交换料时更改了原始物料")
        else:
            raise AssertionError("没有换料决定仍沿用了投影后的复位键身份")
        count += 1
        for k in ("nominal", "ratings", "pins", "part", "mpn"):
            broken = deepcopy(before)
            broken["review_inputs"][-1]["timing_lookup"].pop(k)
            try:
                candidate = branch_review.reset_candidates(broken, raw, existing=True)
            except (ValueError, KeyError, TypeError):
                pass
            else:
                require(not candidate, "缺少实查资料仍采用补查电容")
            count += 1
        before["review_inputs"][-1].pop("timing_lookup")
        before["catalog"].append(evidence)
    for text in (
        "不要换料",
        "保持原电路",
        "不换电阻",
        "do not replace",
        change["before"],
    ):
        require(
            not branch_review.reset_candidates(
                {**before, "description": before["description"] + "。" + text},
                raw,
                existing=True,
            ),
            "用户限制换料时仍给出可换料支路",
        )
        count += 1
    for code in (change["before"], change["after"]):
        changed = deepcopy(before)
        row = next(d for d in changed["catalog"] if d["part"]["code"] == code)
        row["reference"] = {"conflict": True}
        require(
            not branch_review.reset_candidates(changed, raw, existing=True),
            "复位阻容查库冲突未阻止换料",
        )
        count += 1
    return count


def check_protected_paths(original, entry):
    """Check physical invariants on copies without trusting the saved digest."""
    facts = entry["through_review"]
    catalog = electrical.repair_catalog(original["catalog"])
    items = electrical.inventory(original, original["catalog"])
    pair = branch_review.protected_pair(facts, items, catalog, original["signals"])
    count = 0
    for side, data in pair["branches"].items():
        for key in ("external", "internal"):
            net = data[key]["net"]
            for pin in data[key]["pins"]:
                ref, n = pin.split(".")
                changed = deepcopy(items)
                next(p for p in changed if p["ref"] == ref)["pins"][n] = "MISMATCH"
                try:
                    branch_review.protected_pair(
                        facts, changed, catalog, original["signals"]
                    )
                except ValueError:
                    count += 1
                else:
                    raise AssertionError(side + " 漏检端点 " + pin)
            changed = deepcopy(items)
            extra = next(
                p
                for p in changed
                if p["ref"].startswith("C") and net not in p["pins"].values()
            )
            extra["pins"]["1"] = net
            try:
                branch_review.protected_pair(
                    facts, changed, catalog, original["signals"]
                )
            except ValueError:
                count += 1
            else:
                raise AssertionError(side + " 未拒绝额外负载")
    draft = original_bill(original, entry)
    raw = draft["wiring_inputs"][-1]
    if annotations := entry.get("board_declarations"):
        assert endpoint_review.inspect(draft, raw) == annotations
        assert set(annotations) == {
            r["pin"] for r in entry["response"]["physical_signals"]
        }
        assert endpoint_review.verify(
            annotations,
            entry["response"]["physical_signals"],
            items,
            catalog,
            original["signals"],
        )
        raw = endpoint_review.projection(raw, annotations)
        assert len(raw["signals"]) + len(annotations) == len(
            draft["wiring_inputs"][-1]["signals"]
        )
    assert branch_review.feedthrough_evidence(draft, raw)[0] == facts
    for note in raw["issues"]:
        if not branch_review.corrected_protection(facts, pair, note):
            continue
        for risk in (
            "另有发热",
            "音量须受限",
            "过压损坏",
            "有短路隐患",
            "插拔时冲击",
            "反接",
            "C99.3 未接",
            "c99.3 未接",
            "check thermal limits",
            "Vbus voltage",
            "确认信号质量",
            "另有隐患。",
        ):
            assert not branch_review.corrected_protection(
                facts, pair, note.rstrip("。") + "，" + risk
            ), risk
            count += 1
    for text in (
        "保留保护器件现有接线",
        "不可交换通道",
        "保持 ESD 触点",
        "do not change D+ wiring",
    ):
        draft["description"] = original["description"] + "。" + text
        assert branch_review.feedthrough_evidence(draft, raw) == ({}, {})
        count += 1
    return count


def check_split_lands(original):
    """Retain authentic land counts and identities even when the symbol has one pin."""
    rows = electrical.repair_catalog(original["catalog"])
    count = 0
    for part in original["devices"].values():
        row = rows[part["code"]]
        if not row.get("shared_pads"):
            continue
        require(bill_review.bound_pads(part, row), "实查分割地焊盘被误拒绝")
        n = row["shared_pads"][0]["number"]
        signal = next(k for k, v in part["labels"].items() if v != "GND")
        for field in (
            "pad_count",
            "pad_counts",
            "units",
            "identity",
            "footprint",
            "reference",
            "status",
            "label",
            "missing",
            "wrong_net",
            "signal",
            "altered_count",
            "duplicate",
            "duplicate_symbol",
            "extra_terminal",
        ):
            item, copy = deepcopy(part), deepcopy(row)
            shared = copy["shared_pads"][0]
            if field == "pad_count":
                copy["pad_count"] -= 1
            elif field == "pad_counts":
                item["pad_counts"].pop(n)
            elif field == "units":
                copy["units"][0]["count"] += 1
            elif field == "identity":
                copy["identity_verified"] = False
            elif field == "footprint":
                copy["part"]["footprint"] += "!"
            elif field == "reference":
                copy["reference"] = {"conflict": True}
            elif field == "status":
                copy["status"] = "observed"
            elif field == "label":
                item["labels"][n] = "AGND"
            elif field == "missing":
                item["pins"].pop(n)
            elif field == "wrong_net":
                item["pins"][n] = "VBUS"
            elif field == "signal":
                shared["number"] = signal
                item["pad_counts"][signal] = item["pad_counts"].pop(n)
            elif field == "altered_count":
                copy["pad_count"] -= 1
                shared["count"] -= 1
                item["pad_counts"][n] -= 1
            elif field == "duplicate":
                copy["shared_pads"].append(deepcopy(shared))
            elif field == "duplicate_symbol":
                copy["pins"].append([n, "GND"])
            else:
                item["pins"]["extra"] = "GND"
            require(
                not bill_review.bound_pads(item, copy), "未拒绝分割焊盘错误 " + field
            )
            count += 1
    return count


def check_power_and_stage(original, entry, check_again):
    """Exercise negative copies of the actual model's decisions and measured evidence."""
    count = 0

    def damage(keys, label, value=None):
        nonlocal count
        changed = deepcopy(original)
        obj = changed
        for key in keys[:-1]:
            obj = obj[key]
        if value is None:
            obj.pop(keys[-1])
        else:
            obj[keys[-1]] = value
        check_again(changed, label)
        count += 1

    last = ["model_reviews", -1]
    answer = [*last, "response"]
    source = original["review_inputs"][-1]
    if "firmware_requested" in source:
        path = ["review_inputs", -1, "firmware_requested"]
        damage(path, "遗漏固件生成范围")
        damage(path, "固件生成范围类型不符", 1)
        damage(path, "改变原模型的动作验收范围", not source["firmware_requested"])
    if entry.get("draft_checks", 0) >= 11:
        damage([*last, "criteria_binding"], "缺少验收条件与原始用户需求的绑定")
        damage([*last, "criteria_binding"], "损坏的原始需求绑定", "0" * 64)
        damage(["description"], "复核后改写需求", original["description"] + "。")
        damage(
            ["plan", "checks", 0],
            "复核后改写验收文字",
            original["plan"]["checks"][0] + "。",
        )
        for i, row in enumerate(entry["response"]["coverage"]):
            path = [*answer, "coverage", i]
            damage([*path, "origin"], "验收来源缺失")
            damage([*path, "origin"], "验收来源类型异常", [])
            damage([*path, "quote"], "用户引文缺失")
            damage([*path, "quote"], "跨轮次或非用户原话", "；补充：")
            damage([*path, "extra"], "附加功能无对应文字", "；补充：")
            if row["origin"] == "user":
                damage([*path, "origin"], "将用户要求改成设计选择", "design")
    if entry.get("draft_checks", 0) >= 7:
        damage([*last, "draft_binding"], "缺少旧稿与当前逐脚表绑定")
        damage([*last, "input_digest"], "原模型复核输入被替换", fingerprint({}))
        damage(["gaps"], "成功复核后旧稿问题仍作为现状", ["CHANGED"])
        for path in ([], ["review_inputs", -1], last):
            for value in ([], [[]], [[""]], [[True]], [["CHANGED"]]):
                damage([*path, "prior_wiring_gaps"], "伪造此前接线问题", value)
        for value in (None, [["CHANGED"]]):
            changed = deepcopy(original)
            for target in (
                changed,
                changed["review_inputs"][-1],
                changed["model_reviews"][-1],
            ):
                if value is None:
                    target.pop("prior_wiring_gaps", None)
                else:
                    target["prior_wiring_gaps"] = value
            if changed != original:
                check_again(changed, "跨记录改写旧稿问题")
                count += 1
    if history := original["review_inputs"][-1].get("prior_wiring_gaps"):
        damage(["prior_wiring_gaps"], "遗失此前的接线缺口")
        damage(["prior_wiring_gaps", -1, 0], "改写此前的接线缺口", "CHANGED")
        damage(
            ["review_inputs", -1, "prior_wiring_gaps", -1, 0],
            "复核输入中的此前接线缺口不符",
            "CHANGED",
        )
        assert not original.get("gaps") and all(history)
    if supplement := entry.get("wired_supplement"):
        for path in (
            ["added"],
            ["review_inputs", -1, "wired_supplement"],
            [*last, "wired_supplement"],
        ):
            damage(path, "遗漏已接线补件")
        for ref, part in supplement.items():
            for field in part:
                damage([*last, "wired_supplement", ref, field], "补件证据遗漏 " + field)
            for index in range(len(part["original_pins"])):
                damage(
                    [*last, "wired_supplement", ref, "original_pins", index],
                    "补件缺少某脚",
                )
            for n in original["devices"][ref]["pins"]:
                damage(["devices", ref, "pins", n], "已接线补件被改接", "UNRELATED")
    if entry.get("draft_checks", 0) >= 3:
        for i, run in enumerate(original["model_reviews"]):
            if run["status"] == "skipped" or run.get("draft_checks", 0) < 3:
                continue
            base = ["model_reviews", i]
            for field in ("provider", "model", "input_digest", "usage"):
                damage([*base, field], "缺少复核回执 " + field)
            for field in ("stage", "status", "provider", "requested", "returned"):
                damage([*base, "usage", 0, field], "复核回执不符 " + field, "INVALID")
            for field in ("input_tokens", "output_tokens", "elapsed_ms"):
                for invalid in (True, -1, 1.0):
                    damage([*base, "usage", 0, field], "复核用量不符 " + field, invalid)
            if run["status"] == "unavailable":
                for field in ("response", "compiled", "added_pulls", "local_edits"):
                    damage(
                        [*base, field],
                        "截断回复不能携带修订 " + field,
                        entry.get(field, {}),
                    )
                damage([*base, "reason"], "截断原因不符", "ok")
                damage([*base, "status"], "截断回复不能变成通过", "reviewed")
    if ports := entry.get("port_access"):
        prior = original_bill(original, entry)
        raw = prior["wiring_inputs"][-1]
        assert ports == port_access.inspect(prior, raw)
        applied = entry["response"]
        assert port_access.validate(ports, applied)
        damage([*last, "port_access"], "丢失接口纠正依据")
        for ref, site in ports.items():
            for key in site:
                damage([*last, "port_access", ref, key], "丢失接口复核字段 " + key)
            for side, path in site["pair"].items():
                for key in path:
                    damage(
                        [*last, "port_access", ref, "pair", side, key],
                        "数据极性或串阻改动",
                    )
            for pin in port_access.endpoints(site):
                part, number = pin.split(".")
                damage(
                    ["devices", part, "pins", number], "实际接口端点被替换", "INVALID"
                )
            damage(
                ["mechanical", ref], "误用原先的接口说明", site["access"] + " INVALID"
            )
            restricted = deepcopy(prior)
            restricted["description"] += "。这个 USB 口仅供电，不能接数据线。"
            constrained = port_access.inspect(restricted, raw)
            assert constrained[ref]["constrained"]
            try:
                port_access.validate(constrained, applied)
            except ValueError:
                count += 1
            else:
                raise AssertionError("用户明确限制数据功能后仍然仅修改了说明")
        for i, decision in enumerate(applied["port_decisions"]):
            for field, wrong in (
                ("minus", decision["plus"]),
                ("plus", decision["minus"]),
                ("decision", "power_only"),
                ("decision", "block"),
                ("ref", "INVALID"),
            ):
                altered = deepcopy(original)
                for obj in altered["model_reviews"][-1].values():
                    if isinstance(obj, dict) and "port_decisions" in obj:
                        obj["port_decisions"][i][field] = wrong
                check_again(altered, "接口复核决定与实接路径不同")
                count += 1
        groups = port_access.validate(ports, applied)
        for group in groups:
            for pin in group:
                changed = deepcopy(applied)
                for issue in changed["findings"]:
                    if issue["kind"] == "fix" and pin in issue["pins"]:
                        issue["pins"].remove(pin)
                try:
                    port_access.validate(ports, changed)
                except ValueError:
                    count += 1
                else:
                    raise AssertionError("遗漏正反插触点或主控端点")
    if facts := entry.get("misplaced_signals"):
        applied = entry["response"]
        bindings = signal_migration.verify_bindings(facts, applied, original)
        assert len(bindings) == len(facts["paths"]) > 0
        if facts.get("switch_inputs") and entry.get("draft_checks", 0) >= 52:
            before = original_bill(original, entry)
            raw = before["wiring_inputs"][-1]
            assert signal_migration.misplaced(before, raw) == facts
            for text in (
                "保持原接线",
                "指定 GPIO12",
                "固定物理脚 15",
                "必须接在第十脚",
                "只接第１２号焊盘",
                "管脚编号为二十一",
                "接在焊盘Ａ６",
                "只接ＰＡ９",
                "矩阵按键",
            ):
                restricted = {
                    **before,
                    "description": before["description"] + "。" + text,
                }
                assert not signal_migration.misplaced(restricted, raw), text
                count += 1
            for old, path in facts["paths"].items():
                info = path["input"]
                source = [*last, "misplaced_signals", "paths", old, "input"]
                for key in info:
                    damage([*source, key], "缺少独立操作支路的原始约束")
                for ref, part in info["protected"].items():
                    for number in part["pins"]:
                        damage(
                            ["devices", ref, "pins", number],
                            "保护端点被替换",
                            "INVALID",
                        )
                        damage(
                            [*source, "protected", ref, "pins", number],
                            "保护端点依据丢失",
                        )
                row = next(r for r in applied["rebind_signals"] if r["pin"] == old)
                target = row["target"]
                for wrong in (info["bias"], path["peer"], old):
                    changed = deepcopy(applied)
                    move = next(v for v in changed["rebind_signals"] if v["pin"] == old)
                    move["target"] = wrong
                    try:
                        signal_migration.bindings(facts, changed)
                    except ValueError:
                        count += 1
                    else:
                        raise AssertionError("按键迁移到了已占用或非数字脚")
                for field, wrong in (
                    ("active", int(info["pressed_net"] == "GND")),
                    ("role", path["retained"]),
                    ("role", path["role"] + "兼作输出"),
                    (
                        "role",
                        "按键输入，按下为高，松开为低"
                        if info["pressed_net"] == "GND"
                        else "按键输入，按下为低，松开为高",
                    ),
                ):
                    changed = deepcopy(applied)
                    edit = next(v for v in changed["changes"] if v["pin"] == target)
                    edit[field] = wrong
                    try:
                        signal_migration.bindings(facts, changed)
                    except ValueError:
                        count += 1
                    else:
                        raise AssertionError("错误的按键输入电平或用途仍被接受")
        for field in facts:
            damage([*last, "misplaced_signals", field], "错位声明缺少 " + field)
        for pin, path in facts["paths"].items():
            if entry.get("draft_checks", 0) >= 2:
                assert any(
                    pin in note and path["peer"] in note and path["net"] in note
                    for note in entry["local"]["issues"]
                )
                if path["retained"]:
                    assert original["signals"][pin]["role"] == path["retained"]
            for key in path:
                damage(
                    [*last, "misplaced_signals", "paths", pin, key],
                    "遗漏实查端点 " + key,
                )
        for i, row in enumerate(applied["rebind_signals"]):
            for field in row:
                for value in ([], {}, 1, False, "INVALID", row["peer"], row["pin"]):
                    if row[field] == value:
                        continue
                    altered = deepcopy(original)
                    for obj in altered["model_reviews"][-1].values():
                        if type(obj) is dict and "rebind_signals" in obj:
                            obj["rebind_signals"][i][field] = value
                    check_again(altered, "被改动的信号重分配 " + field)
                    count += 1
            for value in ("pin", "target", "peer"):
                r, n = row[value].split(".")
                damage(["devices", r, "pins", n], "声明脚与实际接线不符", "INVALID")
            damage(["signals", row["target"], "role"], "原信号语义丢失", "INVALID")
            if facts["paths"][row["pin"]]["retained"]:
                damage(["signals", row["pin"]], "原脚实际用途被丢弃")
        for change in ("重复声明", "漏项", "重复目标", "原始用途", "原脚缺少依据"):
            altered = deepcopy(original)
            for obj in altered["model_reviews"][-1].values():
                if type(obj) is not dict or "rebind_signals" not in obj:
                    continue
                rows = obj["rebind_signals"]
                if change == "重复声明":
                    rows.append(rows[0])
                elif change == "漏项":
                    rows.pop()
                elif change == "重复目标":
                    rows[0]["target"] = (
                        rows[-1]["target"] if len(rows) > 1 else rows[0]["pin"]
                    )
                elif change == "原始用途":
                    rows[0]["net"] = facts["paths"][rows[0]["pin"]]["before"]
                else:
                    for item in obj["findings"]:
                        if rows[0]["pin"] in item["pins"]:
                            item["pins"].remove(rows[0]["pin"])
            check_again(altered, change)
            count += 1
    if original["model_review_version"] >= 4 or original["review_inputs"][-1].get(
        "branch_checks"
    ):
        for status in ("skipped", "unavailable", "rejected"):
            damage([*last, "status"], "未通过复核的结果", status)
    if original["model_review_version"] >= 4:
        for field in (
            "branch_checks",
            "through_checks",
            "stage_checks",
            "size_checks",
            "receipt",
            "control_checks",
        ):
            damage(["review_inputs", -1, field], "缺少复核输入 " + field)
        for field in ("input_digest", "block_check", "bill_before"):
            damage([*last, field], "缺少复核证据 " + field)
    if entry.get("circuit_evidence"):
        for index, run in enumerate(original["model_reviews"]):
            if run["source"] != entry["source"] or run["status"] == "skipped":
                continue
            path = ["model_reviews", index]
            if "edit_scope" in run:
                damage([*path, "edit_scope"], "缺少原始改线边界")
                for key, values in run["edit_scope"].items():
                    damage([*path, "edit_scope", key], "缺少改线范围 " + key)
                    for pin in values:
                        damage(
                            [*path, "edit_scope", key, pin],
                            "错误可改端点或原网",
                            "INVALID",
                        )
            evidence = run["circuit_evidence"]
            point = [*path, "circuit_evidence"]
            damage(point, "缺失逐脚依据")
            for field in evidence:
                damage([*point, field], "漏项 " + field)
            for pin in evidence["standalone"]:
                damage([*point, "standalone", pin], "独立网络不符", "INVALID")
            for ref, pair in evidence["both_ends"].items():
                for pin in pair:
                    damage(
                        [*point, "both_ends", ref, pin], "无源件两端原网不符", "INVALID"
                    )
            for j, row in enumerate(evidence["required_changes"]):
                damage([*point, "required_changes", j], "漏报原端点")
                damage([*point, "required_changes", j, "before"], "错误原网", "INVALID")
                damage(
                    [*point, "required_changes"],
                    "重复端点",
                    [*evidence["required_changes"], row],
                )
            if "reviewed_feedback" in run:
                damage([*path, "reviewed_feedback"], "缺少上轮意见")
                damage([*path, "reviewed_feedback"], "非本轮退回意见", fingerprint({}))
            if "prior_wiring_gaps" in run:
                damage(
                    [*path, "prior_wiring_gaps", -1, 0],
                    "复核输入中此前接线缺口被改写",
                    "CHANGED",
                )
            if not (old := run.get("feedback")):
                continue
            damage([*path, "feedback"], "遗漏拒绝意见")
            # Also update the digest of the next review. Only evidence from the real
            # preceding answer may be presented as the model's own corrections.
            for key in (
                "previous_series",
                "previous_channels",
                "previous_fixes",
                "previous_nodes",
                "original_connections",
                "same_net",
                "invalid_changes",
                "rejected_selector_states",
                "rejected_keycaps",
                "rejected_add_pulls",
                "rejected_sample_states",
                "recheck_sources",
                "proposed_paths",
                "previous_open_pins",
                "previous_blocks",
                "reason",
                "rejected_changes",
                "instruction",
            ):
                if key not in old:
                    continue
                damaged = deepcopy(original)
                changed = damaged["model_reviews"][index]["feedback"]
                if key in ("reason", "instruction"):
                    if key == "instruction" and not run.get("feedback_checks"):
                        continue
                    changed[key] += "!"
                elif key in ("same_net", "original_connections"):
                    changed[key][next(iter(changed[key]))] = "INVALID"
                elif key == "rejected_changes":
                    if not run.get("feedback_checks"):
                        continue
                    if not changed[key]:
                        changed.pop(key)
                    else:
                        changed[key].pop()
                elif key == "previous_open_pins":
                    changed[key].pop("revisit")
                elif key in ("recheck_sources", "proposed_paths") and not changed[key]:
                    del changed[key]
                elif changed[key]:
                    changed[key].pop()
                else:
                    continue
                if index + 1 < len(original["model_reviews"]):
                    damaged["model_reviews"][index + 1]["reviewed_feedback"] = (
                        fingerprint(changed)
                    )
                check_again(damaged, "重算摘要后仍需核实原模型意见 " + key)
                count += 1
        for key in ("series_end_checks", "evidence_checks", "feedback_checks"):
            if key in original["review_inputs"][-1]:
                damage(["review_inputs", -1, key], "缺少复核输入 " + key)
    external = next(
        (
            row["maintenance"]
            for row in entry.get("strap_review", {}).values()
            if "maintenance" in row
        ),
        None,
    )
    if sample := (entry.get("shared_sample") or external):
        report = (
            [*last, "strap_review", sample["sample"], "maintenance"]
            if external
            else [*last, "shared_sample"]
        )
        damage(report, "丢失共网采样依据")
        damage(["review_inputs", -1, "shared_sample_checks"], "缺少下载共网检查版本")
        for field in sample:
            damage([*report, field], "丢失采样依据 " + field)
        states_path = [*answer, "sample_states"]
        states = entry["response"]["sample_states"]
        assert len(states) == 2 and {s["pin"] for s in states} == {
            sample["primary"],
            sample["sample"],
        }
        damage(states_path, "未推演采样情况")
        for i, row in enumerate(states):
            damage([*states_path, i], "遗漏采样脚")
            damage([*states_path, i], "重复采样脚", states[1 - i])
            for key in row:
                damage([*states_path, i, key], "采样表不完整 " + key)
            for key in ("released", "held"):
                damage([*states_path, i, key], "采样逻辑错误", 1 - row[key])
                damage([*states_path, i, key], "采样逻辑非整数", bool(row[key]))
            for key in ("bias", "switch"):
                damage([*states_path, i, key], "实际偏置或按键错误", states[1 - i][key])
        for i, row in enumerate(entry["response"]["changes"]):
            if row["pin"] == sample["sample"]:
                damage([*answer, "changes", i], "遗漏分离决定")
                damage(
                    [*answer, "changes", i, "pin"], "分离主下载脚", sample["primary"]
                )
                damage([*answer, "changes", i, "after"], "误标普通空脚", "NC")
        for i, finding in enumerate(entry["response"]["findings"]):
            if finding["kind"] == "fix" and sample["sample"] in finding["pins"]:
                damage(
                    [*answer, "findings", i, "pins"],
                    "未核对主下载脚",
                    [sample["sample"]],
                )
                damage(
                    [*answer, "findings", i, "action"],
                    "维护键动作说明与分离后实接不符",
                    finding["action"] + "按下仍同时拉低两脚",
                )
    if states := entry.get("state_entries"):
        damage(["review_inputs", -1, "state_checks"], "撤销状态入口复核")
        damage(["review_inputs", -1, "state_checks"], "状态版本错误", True)
        damage([*last, "state_entries"], "遗漏原动作入口")
        for index, row in states.items():
            base = [*last, "state_entries", index]
            damage([*base, "after_ms"], "错误的计时长度", row["after_ms"] + 1)
            damage([*base, "lit"], "错误的点亮状态", ["UNBOUND"])
            for i in range(len(row["entered_by"])):
                damage([*base, "entered_by", i], "遗漏动作表入口")
    if original["model_review_version"] >= 5 and entry.get("compiled"):
        before = original_bill(original, entry)
        raw = before["wiring_inputs"][-1]
        if model_review.single_nets(raw):
            fixes = model_review.repair_groups(before, raw)
            for group in (branch_review.USB, signal_migration.CONTROL_PAIR):
                if not (delta := fixes.get(group)):
                    continue
                selected = {
                    e["pin"]: [e["before"], e["after"]]
                    for e in entry["response"]["changes"]
                    if e["pin"] in delta
                }
                if not selected:
                    continue
                require(selected == delta, "未保留整组实际修订")
                for i, edit in enumerate(entry["response"]["changes"]):
                    if edit["pin"] in delta:
                        damage([*answer, "changes", i], "遗漏成对移接端点")
                        damage(
                            [*answer, "changes", i, "active"],
                            "更改有效电平",
                            int(edit["active"] == 0),
                        )
                        damage([*answer, "changes", i, "after"], "脱离原支路", "GND")
                if group == signal_migration.CONTROL_PAIR:
                    for reason in (
                        "保持原接线",
                        "禁止改线",
                        "要求矩阵",
                        "指定脚位",
                        "active-low",
                        "do not change",
                        "需要开漏",
                        "只能常闭",
                    ):
                        locked = {
                            **before,
                            "description": before["description"] + "。" + reason,
                        }
                        require(
                            not signal_migration.control_pair(locked, raw),
                            "未保护用户的连接约束",
                        )
                        count += 1
                    for i, signal in enumerate(raw["signals"]):
                        if signal["pin"] in selected:
                            partial = deepcopy(raw)
                            partial["signals"].pop(i)
                            require(
                                not (
                                    selected.keys()
                                    & signal_migration.control_pair(
                                        before, partial
                                    ).keys()
                                ),
                                "未保留双侧声明",
                            )
                            count += 1
    if facts := entry.get("voice_review"):
        damage(["review_inputs", -1, "voice_checks"], "删除短音表复核版本")
        damage(["review_inputs", -1, "voice_checks"], "短音表版本错误", True)
        damage(["voice_history", -1], "原始空短音表被覆盖", original["voices"])
        damage([*last, "voice_review"], "遗漏操作键证据")
        for field in facts:
            damage([*last, "voice_review", field], "操作件依据 " + field)
        for i, row in enumerate(entry["response"]["voices"]):
            damage([*answer, "voices", i], "缺少操作键")
            damage(
                [*answer, "voices", i, "key"],
                "误用维护键",
                (facts["service"] or ["UNKNOWN"])[0],
            )
            damage(["voices", i, "name"], "更改最终按键名称", row["name"] + "!")
            damage([*answer, "voices", i, "duration_ms"], "非法时长", -1)
    if facts := entry.get("open_channel"):
        damage(["review_inputs", -1, "vacant_checks"], "撤销空接支路检查")
        damage(["review_inputs", -1, "vacant_checks"], "空接支路版本错误", True)
        damage([*last, "open_channel"], "遗漏空接支路依据")
        for k in facts:
            damage([*last, "open_channel", k], "空接支路依据 " + k)
        for ref, item in facts["vacant_passives"].items():
            for k in item:
                damage(
                    [*last, "open_channel", "vacant_passives", ref, k], "空接器件 " + k
                )
            for n in item["pins"]:
                damage(["devices", ref, "pins", n], "空接器件改网", "INVALID")
        for i, edit in enumerate(entry["response"]["changes"]):
            if edit["pin"] in output_review.open_pins(facts):
                damage([*answer, "changes", i], "遗漏单侧空接端点")
                damage([*answer, "changes", i, "before"], "冒用已接端点", "GND")
                damage([*answer, "changes", i, "after"], "误接其他支路", "GND")
    if claims := entry.get("indicator_claims"):
        damage([*last, "indicator_claims"], "遗漏指示灯原始电平声明")
        damage([*answer, "indicator_levels"], "遗漏指示灯点亮决策")
        for i, decision in enumerate(entry["response"]["indicator_levels"]):
            ref = decision["ref"]
            pin = decision["pin"]
            for key in claims[ref]:
                damage([*last, "indicator_claims", ref, key], "原始点亮声明缺项 " + key)
            base = [*answer, "indicator_levels", i]
            damage(base, "遗漏指示灯电平判断")
            for key in decision:
                damage([*base, key], "电平判断缺项 " + key)
            damage([*base, "active"], "点亮电平相反", 1 - decision["active"])
            damage([*base, "active"], "用布尔值代替点亮电平", bool(decision["active"]))
            damage([*base, "series"], "误用其他灯电阻", "WRONG")
            damage([*base, "pin"], "控制脚变成灯脚", ref + ".1")
            damage(
                [*base, "decision"],
                "错误变更电平",
                "keep" if decision["decision"] == "correct" else "correct",
            )
            if decision["decision"] == "correct":
                damage(
                    ["signals", pin, "role"],
                    "恢复已被纠正的点亮声明",
                    claims[ref]["role"],
                )
    if facts := entry.get("declared_io"):
        damage([*last, "declared_io"], "遗漏原声明和限流依据")
        for group, rows in facts.items():
            for ref, row in rows.items():
                for key in row:
                    damage(
                        [*last, "declared_io", group, ref, key],
                        "原声明或限流证据缺失 " + key,
                    )
        if "lamp_response" in entry:
            path = [*last, "lamp_response"]
            damage(path, "缺失模型原始灯脚决策")
            for i, route in enumerate(entry["lamp_response"]["lamp_routes"]):
                base = [*path, "lamp_routes", i]
                damage(base, "遗漏单灯决策")
                for key in route:
                    damage([*base, key], "遗漏灯极性或控制依据 " + key)
                damage([*base, "cathode_net"], "两脚短接", route["anode_net"])
                damage([*base, "controller"], "替换灯控制端", route["anode_pin"])
    if branches := entry.get("indicator_branches"):
        damage([*last, "indicator_branches"], "遗漏指示灯原始接线")
        for ref, fact in branches.items():
            for field in fact:
                damage([*last, "indicator_branches", ref, field], "指示灯依据 " + field)
            for pin in fact["terminals"]:
                part, num = pin.split(".")
                damage(["devices", part, "pins", num], "指示灯焊盘改网", "WRONG")
        if entry.get("draft_checks", 0) >= 17:
            raw = [*last, "indicator_response"]
            damage(raw, "遗漏指示灯成组决策")
            for i, row in enumerate(entry["indicator_response"]["indicator_nodes"]):
                path = [*raw, "indicator_nodes", i]
                damage(path, "遗漏支路原始决策")
                for k in row:
                    damage([*path, k], "指示灯缺少原始记录 " + k)
                if "route" in row:
                    from alece import indicator_review

                    options = {
                        g["node"]: [r["route"] for r in g["routes"]]
                        for g in indicator_review.routes(branches)
                    }
                    for node, routes in options.items():
                        for route in routes:
                            if route != row["route"]:
                                damage(
                                    [*path, "route"],
                                    "跨支路选路"
                                    if node != row["node"]
                                    else "替换原模型选路",
                                    route,
                                )
                    damage([*path, "active"], "颠倒点亮电平", 1 - row["active"])
                    damage([*path, "fixed_net"], "改动固定供电端", row["node"])
                    damage(path, "增加未约定脚号", {**row, "fixed_move": "WRONG"})
                for end in () if "route" in row else ("control", "fixed"):
                    damage(
                        [*path, end + "_keep"], "重复保留与移动端", row[end + "_move"]
                    )
                damage([*path, "reason"], "替换指示灯复核理由", "改写")
                if "upper_ua" in row:
                    damage([*path, "upper_ua"], "错误电流上界", row["upper_ua"] - 1)
                    damage(
                        [*path, "upper_ua"],
                        "电流上界必须为整数",
                        float(row["upper_ua"]),
                    )
                damage([*path, "node"], "指示灯越界中间网络", "GND")
                if "fixed_move" in row:
                    bad = {
                        **row,
                        "fixed_keep": row["fixed_move"],
                        "fixed_move": row["fixed_keep"],
                    }
                    damage(path, "保留同一器件两端", bad)
            for i, change in enumerate(entry["response"]["changes"]):
                if any(change["pin"] in f["terminals"] for f in branches.values()):
                    damage([*answer, "changes", i], "漏改指示灯端点")
                    damage(
                        [*answer, "changes", i, "after"],
                        "指示灯端点改到同网",
                        change["before"],
                    )
    if facts := entry.get("coupling_review"):
        damage(["review_inputs", -1, "pair_checks"], "撤销成对隔直复核")
        damage(["review_inputs", -1, "pair_checks"], "成对复核版本错误", True)
        for k in ("coupling_review", "coupling_response"):
            damage([*last, k], "缺少成对修订 " + k)
        for key, fact in facts.items():
            for field in fact:
                damage([*last, "coupling_review", key, field], "隔直端点依据 " + field)
            for pin in fact["terminals"]:
                ref, n = pin.split(".")
                damage(["devices", ref, "pins", n], "隔直端点改网", "INVALID")
        for i, group in enumerate(entry["coupling_response"]["coupling_nodes"]):
            base = [*last, "coupling_response", "coupling_nodes", i]
            if entry.get("draft_checks", 0) >= 3:
                path = facts[group["node"]]
                assert path["trace_terminals"] is True
                (check,) = branch_review.proposed_paths(facts, [group])
                assert not check["faults"]
                for keep, move, net in (
                    ("capacitor_source_pin", "capacitor_pin", "source_net"),
                    ("resistor_load_pin", "resistor_pin", "load_net"),
                ):
                    assert check["proposed"][group[keep]] == path[net]
                    assert check["proposed"][group[move]] == group["node"]
                    damage([*base, keep], "保留端与移动端相同", group[move])
                    broken = {**group, move: group[keep]}
                    (bad,) = branch_review.proposed_paths(facts, [broken])
                    assert bad["faults"]
            damage(base, "遗漏隔直配对")
            for k in group:
                damage([*base, k], "隔直决策丢失 " + k)
            damage([*base, "capacitor_pin"], "隔直两端重复", group["resistor_pin"])
    if facts := entry.get("through_review"):
        for key in ("through_response", "through_review"):
            damage([*last, key], "缺少原始通道记录 " + key)
        for field in facts:
            damage([*last, "through_review", field], "缺少实查保护依据 " + field)
        if facts.get("open_series"):
            path = [*last, "through_response", "series_paths"]
            legs = entry["through_response"]["series_paths"]
            assert len(legs) == 2 and len(facts["open_series"]) == len(legs)
            damage(path, "遗漏断路串阻关联决定")
            for i, leg in enumerate(legs):
                other = legs[1 - i]
                damage([*path, i], "遗漏串阻")
                damage([*path, i], "重复串阻", other)
                for k in leg:
                    damage([*path, i, k], "遗漏串阻决策依据 " + k)
                for k in (
                    "series",
                    "controller_pin",
                    "controller_net",
                    "connector_pin",
                    "connector_net",
                ):
                    damage([*path, i, k], "串阻颠倒极性 " + k, other[k])
                damage(
                    [*path, i, "connector_net"], "串阻两端同网", leg["controller_net"]
                )
                damage([*path, i, "connector_pin"], "重复保留端", leg["controller_pin"])
                damage([*path, i, "controller_pin"], "交换串阻脚", leg["connector_pin"])
                damage([*path, i, "role"], "无依据", " ")
                damage(
                    [*last, "through_review", "open_series", leg["connector_pin"]],
                    "篡改串阻原网",
                    "INVALID",
                )
        replies = [*last, "through_response", "through_channels"]
        groups = entry["through_response"]["through_channels"]
        assert len(groups) == len(facts["continuity"]) == 2
        for index, group in enumerate(groups):
            other = groups[1 - index]
            damage([*replies, index], "缺少保护组")
            damage([*replies, index], "重复保护组", other)
            damage([*replies, index, "after"], "两组同网", other["after"])
            damage(
                [*replies, index, "after"],
                "通道跨过串阻",
                facts["branches"][index]["controller_net"],
            )
            damage([*replies, index, "terminals"], "内部直通组错误", other["terminals"])
            damage([*replies, index, "nets_before", 0], "通道原始网络错误", "INVALID")
            damage([*replies, index, "role"], "通道说明丢失", "")
            for name in facts["branches"][index]:
                damage(
                    [*last, "through_review", "branches", index, name],
                    "通道端点依据 " + name,
                )
            series = facts["branches"][index]["series"]
            damage(["devices", series, "nominal"], "改变串阻值", "10kΩ")
            damage(["devices", series, "code"], "改变串阻料号", "C000")
        damage(
            [*last, "through_response", "changes"],
            "重复提交逐脚修订",
            entry["response"]["changes"],
        )
        damage(["devices", facts["ref"], "code"], "更换保护器件", "C000")
        damage(["devices", facts["ref"], "pins", "5"], "保护电源接错", "GND")
        count += check_protected_paths(original, entry)
    for i, added in enumerate(entry.get("added_pulls", [])):
        if origin := added.get("origin"):
            for key in origin:
                damage([*last, "added_pulls", i, "origin", key], "新增采样依据 " + key)
            damage(["review_inputs", -1, "independent_bias"], "撤销采样脚独立复核")
            damage(["review_inputs", -1, "independent_bias"], "复核版本不是整数", True)
    if facts := entry.get("rail_review"):
        rails = [*last, "rail_review"]
        for field in facts:
            damage([*rails, field], "供电依据 " + field)
        for name in facts["rails"]:
            for field in ("v", "source"):
                damage([*rails, "rails", name, field], "供电来源 " + field)
        for pin, branch in facts["branches"].items():
            row = [*rails, "branches", pin]
            for field in branch:
                damage([*row, field], "局部支路 " + field)
            for ref, cap in branch["shunts"].items():
                for field in cap:
                    damage([*row, "shunts", ref, field], "实测电容 " + field)
                for n in original["devices"][ref]["pins"]:
                    damage(["devices", ref, "pins", n], "改变局部电容端点", "INVALID")
            for index, change in enumerate(entry["response"]["changes"]):
                if (
                    change["pin"] == pin
                    or change["pin"].split(".")[0] in branch["shunts"]
                ):
                    damage([*answer, "changes", index], "删除单个供电端点")
                    damage([*answer, "changes", index, "after"], "错误供电电压", "GND")
        for req in (
            "模拟电源独立供电",
            "使用磁珠隔离",
            "keep separate rails",
            "不要改线",
        ):
            damage(["description"], "改变供电约束", original["description"] + " " + req)
    if "branch_isolation" in entry:
        damage([*last, "branch_isolation"], "支路复核回执丢失")
        damage(["review_inputs", -1, "branch_isolation"], "支路复核原始版本丢失")
    if direct := entry.get("direct_selector"):
        for field in direct:
            damage([*last, "direct_selector", field], "撤回依据 " + field)
        for field in entry["response"]["selector_decision"][0]:
            changed = deepcopy(original)
            for name in (
                "response",
                "through_response",
                "coupling_response",
                "indicator_response",
                "lamp_response",
                "split_findings",
            ):
                if reply := changed["model_reviews"][-1].get(name):
                    reply["selector_decision"][0][field] = False
            check_again(changed, "选址决定 " + field)
            count += 1
        if alias := direct.get("alias"):
            for field in alias:
                damage(
                    [*last, "direct_selector", "alias", field],
                    "遗漏选址别名物料 " + field,
                )
            damage(["instances", alias["ref"]], "复用别名电阻位号", alias["code"])
            damage([*answer, "selector_decision", 1], "未提交第二个撤回决定")
            for field in entry["response"]["selector_decision"][1]:
                damage(
                    [*answer, "selector_decision", 1, field], "未核实别名选址 " + field
                )
            before = original_bill(original, entry)
            original_wiring = before["wiring_inputs"][-1]
            require(
                selector_review.inspect(before, original_wiring) == direct,
                "无法还原选址别名",
            )
            for defect in (
                "role",
                "duplicate",
                "tap",
                "supply",
                "signal",
                "access",
                "block",
                "requested",
                "purpose",
            ):
                trial = deepcopy(before)
                wiring = trial["wiring_inputs"][-1]
                assigned = trial["assignments"][alias["index"]]
                row = next(r for r in wiring["connections"] if r["ref"] == alias["ref"])
                if defect == "role":
                    assigned["reason"] += "，兼作模式切换"
                elif defect == "duplicate":
                    trial["assignments"].append(deepcopy(assigned))
                elif defect == "tap":
                    wire = next(
                        r for r in wiring["connections"] if r["ref"] == direct["ref"]
                    )
                    wire["nets"] = [
                        s.split("=")[0] + "=" + alias["isolated_net"]
                        if s.endswith("=" + direct["rail"])
                        else s
                        for s in wire["nets"]
                    ]
                elif defect == "supply":
                    row["nets"] = [
                        s.replace("=" + direct["rail"], "=GND") for s in row["nets"]
                    ]
                elif defect == "signal":
                    wiring["signals"].append(
                        {"pin": next(iter(alias["terminals"])), "role": "test"}
                    )
                elif defect == "access":
                    wiring["mechanical"].append(
                        {"ref": alias["ref"], "access": "外部可调"}
                    )
                elif defect == "block":
                    assigned["block"] += 1
                elif defect == "requested":
                    trial["description"] += "。保留" + alias["ref"]
                else:
                    trial["description"] += "。" + alias["bit"] + "不可改"
                require(
                    not selector_review.inspect(trial, wiring).get("alias"),
                    "仍接受选址别名 " + defect,
                )
                count += 1
        for pin in (direct["address"]["pin"], *direct["bus_pins"]):
            ref, n = pin.split(".")
            damage(["devices", ref, "pins", n], "改变选址或实际总线", "INCORRECT")
        for req in (
            "不要删电阻",
            "保持接线不变",
            "保留这个地址",
            "保留全部物料",
            "do not change wiring",
            direct["ref"],
        ):
            damage(
                ["description"], "改变用户硬约束", original["description"] + " " + req
            )
        damage(
            ["electrical_review", "addresses", 0, "address"],
            "地址类型冒充",
            float(entry["response"]["selector_decision"][0]["address_7bit"]),
        )
        damage(["instances", direct["ref"]], "复用已撤回位号", direct["code"])
    for pin, fact in entry.get("strap_review", {}).items():
        for field in fact:
            damage([*last, "strap_review", pin, field], "专用采样 " + field)
        damage(["devices", fact["pull"], "nominal"], "改变偏置阻值", "1kΩ")
        if fact.get("usb"):
            for index in range(len(fact["usb"]["links"])):
                damage(
                    [*last, "strap_review", pin, "usb", "links", index],
                    "删除调试路径端点",
                )
            damage(["hardware", "topology"], "只有下载没有调试", "USB 仅下载")
        for index, change in enumerate(entry["response"]["changes"]):
            if change["pin"] in (pin, fact.get("ground"), fact["terminal"]):
                damage([*answer, "changes", index], "遗漏启动偏置")
                damage([*answer, "changes", index, "after"], "采样脚接错", "GND")
        changed = deepcopy(original)
        changed["signals"][pin] = next(iter(changed["signals"].values()))
        check_again(changed, "启动采样脚误作普通输入")
        count += 1
    if stage := entry.get("stage_review"):
        for field in stage["binding"]:
            damage([*last, "stage_review", "binding", field], "输出链证据 " + field)
        proposal = entry["response"]["output_stage"][0]
        for field in proposal:
            damage([*answer, "output_stage", 0, field], "放大级复核 " + field)
        for field, value in (
            ("left", proposal["right"]),
            ("implementation", "separate"),
            ("implementation", "unresolved"),
            ("reason", "不明"),
            ("verification", "没有实测条件"),
            ("jack", proposal["ref"]),
        ):
            damage(
                [*answer, "output_stage", 0, field], "改变放大级决定 " + field, value
            )
        for field in original["electrical_review"]["output_revision"]:
            damage(
                ["electrical_review", "output_revision", field], "旧方案差异 " + field
            )
        for request in (
            "需要外置功放",
            "分立耳放",
            "独立耳机放大器",
            "独立的放大器",
            "独立声道",
            "需要两副耳机",
            "32欧负载",
            "use an external amp",
            "dedicated headphone amplifier",
        ):
            damage(
                ["description"], "改变输出要求", original["description"] + " " + request
            )
    return count


def check_contact_evidence(record, entry):
    """Change physical facts on copies and check without relying on a record digest."""
    count = 0
    draft = original_bill(record, entry)
    raw = draft["wiring_inputs"][-1]
    items = electrical.inventory(record, record["catalog"])
    parts = {p["ref"]: p for p in items}

    def reject(fn, *args):
        try:
            fn(*args)
        except ValueError:
            return 1
        raise AssertionError("物理端点副本变化未拦截 " + fn.__name__)

    def extra_load(net):
        copy = deepcopy(items)
        spare = next(
            p
            for p in copy
            if not p["ref"].startswith("U")
            and net not in p["pins"].values()
            and p.get("nominal", "").endswith("Ω")
        )
        spare["pins"][next(iter(spare["pins"]))] = net
        return copy

    if sample := entry.get("shared_sample"):
        assert shared_sample.inspect(draft, raw, existing=True) == sample
        link = shared_sample.check(sample, items, record["signals"])
        assert link["primary"] in link["ends"] and link["sample"] not in link["ends"]
        count += reject(
            shared_sample.check, sample, extra_load(link["net"]), record["signals"]
        )
        for pin in (sample["sample"], sample["primary"], *sample["terminals"]):
            changed = deepcopy(parts)
            ref, n = pin.split(".")
            changed[ref]["pins"][n] = "ALTERED"
            count += reject(
                shared_sample.check, sample, list(changed.values()), record["signals"]
            )
        for pin in (sample["sample"], sample["primary"]):
            count += reject(
                shared_sample.check, sample, items, set(record["signals"]) | {pin}
            )
        for text in (
            "保持原接线",
            "外接下拉",
            "测试点",
            "复用",
            "禁止改线",
            "指定接线",
            "共用下载",
            "test point",
        ):
            assert not shared_sample.inspect(
                {**draft, "description": text}, raw, existing=True
            )
            count += 1
        for pin in (sample["primary"], sample["sample"], *sample["terminals"]):
            for net in ("NC", "GND", sample["rail"], sample["before"], "INVALID"):
                if net != model_review.pins(raw)[pin]:
                    changed = branch_review.project_contacts(raw, {pin: (None, net)})
                    assert not shared_sample.inspect(draft, changed, existing=True)
                    count += 1
        for code in sample["codes"].values():
            changed = deepcopy(draft)
            row = next(r for r in changed["catalog"] if r["part"]["code"] == code)
            row["identity_verified"] = False
            assert not shared_sample.inspect(changed, raw, existing=True)
            count += 1
    for pin, fact in entry.get("strap_review", {}).items():
        if not (branch := fact.get("maintenance")):
            continue
        facts, edits = strap_review.inspect(draft, raw)
        assert facts == {pin: fact} and set(edits) == {pin, fact["terminal"]}
        path = strap_review.maintenance_check(entry, fact, items, record["signals"])
        involved = {pin, branch["primary"], *branch["terminals"]}
        for contact in involved:
            for net in ("NC", "GND", branch["rail"], branch["before"], "UNRELATED"):
                if net != model_review.pins(raw)[contact]:
                    altered = branch_review.project_contacts(
                        raw, {contact: (None, net)}
                    )
                    assert not strap_review.inspect(draft, altered)[1]
                    count += 1
            changed = deepcopy(raw)
            changed["signals"].append({"pin": contact, "role": "input"})
            assert not strap_review.inspect(draft, changed)[1]
            count += 1
        roles = [branch["switch"], branch["pull"]]
        if kept := branch.get("primary_pull"):
            roles.append(kept)
            assert kept == path["pull"] and kept != branch["pull"]
            assert not set(path["ends"]).intersection(entry["compiled"])
            assert not set(record["signals"]).intersection(involved)
            for ref in (kept, branch["pull"]):
                changed = deepcopy(draft)
                role = next(g for g in changed["assignments"] if g["refs"] == [ref])
                role["reason"] = (
                    branch["primary_role"] if ref != kept else branch["original_role"]
                )
                assert not strap_review.inspect(changed, raw)[1]
                count += 1
            changed = deepcopy(draft)
            changed["review_inputs"][-1]["draft_checks"] = 42
            assert not strap_review.inspect(changed, raw)[1]
            count += 1
            changed = deepcopy(raw)
            next(m for m in changed["mechanical"] if m["ref"] == branch["switch"])[
                "access"
            ] += "兼作玩家按键"
            assert not strap_review.inspect(draft, changed)[1]
            count += 1
            for contact in (pin, branch["primary"]):
                altered = deepcopy(entry)
                state = next(
                    row
                    for row in altered["response"]["sample_states"]
                    if row["pin"] == contact
                )
                state["held"] = 1 - state["held"]
                count += reject(
                    strap_review.maintenance_check,
                    altered,
                    fact,
                    items,
                    record["signals"],
                )
        for ref in roles:
            for note in ("兼用", "测试点", "共用", "optional", "备用", " user key"):
                altered = deepcopy(draft)
                group = next(g for g in altered["assignments"] if g["refs"] == [ref])
                group["reason"] += note
                assert not strap_review.inspect(altered, raw)[1]
                count += 1
        for note in (
            "保持原接线",
            "共用下载键",
            "指定引脚",
            "test point",
            "保持原下拉",
        ):
            assert not strap_review.inspect({**draft, "description": note}, raw)[1]
            count += 1
        for terminal in (*involved, path["pull"] + ".1", path["pull"] + ".2"):
            changed = deepcopy(parts)
            ref, n = terminal.split(".")
            changed[ref]["pins"][n] = "UNRELATED"
            count += reject(strap_review.verify, entry, {**record, "devices": changed})
            count += reject(
                strap_review.maintenance_check,
                entry,
                fact,
                items,
                set(record["signals"]) | {terminal},
            )
        count += reject(
            strap_review.maintenance_check,
            entry,
            fact,
            extra_load(path["net"]),
            record["signals"],
        )
        supply = supply_review.observe(draft, raw)
        if "nominal_from_assignments" in supply:
            for ref in supply["nominal_from_assignments"]:
                for suffix in ("禁用", " 9V", "电池", "备用"):
                    changed = deepcopy(draft)
                    group = next(
                        g for g in changed["assignments"] if g["refs"] == [ref]
                    )
                    group["reason"] += suffix
                    assert not supply_review.observe(changed, raw)
                    assert not strap_review.inspect(changed, raw)[1]
                    count += 2
            for contact in (*supply["source_pins"], *supply["load_pins"]):
                changed = branch_review.project_contacts(
                    raw, {contact: (None, "UNRELATED")}
                )
                assert not supply_review.observe(draft, changed)
                count += 1
    if direct := entry.get("direct_selector"):
        assert selector_review.inspect(draft, raw) == direct
        assert model_review.bill_digest(draft) == entry["bill_before"]
        for note in (
            " 保留",
            " 上拉时钟",
            " 另作限流",
            " 或开关",
            " 兼作测试点",
            " and reset",
        ):
            copy = deepcopy(draft)
            copy["assignments"][direct["index"]]["reason"] += note
            assert not selector_review.inspect(copy, raw)
            count += 1
        for pin in (
            *direct["terminals"],
            direct["address"]["pin"],
            *direct["bus_pins"],
        ):
            altered = branch_review.project_contacts(raw, {pin: (None, "NC")})
            assert not selector_review.inspect(draft, altered), pin
            count += 1
        if (isolation := entry.get("strap_review")) and all(
            row["kind"].startswith("separate_") for row in isolation.values()
        ):
            facts, edits = strap_review.inspect(draft, raw)
            assert isolation == facts and len(edits) == 4
            for pin, row in isolation.items():
                for terminal in (pin, row["terminal"], row["fixed"]):
                    changed = branch_review.project_contacts(
                        raw, {terminal: (None, "NC")}
                    )
                    assert not strap_review.inspect(draft, changed)[1]
                    count += 1
                for claim in (
                    "共用按键",
                    "备用",
                    "外接",
                    "兼作调试口",
                    " also user button",
                ):
                    changed = deepcopy(draft)
                    role = next(
                        r for r in changed["assignments"] if r["refs"] == [row["pull"]]
                    )
                    role["reason"] += claim
                    assert not strap_review.inspect(changed, raw)[1]
                    count += 1
                for value in (row["sampled"], entry["compiled"][pin]):
                    changed = branch_review.project_contacts(
                        raw, {next(iter(direct["terminals"])): (None, value)}
                    )
                    assert not strap_review.inspect(draft, changed)[1]
                    count += 1
    if passive := entry.get("passive_review"):
        assert model_review.bill_digest(draft) == entry["bill_before"]
        assert open_passives.inspect(draft, raw, existing=True) == passive
        link = open_passives.verified(passive, items, record["signals"])
        owner, pad = passive["address"]["pin"].split(".")
        for net in [
            link["net"],
            *(electrical.named(parts[owner])[k] for k in passive["address"]["bus"]),
        ]:
            count += reject(
                open_passives.verified, passive, extra_load(net), record["signals"]
            )
        changed = deepcopy(parts)
        changed[owner]["pins"][pad] = (
            link["rail"] if link["address_net"] == "GND" else "GND"
        )
        count += reject(
            open_passives.verified, passive, list(changed.values()), record["signals"]
        )
        changed = deepcopy(passive)
        changed["address"]["source"] = ""
        count += reject(open_passives.verified, changed, items, record["signals"])
        for key in ("open", "fixed"):
            count += reject(
                open_passives.verified,
                passive,
                items,
                set(record["signals"]) | {passive[key]},
            )
        damaged = deepcopy(draft)
        damaged["description"] += " 保留原地址选择电阻，不能改动。"
        assert not open_passives.inspect(damaged, raw, existing=True)
        count += 1
        for note in raw["issues"]:
            if open_passives.obsolete(passive, note):
                for risk in (
                    "另需测量温升",
                    "上电时可能出现浪涌",
                    "Check inrush current",
                    "C99.1 未接",
                    "c99.1 未接",
                    owner.lower() + ".99未接",
                    "另有ES9999 未连接",
                    "极性需要确认",
                    "另有发热",
                    "还有独立要求。",
                ):
                    assert not open_passives.obsolete(
                        passive, note.rstrip("。") + "，" + risk
                    ), risk
                    count += 1
    if reset := entry.get("reset_contact"):
        facts, delta = endpoint_review.reset_contact(draft, raw, existing=True)
        assert facts == reset and delta
        # Reconstruct the two node identities from the physical circuit. A
        # normalized label can be shorter or have a collision-free NET_* alias.
        link = endpoint_review.check_reset(reset, items)
        names = {reset["net"]: link["net"]}
        if branch := reset.get("series"):
            names[branch["node"]] = link["contact_net"]
            assert len(set(names.values())) == len(names) == 2
        submitted = entry["response"]["changes"]
        original = model_review.pins(raw)
        for pin, (old, new) in delta.items():
            (change,) = [row for row in submitted if row["pin"] == pin]
            assert original[pin] == change["before"] == old
            assert change["after"] == new and change["active"] == -1
            owner, number = pin.split(".")
            compiled = names[new]
            assert entry["compiled"][pin] == compiled == parts[owner]["pins"][number]
            assert record["wiring_history"][-1]["pins"][pin] == compiled
            assert pin in link["ends" if compiled == link["net"] else "contact_ends"]
        if "divider" in reset.get("series", {}):
            assert set(delta) == set(link["contact_ends"])
            assert any(
                finding["kind"] == "fix"
                and {reset["sample"], *delta} <= set(finding["pins"])
                for finding in entry["response"]["findings"]
            )
        count += reject(endpoint_review.check_reset, reset, extra_load(link["net"]))
        changed = deepcopy(parts)
        for pin in delta:
            owner, number = pin.split(".")
            changed[owner]["pins"][number] = "GND"
            count += reject(endpoint_review.check_reset, reset, list(changed.values()))
        if branch := reset.get("series"):
            count += reject(
                endpoint_review.check_reset, reset, extra_load(link["contact_net"])
            )
            for ref in (branch["resistor"], branch["pull"], branch["capacitor"]):
                for field in ("nominal", "code", "footprint"):
                    changed = deepcopy(parts)
                    changed[ref][field] = "unverified"
                    count += reject(
                        endpoint_review.check_reset, reset, list(changed.values())
                    )
                changed = deepcopy(parts)
                before = changed[ref]["pins"]
                changed[ref]["pins"] = {"1": before["2"], "2": before["1"]}
                count += reject(
                    endpoint_review.check_reset, reset, list(changed.values())
                )
            for suffix in ("延时电路按原图", "上电时序按我的要求", "Keep this RC"):
                damaged = deepcopy(draft)
                damaged["description"] += suffix
                assert not any(
                    endpoint_review.reset_contact(damaged, raw, existing=True)
                )
                count += 1
        for kind in ("user", "purpose", "assignment", "mechanical", "voice", "program"):
            damaged = deepcopy(draft)
            ref = reset["switch"]
            edited = damaged["wiring_inputs"][-1]
            if kind == "user":
                damaged["description"] += " 不要改复位接线。"
            elif kind == "purpose":
                next(row for row in damaged["assignments"] if ref in row["refs"])[
                    "reason"
                ] += " 兼作长按操作"
            elif kind == "assignment":
                next(row for row in damaged["assignments"] if ref in row["refs"])[
                    "reason"
                ] = ""
            elif kind == "mechanical":
                next(row for row in edited["mechanical"] if row["ref"] == ref)[
                    "access"
                ] = "普通按键"
            elif kind == "voice":
                if not damaged.get("voice_history") or not damaged["voice_history"][-1]:
                    continue
                damaged["voice_history"][-1][0]["key"] = ref
            else:
                damaged["review_inputs"][-1]["program"] = [{"events": [{"key": ref}]}]
            assert not any(
                endpoint_review.reset_contact(damaged, edited, existing=True)
            ), kind
            count += 1
    if facts := entry.get("board_declarations"):
        assert endpoint_review.inspect(draft, raw) == facts
        for pin in facts:
            broken = deepcopy(raw)
            next(row for row in broken["signals"] if row["pin"] == pin)["role"] += (
                " 兼作用户控制"
            )
            assert not endpoint_review.inspect(draft, broken)
            count += 1
        for idx, row in enumerate(entry["response"]["physical_signals"]):
            changed = deepcopy(entry["response"]["physical_signals"])
            changed[idx]["controller"] = next(
                pin for pin in record["signals"] if pin != row["controller"]
            )
            count += reject(
                endpoint_review.verify,
                facts,
                changed,
                items,
                electrical.repair_catalog(record["catalog"]),
                record["signals"],
            )
        for note in raw["issues"]:
            if model_review.corrected_open_list(record, record, note):
                assert not model_review.corrected_open_list(
                    record, record, note + " 启动前需重新测量。"
                )
                count += 1
    return count


def check_open_decisions(original, entry, check_again):
    """Corrupt copies of the actual reply and all derived views together."""
    if not entry.get("terminal_checks"):
        return 0
    count = 0
    for key in ("model_reviews", "review_inputs"):
        for value in (None, True, 1.0, 0, 2):
            changed = deepcopy(original)
            last = changed[key][-1]
            if value is None:
                del last["terminal_checks"]
            else:
                last["terminal_checks"] = value
            check_again(changed, key + " 专用脚版本")
            count += 1
    if not entry.get("open_pin_groups"):
        return count
    groups = entry["open_pin_groups"]
    decisions = entry["response"]["open_checks"]
    assert review_evidence.submitted(entry)["open_checks"] == decisions
    pins = {pin for group in groups for pin in group["pins"]}
    assert len(pins) == len(decisions) and pins == {v.split("=")[0] for v in decisions}
    for index, group in enumerate(groups):
        for field in ("code", "source", "note", "pins", "group"):
            changed = deepcopy(original)
            copied = changed["model_reviews"][-1]["open_pin_groups"]
            if field == "group":
                copied.pop(index)
            elif field == "pins":
                copied[index][field].pop(next(iter(group[field])))
            else:
                copied[index][field] += "!"
            check_again(changed, "开路分组来源变化 " + field)
            count += 1
    fields = [
        key
        for key in (
            "through_response",
            "coupling_response",
            "indicator_response",
            "lamp_response",
            "split_findings",
            "event_response",
            "light_response",
            "response",
        )
        if key in entry
    ]
    if len(fields) > 1:
        for key in fields:
            damaged = deepcopy(original)
            damaged["model_reviews"][-1][key]["open_checks"].reverse()
            if len(decisions) == 1:
                damaged["model_reviews"][-1][key]["open_checks"].clear()
            check_again(damaged, key + " 与原始开路判断不一致")
            count += 1
    for i, item in enumerate(decisions):
        pin, check = item.split("=")
        other = next(k for k in open_pin_review.CHECKS if k != check)
        for defect in ("遗漏", "错误风险", "重复", "无效风险", "越界端点"):
            damaged = deepcopy(original)
            for key in fields:
                values = damaged["model_reviews"][-1][key]["open_checks"]
                if defect == "遗漏":
                    values.pop(i)
                elif defect == "错误风险":
                    values[i] = pin + "=" + other
                elif defect == "重复":
                    values.append(item)
                elif defect == "无效风险":
                    values[i] = pin + "=!"
                else:
                    values[i] = "!" + item
            check_again(damaged, pin + defect)
            count += 1
    return count


def check(source):
    original = read(source)
    require(original["model_review_version"] in (2, 3, 4, 5), "请提供有输入回执的设计")
    model_review.verify_record(original)
    entry = original["model_reviews"][-1]
    require(entry["status"] in ("applied", "reviewed"), "仅检查已接受的实测复核")
    count = (
        check_contact_evidence(original, entry)
        if entry.get("endpoint_checks") or entry.get("passive_review")
        else 0
    )
    for field in (
        "review_inputs",
        "wiring_inputs",
        "wiring_history",
        "program_history",
        "voice_history",
        "pin_contract",
        "model_reviews",
        "devices",
        "mechanical",
        "signals",
        "program",
        "issues",
        "catalog",
        "description",
        "electrical_review",
        "bill_reviews",
    ):
        if field in original and original[field] is not None:
            damaged = deepcopy(original)
            del damaged[field]
            if field == "model_reviews":
                damaged[field] = []
            rejects(damaged, field)
            count += 1

    # The structural checks must not delegate to a checksum alone.
    def check_again(damaged, field):
        damaged["review_digest"] = fingerprint(
            model_review.graph_digest(damaged), damaged["model_reviews"]
        )
        rejects(damaged, field)

    if original["model_review_version"] >= 5:
        for key in (
            "allocations",
            "pin_repairs",
            "bom_repairs",
            "download_key",
            "passive_repair",
            "bias_split",
        ):
            damaged = deepcopy(original)
            damaged[key] = ["unexpected"]
            check_again(damaged, key)
            count += 1
        for key in ("allocations", "pin_repairs"):
            damaged = deepcopy(original)
            damaged["model_reviews"][-1]["local_edits"][key] = ["unexpected"]
            check_again(damaged, key)
            count += 1
        for key in ("mechanical", "signals", "nets", "unused"):
            damaged = deepcopy(original)
            if damaged[key]:
                damaged[key] = None
                check_again(damaged, key)
                count += 1
        damaged = deepcopy(original)
        damaged["review_inputs"][-1].pop("explicit_edits")
        check_again(damaged, "撤销逐脚核对")
        count += 1
        damaged = deepcopy(original)
        damaged["model_review_version"] = 4
        check_again(damaged, "降级复核回执")
        count += 1
    count += check_split_lands(original)
    count += check_power_and_stage(original, entry, check_again)
    count += check_open_decisions(original, entry, check_again)
    if migration := entry.get("physical_nc"):
        original_raw = original["wiring_inputs"][-1]
        before = deepcopy(original)
        reference_caps.restore(before, entry)
        for added in reversed(entry.get("added_pulls", [])):
            assert before["instances"].pop(added["ref"]) == added["code"]
            assert before["assignments"].pop()["refs"] == [added["ref"]]
        branch_review.restore(before, entry)
        assert signal_migration.inspect(before, original_raw) == migration
        for pin, target in signal_migration.pairs(migration, entry["response"]).items():
            path = migration["paths"][pin]
            assert pin in original["unused"]
            assert original["signals"][target]["role"] == path["role"]
            for field in ("source", "controller", "paths", "allowed"):
                damaged = deepcopy(original)
                damaged["model_reviews"][-1]["physical_nc"].pop(field)
                check_again(damaged, "空脚依据缺失 " + field)
                count += 1
            for field in path:
                damaged = deepcopy(original)
                damaged["model_reviews"][-1]["physical_nc"]["paths"][pin][field] += "!"
                check_again(damaged, "空脚支路 " + field)
                count += 1
            for field in (
                "缺移入",
                "缺移出",
                "空置",
                "并接",
                "标记",
                "声明",
                "外围",
                "专用",
                "借用",
                "重复",
                "电平",
                "脚名",
                "改线",
                "角色",
                "禁改",
            ):
                damaged = deepcopy(original)
                last = damaged["model_reviews"][-1]
                raw = damaged["wiring_inputs"][-1]
                answer = last["response"]
                source_edit = next(e for e in answer["changes"] if e["pin"] == pin)
                dest_edit = next(e for e in answer["changes"] if e["pin"] == target)
                if field in ("缺移出", "缺移入"):
                    removed = source_edit if field == "缺移出" else dest_edit
                    answer["changes"].remove(removed)
                    last["compiled"].pop(removed["pin"])
                elif field == "空置":
                    source_edit["after"] = "NC"
                elif field == "并接":
                    dest_edit["after"] = next(
                        v
                        for v in model_review.pins(raw).values()
                        if v not in ("NC", path["net"])
                    )
                elif field == "标记":
                    source_edit["after"] = model_review.INTERNAL_LOW
                elif field == "声明":
                    damaged["signals"][target]["role"] += "!"
                elif field == "外围":
                    r, n = path["peer"].split(".")
                    damaged["devices"][r]["pins"][n] = None
                    damaged["wiring_history"][-1]["pins"][path["peer"]] = None
                elif field == "专用":
                    dest_edit["pin"] = (
                        target.split(".")[0]
                        + "."
                        + next(iter(damaged["pin_contract"]["fixed"].values()))
                    )
                elif field == "借用":
                    answer["changes"].append({**dest_edit, "pin": path["peer"]})
                elif field == "重复":
                    answer["changes"].append(deepcopy(dest_edit))
                elif field == "电平":
                    dest_edit["active"] = 1
                elif field == "脚名":
                    last["physical_nc"]["allowed"][target] += "!"
                elif field == "改线":
                    damaged["description"] += " 禁止改线"
                elif field == "角色":
                    next(s for s in raw["signals"] if s["pin"] == pin)["role"] = "供电"
                    damaged["review_inputs"][-1]["wiring"] = fingerprint(raw)
                else:
                    damaged["description"] += " Keep the original wiring."
                check_again(damaged, "未证明成对迁移 " + field)
                count += 1
            for endpoint in (pin, path["peer"], target):
                ref, n = endpoint.split(".")
                for field in ("footprint", "reference", "labels", "verified"):
                    damaged = deepcopy(before)
                    row = next(
                        v
                        for v in damaged["catalog"]
                        if v["part"]["code"] == damaged["instances"][ref]
                    )
                    if field == "footprint":
                        row["part"]["footprint"] += "!"
                    elif field == "reference":
                        row["reference"] = {"conflict": True}
                    elif field == "labels":
                        next(v for v in row["pins"] if v[0] == n)[1] += "!"
                    else:
                        row["identity_verified"] = False
                    require(
                        not signal_migration.inspect(damaged, original_raw),
                        "查库异常时仍可进行空脚迁移",
                    )
                    count += 1
    if facts := entry.get("cap_review"):
        (cap,) = entry["response"]["keycaps"]
        assert sorted(cap["refs"]) == facts["operators"]
        assert set(facts["operators"]).isdisjoint(facts["service"])
        assert set(facts["access"]) == set(facts["operators"]) == set(facts["packages"])
        for field, value in [
            ("refs", cap["refs"][1:]),
            ("refs", cap["refs"] + cap["refs"][:1]),
            ("refs", cap["refs"] + (facts["service"] or ["UNKNOWN"])),
            ("width_mm", "16"),
            ("height_mm", True),
            ("height_mm", -1),
            ("width_mm", 5.1),
            ("width_mm", 41),
            ("shape", "ellipse"),
            ("reason", " "),
            ("pitch_mm", "20"),
            ("pitch_mm", max(cap["width_mm"], cap["height_mm"])),
            ("pitch_mm", 101),
            ("pitch_mm", 22.00001),
        ]:
            damaged = deepcopy(original)
            damaged["model_reviews"][-1]["response"]["keycaps"][0][field] = value
            check_again(damaged, "键帽修订 " + field)
            count += 1
        for field in (
            "control_checks",
            "cap_review",
            "access",
            "packages",
            "operators",
            "service",
            "keycaps",
            "flange_mm",
            "between_flanges_mm",
            "large_min_face_mm",
            "large_min_pitch_mm",
        ):
            damaged = deepcopy(original)
            last = damaged["model_reviews"][-1]
            if field == "control_checks":
                damaged["review_inputs"][-1].pop(field)
            elif field == "cap_review":
                last.pop(field)
            elif field == "keycaps":
                last["response"].pop(field)
            else:
                last["cap_review"].pop(field)
            check_again(damaged, "缺少键帽复核依据 " + field)
            count += 1
        damaged = deepcopy(original)
        item = damaged["model_reviews"][-1]["response"]["keycaps"][0]
        item.update(shape="round", height_mm=item["width_mm"] + 1)
        check_again(damaged, "非圆形的直径")
        count += 1
    if original.get("model_review_version") in (3, 4, 5):
        for marker in (None, True, 2, 0):
            damaged = deepcopy(original)
            damaged["review_inputs"][-1]["trace_checks"] = marker
            check_again(damaged, "验收依据版本")
            count += 1
        for i, row in enumerate(entry["response"]["coverage"]):
            traced = row["trace"]
            for token in (
                [],
                [traced[0]],
                [traced[0], traced[0]],
                traced + [traced[-1]],
                [traced[0] + "!", *traced[1:]],
                ["UNKNOWN.0=NC", *traced[1:]],
                [{"pin": traced[0]}, *traced[1:]],
            ):
                damaged = deepcopy(original)
                damaged["model_reviews"][-1]["response"]["coverage"][i]["trace"] = token
                check_again(damaged, "验收项的原始脚号或网络")
                count += 1

    if load := entry.get("load_contacts"):
        draft = original_bill(original, entry)
        raw = draft["wiring_inputs"][-1]
        binding, delta = output_review.bypassed_load(draft, raw)
        assert binding == entry["output_binding"] and binding["load_contacts"] == load
        edits = {
            e["pin"]: [e["before"], e["after"]] for e in entry["response"]["changes"]
        }
        assert {pin: edits[pin] for pin in delta} == delta
        for constraint in (
            "保持原接线",
            "接平衡耳机",
            "需要插入检测",
            "单声道输出",
            "左右对调",
            "要额外预留一组线路输出",
        ):
            changed = {**draft, "description": draft["description"] + constraint}
            assert output_review.bypassed_load(changed, raw) == ({}, {})
            count += 1
        for side, tap in load["taps"].items():
            contact = tap["contact"]
            open_pin = tap["open_pin"]
            for after in ("GND", "NC", tap["before"]):
                broken = branch_review.project_contacts(raw, {open_pin: ("", after)})
                assert output_review.bypassed_load(draft, broken) == ({}, {})
                count += 1
            for driver in (
                contact,
                open_pin,
                load["sleeve"],
                binding["occupied"][side][0],
            ):
                broken = {
                    **raw,
                    "signals": [*raw["signals"], {"pin": driver, "role": "reserved"}],
                }
                assert output_review.bypassed_load(draft, broken) == ({}, {})
                count += 1
            for field in ("open_pin", "contact", "before"):
                damaged = deepcopy(original)
                damaged["model_reviews"][-1]["load_contacts"]["taps"][side][field] = (
                    "GND"
                )
                check_again(damaged, "原输出端点")
                count += 1
        if len(delta) > 1:
            for contact, pair in delta.items():
                partial = branch_review.project_contacts(raw, {contact: pair})
                other, remaining = output_review.bypassed_load(draft, partial)
                assert other and remaining == {
                    p: v for p, v in delta.items() if p != contact
                }
                count += 1
        for tap in load["taps"].values():
            damaged = deepcopy(original)
            changes = damaged["model_reviews"][-1]["response"]["changes"]
            changes.remove(next(row for row in changes if row["pin"] == tap["contact"]))
            check_again(damaged, "缺少负载触点修订")
            count += 1
    if sites := entry.get("shared_bypass"):
        assigned = rail_review.placements(entry)
        assert all(
            assigned[ref] == pin
            for pin, row in sites.items()
            for ref in row["actual_uF"]
        )
        for pin, row in sites.items():
            for key, value in (
                ("required_uF", []),
                ("source", ""),
                ("rail_v", -1),
                ("label", ""),
                ("net", "GND"),
            ):
                damaged = deepcopy(original)
                damaged["model_reviews"][-1]["shared_bypass"][pin][key] = value
                check_again(damaged, "共用电源的逐脚去耦依据")
                count += 1
            for ref in row["actual_uF"]:
                damaged = deepcopy(original)
                damaged["model_reviews"][-1]["shared_bypass"][pin]["actual_uF"].pop(ref)
                check_again(damaged, "去耦位号遗漏")
                count += 1
    if (
        entry.get("supply_review")
        or entry.get("output_review")
        or entry.get("header_review")
        or entry.get("channel_trace")
    ):
        draft = deepcopy(original)
        reference_caps.restore(draft, entry)
        for pull in reversed(entry.get("added_pulls", [])):
            assert draft["instances"].pop(pull["ref"]) == pull["code"]
            assert draft["assignments"].pop()["refs"] == [pull["ref"]]
        raw = draft["wiring_inputs"][-1]
        if header := entry.get("header_review"):
            proposal = draft["review_inputs"][-1]["header_proposals"]
            assert pad_review.inspect(draft, raw, proposal) == header
            for constraint in (
                "需要外接按键",
                "给我留一排针",
                "预留串口",
                "板外连线",
                "引出 GPIO",
                header["proposal"]["mpn"],
                header["proposal"]["refs"][0],
                "off-board switches",
                "I need expansion pins",
            ):
                altered = {
                    **draft,
                    "description": draft["description"] + " " + constraint,
                }
                require(
                    not pad_review.inspect(altered, raw, proposal),
                    "用户指定的硬件不能被撤销",
                )
                count += 1
            for purpose in ("供电", "调试", "下载", "扩展", "power", "external"):
                extra = deepcopy(proposal)
                extra[0]["reason"] += " " + purpose
                require(not pad_review.inspect(draft, raw, extra), "保留排针的其他用途")
                count += 1
            proof = pad_review.connections(
                entry, electrical.inventory(original, original["catalog"])
            )
            for link in proof["links"]:
                damaged = deepcopy(original)
                review = damaged["model_reviews"][-1]
                review["response"]["changes"] = [
                    c for c in review["response"]["changes"] if c["pin"] != link["pin"]
                ]
                review["compiled"].pop(link["pin"])
                check_again(damaged, "撤回排针时丢失板载负载")
                count += 1
            for key in ("proposal", "open_branches", "digital_pads", "code", "module"):
                damaged = deepcopy(original)
                damaged["model_reviews"][-1]["header_review"].pop(key)
                check_again(damaged, "撤回排针依据 " + key)
                count += 1
            for key in ("ref", "action", "reason"):
                damaged = deepcopy(original)
                damaged["model_reviews"][-1]["response"]["header_decision"][0][key] = ""
                check_again(damaged, "撤回排针决定 " + key)
                count += 1
            for p in original["devices"].values():
                if p["mpn"] in electrical.SWITCHES or p["code"] == header["code"]:
                    altered = deepcopy(draft)
                    row = next(
                        v for v in altered["catalog"] if v["part"]["code"] == p["code"]
                    )
                    row["part"]["footprint"] += "!"
                    require(
                        not pad_review.inspect(altered, raw, proposal),
                        "未核实的焊盘不能撤回排针",
                    )
                    count += 1
        if trace := entry.get("channel_trace"):
            binding, moves = output_review.misplaced(draft, raw)
            assert (
                len(moves) == 2
                and binding["channel_trace"]
                == trace
                == entry["output_binding"]["channel_trace"]
            )
            for extra in (
                "接两副耳机",
                "外接扬声器",
                "预留测试点",
                "接麦克风",
                "balanced",
                "line-out",
            ):
                altered = {**draft, "description": draft["description"] + " " + extra}
                require(
                    output_review.misplaced(altered, raw) == ({}, {}),
                    "不能改变既有输出用途",
                )
                count += 1
            for pin in moves:
                damaged = deepcopy(original)
                review = damaged["model_reviews"][-1]
                review["response"]["changes"] = [
                    c for c in review["response"]["changes"] if c["pin"] != pin
                ]
                review["compiled"].pop(pin)
                check_again(damaged, "只执行了一半的源端移接")
                count += 1
            for side in ("tip", "ring"):
                damaged = deepcopy(original)
                damaged["model_reviews"][-1]["channel_trace"]["routes"][side][
                    "label"
                ] += "!"
                check_again(damaged, "错误声道名称")
                count += 1
                path = trace["routes"][side]
                for ref in (
                    path["capacitor"],
                    path["resistor"],
                    binding["device"],
                    binding["jack"],
                ):
                    altered = deepcopy(draft)
                    row = next(
                        v
                        for v in altered["catalog"]
                        if v["part"]["code"] == draft["instances"][ref]
                    )
                    row["part"]["footprint"] += "!"
                    require(
                        output_review.misplaced(altered, raw) == ({}, {}),
                        "未核实的封装不能移接",
                    )
                    count += 1
                for pin in (path["contact"], path["driver"], trace["sleeve"]["pin"]):
                    altered = deepcopy(raw)
                    ref, number = pin.split(".")
                    component = next(
                        v for v in altered["connections"] if v["ref"] == ref
                    )
                    component["nets"] = [
                        number + "=NC" if v.startswith(number + "=") else v
                        for v in component["nets"]
                    ]
                    require(
                        output_review.misplaced(draft, altered) == ({}, {}),
                        "移接必须具有完整的两路负载",
                    )
                    count += 1
                altered = deepcopy(raw)
                module = next(
                    v
                    for v in altered["connections"]
                    if draft["instances"][v["ref"]]
                    == next(
                        row["part"]["code"]
                        for row in draft["catalog"]
                        if row["mpn"] == draft["hardware"]["mpn"]
                    )
                )
                pad = next(v.split("=")[0] for v in module["nets"] if v.endswith("=NC"))
                module["nets"] = [
                    pad + "=" + path["net"] if v.startswith(pad + "=") else v
                    for v in module["nets"]
                ]
                require(
                    output_review.misplaced(draft, altered) == ({}, {}),
                    "存在额外负载仍允许移接",
                )
                count += 1
            items = electrical.inventory(original, original["catalog"])
            output_review.check_direct(original, items, playback=True)
            for parts in (branch_review.inventory(draft, raw)[1], deepcopy(items)):
                if parts == items:
                    chip = next(p for p in parts if p["ref"] == binding["device"])
                    chip["pins"][binding["inactive_pins"][0].split(".")[1]] = trace[
                        "routes"
                    ]["tip"]["net"]
                try:
                    output_review.check_direct(original, parts, playback=True)
                except ValueError:
                    count += 1
                else:
                    raise AssertionError("原始错组或重复驱动仍进入绘图")
        if facts := entry.get("supply_review"):
            assert supply_review.observe(draft, raw) == facts
            for key in (
                "headroom_mv",
                "input_margin_mv",
                "power_mw_at_capacity",
                "interpretation",
                "ref",
                "basis",
            ):
                damaged = deepcopy(original)
                check_row = damaged["model_reviews"][-1]["response"]["supply_checks"][0]
                check_row[key] = (
                    check_row[key] + 1 if type(check_row[key]) is int else ""
                )
                check_again(damaged, key)
                count += 1
            for power in (
                "USB",
                "USB 15V",
                "USB 5V/9V PD",
                "USB 5V 另有电池",
                "USB 5V or 12V",
            ):
                altered = deepcopy(draft)
                altered["hardware"]["power"] = power
                require(
                    not supply_review.observe(altered, raw),
                    "输入电压未确定仍认可供电估算",
                )
                count += 1
        if audio := entry.get("output_review"):
            assert output_review.inspect(draft, raw) == audio
            for intent in (
                "留一个测试点",
                "接两副耳机",
                "预留备用输出",
                "需要第二组输出",
                "dual headphones",
                "line out",
            ):
                altered = deepcopy(draft)
                altered["description"] += " " + intent
                require(not output_review.inspect(altered, raw), "接口另有用途")
                count += 1
            for pin in [
                *audio["inactive_pins"],
                audio["sleeve_ground"],
                *(s[i] for s in audio["occupied"].values() for i in (0, 3)),
            ]:
                altered = deepcopy(raw)
                ref, number = pin.split(".")
                row = next(r for r in altered["connections"] if r["ref"] == ref)
                row["nets"] = [
                    number + "=GND" if x.startswith(number + "=") else x
                    for x in row["nets"]
                ]
                if pin == audio["sleeve_ground"]:
                    row["nets"] = [
                        number + "=NC" if x.startswith(number + "=") else x
                        for x in row["nets"]
                    ]
                require(
                    not output_review.inspect(draft, altered), "额外负载或缺少完整输出"
                )
                count += 1
            for path in audio["occupied"].values():
                for ref in [path[1], path[2], audio["jack"], audio["device"]]:
                    altered = deepcopy(draft)
                    row = next(
                        t
                        for t in altered["catalog"]
                        if t["part"]["code"] == draft["instances"][ref]
                    )
                    row["part"]["footprint"] += "!"
                    require(not output_review.inspect(altered, raw), "错误的支路封装")
                    count += 1
            for pin in audio["placeholders"]:
                damaged = deepcopy(original)
                target = damaged["model_reviews"][-1]
                target["response"]["changes"] = [
                    c for c in target["response"]["changes"] if c["pin"] != pin
                ]
                target["compiled"].pop(pin)
                check_again(damaged, "删除闲置输出确认")
                count += 1

    damaged = deepcopy(original)
    damaged["wiring_inputs"][-1]["connections"].reverse()
    check_again(damaged, "原始输入")
    damaged = deepcopy(original)
    damaged["model_reviews"].append(deepcopy(entry))
    check_again(damaged, "重复采纳")
    damaged = deepcopy(original)
    damaged["model_reviews"][-1]["usage"][0]["returned"] = ""
    check_again(damaged, "模型回执")
    count += 3
    if facts := entry.get("service_notes"):
        for pin, proof in facts.items():
            for key in (
                "label",
                "kind",
                "net",
                "switch",
                "contacts",
                "notes",
                "source",
            ):
                damaged = deepcopy(original)
                damaged["model_reviews"][-1]["service_notes"][pin].pop(key)
                check_again(damaged, "缺少维护键说明依据 " + key)
                count += 1
            damaged = deepcopy(original)
            for finding in damaged["model_reviews"][-1]["response"]["findings"]:
                if finding["kind"] == "verify" and pin in finding["pins"]:
                    finding["basis"] = finding["basis"].replace(proof["switch"], "")
            check_again(damaged, "丢失维护键位号核对")
            count += 1
            if pull := proof.get("pulldown"):
                for field in (None, "code", "ref", "nominal", "pins", "role"):
                    damaged = deepcopy(original)
                    row = damaged["model_reviews"][-1]["service_notes"][pin]
                    if field:
                        row["pulldown"].pop(field)
                    else:
                        row.pop("pulldown")
                    check_again(damaged, "下拉依据缺失 " + str(field))
                    count += 1
                for key in ("basis", "action"):
                    damaged = deepcopy(original)
                    for item in damaged["model_reviews"][-1]["response"]["findings"]:
                        if item["kind"] == "verify" and pin in item["pins"]:
                            item[key] = (
                                item[key].replace(pull["ref"], "")
                                if key == "basis"
                                else ""
                            )
                    check_again(damaged, "缺少维护键下拉核实 " + key)
                    count += 1
    if original.get("bill_reviews"):
        for pin, path in bill_review.reference_paths(original).items():
            for cap in path["capacitors_uF"]:
                for field in ("pins", "nominal", "code"):
                    damaged = deepcopy(original)
                    part = damaged["devices"][cap]
                    if field == "pins":
                        part["pins"] = dict.fromkeys(part["pins"], "GND")
                    else:
                        part[field] += "!"
                    check_again(damaged, "参考网负载不一致 " + pin + " " + field)
                    count += 1
        for field in (
            "usage",
            "selection",
            "model",
            "provider",
            "after",
            "problems",
            "before",
            "response",
        ):
            damaged = deepcopy(original)
            damaged["bill_reviews"][-1].pop(field)
            check_again(damaged, "缺少物料复核 " + field)
            count += 1
        for key in ("selection", "usage"):
            for field in ("requested", "returned", "stage", "status", "provider"):
                damaged = deepcopy(original)
                damaged["bill_reviews"][-1][key][0][field] = ""
                check_again(damaged, "不同物料复核回执 " + key + "/" + field)
                count += 1
        for defect in (
            "少回应",
            "重复回应",
            "漏器件",
            "丢位号",
            "多余器件",
            "改模块",
            "改用途",
            "改料号",
            "重复采纳",
            "改变原物料",
            "修改保留件",
            "改查库状态",
            "型号不符",
            "丢失回执",
            "丢失查库批次",
        ):
            damaged = deepcopy(original)
            review = damaged["bill_reviews"][-1]
            proposal = review["response"]
            if defect == "少回应":
                proposal["findings"].pop()
            elif defect == "重复回应":
                proposal["findings"].append(deepcopy(proposal["findings"][0]))
            elif defect == "漏器件":
                if not proposal["items"]:
                    continue
                proposal["items"].pop()
            elif defect == "丢位号":
                proposal["findings"][0]["refs"].pop()
            elif defect == "多余器件":
                extra = deepcopy(review["before"][0])
                extra["refs"] = ["U98"]
                proposal["items"].append(extra)
                proposal["findings"][0]["refs"].append("U98")
            elif defect == "改模块":
                damaged["assignments"][0]["block"] += 1
            elif defect == "改用途":
                damaged["assignments"][-1]["reason"] += "!"
            elif defect == "改料号":
                damaged["instances"][review["after"][0]["refs"][0]] = "C0"
            elif defect == "重复采纳":
                damaged["bill_reviews"].append(deepcopy(review))
            elif defect == "改变原物料":
                review["before"][0]["reason"] += "!"
            elif defect == "修改保留件":
                review["after"][0]["mpn"] += "!"
            elif defect == "改查库状态":
                damaged["catalog"][0]["status"] = "unknown"
            elif defect == "型号不符":
                damaged["catalog"][0]["part"]["mpn"] += "!"
            elif defect == "丢失回执":
                review["usage"] = []
            else:
                damaged["lookups"] = []
            check_again(damaged, defect)
            count += 1
    if shared := bill_review.usb_review(original):
        catalog = original["catalog"]
        description = original["description"]
        refs = usb_port.verify_shared(original, catalog, description, shared)
        items = electrical.inventory(original, catalog)
        chip, port, _links = usb_port.path(items)
        for constraint in (
            "要求两个 USB 接口",
            "保留 2 路 USB",
            "双 Type-C",
            "two independent USB ports",
            "单独下载",
            "供电口仅供电",
            "no USB data",
            "external header",
        ):
            try:
                usb_port.verify_shared(
                    original, catalog, description + "。" + constraint, shared
                )
            except ValueError:
                count += 1
            else:
                raise AssertionError("与指定用途冲突仍合并接口 " + constraint)
        for ref in refs:
            for part in ("footprint", "maker", "package"):
                damaged = deepcopy(catalog)
                row = next(
                    r
                    for r in damaged
                    if r["part"]["code"] == original["instances"][ref]
                )
                row["part"][part] += "!"
                try:
                    usb_port.verify_shared(original, damaged, description, shared)
                except ValueError:
                    count += 1
                else:
                    raise AssertionError("合并入口含未经验证的器件 " + ref + " " + part)
        for ref, pad in (
            [
                (port["ref"], n)
                for n in (
                    "A5",
                    "B5",
                    "A6",
                    "B6",
                    "A7",
                    "B7",
                    "A1B12",
                    "B4A9",
                    "A8",
                    "B8",
                )
            ]
            + [(chip["ref"], str(n)) for n in shared["native_pads"]]
            + [
                (name, n)
                for name in refs
                if name not in {port["ref"], chip["ref"]}
                for n in original["devices"][name]["pins"]
            ]
        ):
            damaged = deepcopy(original)
            damaged["devices"][ref]["pins"][pad] = "UNEXPECTED_NET"
            try:
                usb_port.verify_shared(damaged, catalog, description, shared)
            except ValueError:
                count += 1
            else:
                raise AssertionError("合并入口含未接通的端点 " + ref + "." + pad)
    if "light_response" in entry:
        for defect in (
            "时机",
            "丢失回复",
            "删灯",
            "丢声明",
            "反向",
            "信号声明",
            "图中信号",
            "物理脚",
        ):
            damaged = deepcopy(original)
            review = damaged["model_reviews"][-1]
            proposal = review["light_response"]
            declarations = proposal.get("declare_signals", [])
            if defect == "时机":
                proposal["light_edits"][0]["states"] = [0]
            elif defect == "丢失回复":
                review.pop("light_response")
            elif defect == "删灯":
                proposal["light_edits"].pop()
            elif not declarations:
                continue
            elif defect == "丢声明":
                declarations.pop()
            elif defect == "反向":
                declarations[0]["side"] = (
                    "D+" if declarations[0]["side"] == "D-" else "D-"
                )
            elif defect == "信号声明":
                declarations[0]["net"] = "GND"
            elif defect == "图中信号":
                damaged["signals"][declarations[0]["pin"]]["net"] = "GND"
            elif defect == "物理脚":
                declarations[0]["pin"] = declarations[-1]["pin"] + "0"
            check_again(damaged, defect)
            count += 1
    if entry.get("draft_checks") and entry["local"].get("uncompiled"):
        for index, run in enumerate(original["model_reviews"]):
            if run["source"] != entry["source"] or run["status"] == "skipped":
                continue
            assert run["local"] == entry["local"]
            for field in ("issues", "single_nets", "pending", "gaps", "uncompiled"):
                if field in run["local"]:
                    damaged = deepcopy(original)
                    del damaged["model_reviews"][index]["local"][field]
                    check_again(damaged, "删除原始逐脚问题 " + field)
                    count += 1
    for flag in (
        "declaration_checks",
        "series_checks",
        "sampled_keys",
        "passive_checks",
        "endpoint_checks",
        "series_end_checks",
        "evidence_checks",
        "feedback_checks",
        "shared_sample_checks",
        "selector_checks",
        "scope_checks",
        "address_checks",
        "stage_endpoint_checks",
        "event_checks",
        "selector_topology",
        "binding_checks",
        "objection_checks",
        "draft_checks",
    ):
        if flag not in original["review_inputs"][-1]:
            continue
        invalid = (
            0,
            model_review.DRAFT_CHECKS + 1 if flag == "draft_checks" else 2,
            True,
            "1",
            None,
        )
        if flag == "draft_checks" and original["review_inputs"][-1][flag] > 1:
            invalid += (original["review_inputs"][-1][flag] - 1,)
        for value in invalid:
            damaged = deepcopy(original)
            damaged["review_inputs"][-1][flag] = value
            check_again(damaged, "非法复核版本 " + flag)
            count += 1
        if flag in entry:
            if flag in (
                "passive_checks",
                "endpoint_checks",
                "feedback_checks",
                "selector_checks",
                "scope_checks",
                "address_checks",
                "event_checks",
                "selector_topology",
                "binding_checks",
                "objection_checks",
                "draft_checks",
            ):
                for value in invalid:
                    damaged = deepcopy(original)
                    damaged["model_reviews"][-1][flag] = value
                    check_again(damaged, "非法回执版本 " + flag)
                    count += 1
            for history_name in ("review_inputs", "model_reviews"):
                damaged = deepcopy(original)
                damaged[history_name][-1].pop(flag)
                check_again(damaged, "缺少复核版本 " + flag)
                count += 1
    if entry.get("selector_checks"):
        states = entry["response"]["selector_states"]
        (state,) = states
        changes = [None, [], states * 2, state, [None], [{**state, "extra": True}]]
        for key, val in state.items():
            changes.append([{k: v for k, v in state.items() if k != key}])
            values = [None, [], {}, True, False, str(val) + "!"]
            if type(val) is int:
                values.extend([1 - val, float(val), str(val), val + 1, val << 1])
            else:
                values += [
                    entry["passive_review"]["open"],
                    entry["passive_review"]["sample"],
                ]
            changes.extend(
                [{**state, key: new}]
                for new in values
                if new != val or type(new) is not type(val)
            )
        for variant in changes:
            damaged = deepcopy(original)
            last = damaged["model_reviews"][-1]
            for key, payload in last.items():
                if (
                    key == "response"
                    or isinstance(payload, dict)
                    and "selector_states" in payload
                ):
                    if variant is None:
                        payload.pop("selector_states")
                    else:
                        payload["selector_states"] = variant
            check_again(damaged, "选址、参考电源或下载触点状态变化")
            count += 1
    for section in ("reset_contact", "passive_review", "series_review", "sampled_keys"):
        stored = entry.get(section, {})
        for key in range(len(stored)) if isinstance(stored, list) else stored:
            damaged = deepcopy(original)
            damaged["model_reviews"][-1][section].pop(key)
            check_again(damaged, f"遗漏原始支路证据 {section} {key}")
            count += 1
    if divider := entry.get("reset_contact", {}).get("series", {}).get("divider"):
        contact = entry["reset_contact"]
        node = contact["series"]["node"]
        for key in divider:
            damaged = deepcopy(original)
            damaged["model_reviews"][-1]["reset_contact"]["series"]["divider"].pop(key)
            check_again(damaged, "遗漏复位分压依据 " + key)
            count += 1
        for row in entry["response"]["changes"]:
            if row["after"] != node:
                continue
            pin = row["pin"]
            for defect in ("漏列改动", "原端点", "编译别名", "同前缀异网"):
                damaged = deepcopy(original)
                last = damaged["model_reviews"][-1]
                changes = last["response"]["changes"]
                change = next(v for v in changes if v["pin"] == pin)
                if defect == "漏列改动":
                    changes.remove(change)
                    last["compiled"].pop(pin)
                elif defect == "原端点":
                    change["before"] = node
                elif defect == "编译别名":
                    last["compiled"][pin] = contact["net"]
                else:
                    change["after"] += "_OTHER"
                check_again(damaged, "复位分压 " + pin + defect)
                count += 1
    for idx, decision in enumerate(entry["response"].get("physical_signals", [])):
        for reason in ("重复", "遗漏", "错误目标", "移除依据", "错误原脚"):
            damaged = deepcopy(original)
            last = damaged["model_reviews"][-1]
            for field in (
                "response",
                "through_response",
                "coupling_response",
                "indicator_response",
                "lamp_response",
                "split_findings",
            ):
                if field not in last:
                    continue
                ans = last[field]
                rows = ans["physical_signals"]
                if reason == "重复":
                    rows.append(deepcopy(rows[idx]))
                elif reason == "遗漏":
                    rows.pop(idx)
                elif reason == "错误目标":
                    rows[idx]["controller"] = next(
                        p for p in original["signals"] if p != decision["controller"]
                    )
                elif reason == "错误原脚":
                    rows[idx]["pin"] = next(iter(original["signals"]))
                else:
                    for found in ans["findings"]:
                        if found["kind"] == "fix" and decision["pin"] in found["pins"]:
                            found["pins"].remove(decision["pin"])
            check_again(damaged, "板端映射 " + reason)
            count += 1
    for key in ("power_declarations", "indicator_paths", "board_declarations"):
        if facts := entry.get(key):
            for ref, evidence in facts.items():
                for attr in evidence:
                    damaged = deepcopy(original)
                    damaged["model_reviews"][-1][key][ref].pop(attr)
                    check_again(damaged, f"原始依据 {ref} {attr}")
                    count += 1
    for idx, decision in enumerate(entry["response"].get("withdraw_signals", [])):
        pin = decision["pin"]
        for defect in (
            "遗漏",
            "重复",
            "网络",
            "引脚名",
            "偷删信号",
            "残留声明",
            "断电",
        ):
            damaged = deepcopy(original)
            rows = damaged["model_reviews"][-1]["response"]["withdraw_signals"]
            if defect == "遗漏":
                rows.pop(idx)
            elif defect == "重复":
                rows.append(rows[idx])
            elif defect == "网络":
                rows[idx]["net"] += "_"
            elif defect == "引脚名":
                rows[idx]["label"] += "_"
            elif defect == "偷删信号":
                rows[idx]["pin"] = next(iter(damaged["signals"]))
            elif defect == "残留声明":
                damaged["signals"][pin] = entry["power_declarations"][pin]
            else:
                owner, number = pin.split(".")
                damaged["devices"][owner]["pins"][number] = None
            check_again(damaged, "撤回固件声明 " + defect)
            count += 1
    if "split_findings" in entry:
        for defect in ("遗漏待测", "待测中标记阻断", "待测中标记改动", "漏脚"):
            damaged = deepcopy(original)
            info = damaged["model_reviews"][-1]["split_findings"]["verify"]
            if defect == "遗漏待测":
                info.pop()
            elif defect == "漏脚":
                info[0]["pins"].pop()
            else:
                info[0]["kind"] = "block" if "阻断" in defect else "fix"
            check_again(damaged, defect)
            count += 1
    if entry.get("compiled"):
        damaged = deepcopy(original)
        damaged["model_reviews"][-1]["compiled"].popitem()
        check_again(damaged, "修订端点")
        count += 1
        # Keep the old terminal and even the compiled name intact. Changing the
        # claimed destination must fail after rebuilding the digest as well.
        damaged = deepcopy(original)
        row = damaged["model_reviews"][-1]["response"]["changes"][0]
        row["after"] = next(
            net
            for net in model_review.pins(original["wiring_inputs"][-1]).values()
            if net not in {row["before"], row["after"], "NC"}
        )
        check_again(damaged, "改写目标网络")
        damaged = deepcopy(original)
        row = damaged["model_reviews"][-1]["response"]["changes"][0]
        row["active"] = 0 if row["active"] != 0 else 1
        check_again(damaged, "有效电平")
        count += 2
    for key, field in (
        ("added_caps", "add_caps"),
        ("selected_parts", "select_parts"),
        ("added_pulls", "add_pulls"),
    ):
        if not entry.get(key):
            continue
        for name in (
            "ref",
            "nominal",
            "source",
            "pin",
            "before" if key == "selected_parts" else "code",
        ):
            damaged = deepcopy(original)
            damaged["model_reviews"][-1][key][0][name] += "!"
            check_again(damaged, key + "." + name)
            count += 1
        for discard in (key, field):
            damaged = deepcopy(original)
            target = damaged["model_reviews"][-1]
            (target if discard == key else target["response"])[discard].pop()
            check_again(damaged, "删去" + discard)
            count += 1
        damaged = deepcopy(original)
        ref = entry[key][0]["ref"]
        (part,) = [p for p in damaged["assignments"] if ref in p["refs"]]
        part["reason"] += "!"
        check_again(damaged, "物料用途")
        damaged = deepcopy(original)
        target = damaged["model_reviews"][-1]
        target[key].append(deepcopy(target[key][0]))
        target["response"][field].append(deepcopy(target["response"][field][0]))
        check_again(damaged, "重复器件")
        count += 2
    if entry.get("selected_parts"):
        count += check_selection_evidence(original, entry)
        for name in ("old_assignment", "old_row"):
            damaged = deepcopy(original)
            damaged["model_reviews"][-1]["selected_parts"][0][name]["mpn"] += "!"
            check_again(damaged, "换料前的" + name)
            count += 1
        damaged = deepcopy(original)
        damaged["model_reviews"][-1]["response"]["select_parts"][0]["after"] = entry[
            "selected_parts"
        ][0]["before"]
        check_again(damaged, "复位元件没有换成建议值")
        count += 1
    if entry.get("added_caps"):
        damaged = deepcopy(original)
        damaged["model_reviews"][-1]["added_caps"][0]["net"] = "GND"
        check_again(damaged, "参考电容原网名")
        count += 1
    if entry.get("added_pulls"):
        count += check_pull_evidence(original, entry)
        damaged = deepcopy(original)
        damaged["model_reviews"][-1]["response"]["add_pulls"][0]["rail"] = "GND"
        check_again(damaged, "上拉接错电源")
        count += 1
        if entry.get("draft_checks", 0) >= 38:
            for mutation in (
                "删去单脚依据",
                "重复单脚依据",
                "重复上拉物料",
                "混入旧字段",
            ):
                damaged = deepcopy(original)
                target = damaged["model_reviews"][-1]
                # Alter both raw and projected ledgers. An equality check
                # between them cannot establish the one-to-one relationship.
                for field in ("choice_response", "response"):
                    reply = target[field]
                    pull = reply["add_pulls"][0]
                    (finding,) = [
                        f
                        for f in reply["findings"]
                        if f["kind"] == "fix" and f["pins"] == [pull["pin"]]
                    ]
                    if mutation == "删去单脚依据":
                        reply["findings"].remove(finding)
                    elif mutation == "重复单脚依据":
                        reply["findings"].append(deepcopy(finding))
                    elif mutation == "重复上拉物料":
                        reply["add_pulls"].append(deepcopy(pull))
                    else:
                        pull["problem"] = finding["problem"]
                check_again(damaged, mutation)
                count += 1
    for prior in original["model_reviews"][:-1]:
        if prior["status"] != "blocked":
            continue
        for issue in prior["response"]["findings"]:
            if issue["kind"] != "block" or len(issue["pins"]) < 2:
                continue
            # Drop one real edit in a duplicate of the accepted receipt. A
            # change on the other side of a data pair cannot clear this block.
            for i, edit in enumerate(entry["response"]["changes"]):
                if edit["pin"] not in issue["pins"]:
                    continue
                damaged = deepcopy(entry["response"])
                damaged["changes"].pop(i)
                try:
                    model_review.outstanding(
                        [prior],
                        original["wiring_inputs"],
                        original["wiring_inputs"][-1],
                        damaged,
                    )
                except model_review.UnresolvedConflict:
                    count += 1
                else:
                    raise AssertionError("部分改线消除了整组阻断")
    damaged = deepcopy(original)
    damaged["model_reviews"][-1]["response"]["coverage"].pop()
    check_again(damaged, "验收项目覆盖不完整")
    count += 1
    if original.get("program"):
        damaged = deepcopy(original)
        damaged["program"].pop()
        check_again(damaged, "最终动作")
        count += 1
    if "receipt" in original["review_inputs"][-1]:
        damaged = deepcopy(original)
        damaged["review_inputs"][-1]["receipt"]["requested"] = ""
        check_again(damaged, "接线模型")
        count += 1
    require(original == read(source), "原始记录发生变化")
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path, nargs="+")
    paths = parser.parse_args().receipts
    for index, path in enumerate(paths, 1):
        print(f"{index}/{len(paths)} · {check(path)} 项变更均被拦截")
