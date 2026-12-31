"""Compare private DeepSeek requests to the recorded review, entirely offline.

No response text, prompt, credential or connection information is printed.
Pass a capture directory with the metered calls and original request files.
"""

import argparse
import json
from copy import deepcopy
from pathlib import Path

from alece import (
    acceptance_review,
    bill_review,
    control_panel,
    model_review,
    providers,
    review_evidence,
    system_design,
)
from alece.workflow import fingerprint, read


def transport(folder, calls):
    """Keep the original request on failures without inventing a reply or a cost."""
    assert {p.name for p in folder.iterdir()} == {str(i + 1) for i in range(len(calls))}
    transcripts = []
    for i, call in enumerate(calls, 1):
        tx = folder / str(i)
        request = read(tx / "input.json")
        assert request["model"] == call["requested"] == "deepseek-flash"
        assert call["provider"] == "deepseek"
        assert type(call["elapsed_ms"]) is int and call["elapsed_ms"] >= 0
        if (tx / "failure.txt").is_file():
            assert {f.name for f in tx.iterdir()} == {"input.json", "failure.txt"}
            assert (tx / "failure.txt").read_text("utf8") == call["status"]
            assert call["status"] in {
                "auth",
                "balance",
                "network",
                "timeout",
                "limited",
                "gateway",
                "gateway_timeout",
                "unavailable",
                "http",
                "structured",
                "length",
            }
            assert (
                call["returned"]
                is call["input_tokens"]
                is call["output_tokens"]
                is None
            )
            transcripts.append((request, None))
            continue
        receipt = read(tx / "answer.json")
        assert request["model"] == receipt["model"] == call["returned"]
        assert receipt["usage"]["prompt_tokens"] == call["input_tokens"]
        assert receipt["usage"]["completion_tokens"] == call["output_tokens"]
        assert call["status"] in (
            "ok",
            "length",
            "unavailable",
            "schema",
            "format",
            "empty",
        )
        transcripts.append((request, receipt))
    return transcripts


def preview_failures(root, previews, transcripts):
    """A failed preview confers no authority, even if a later request succeeds."""
    texts = read(root / "messages.json")
    assert 0 < len(previews) <= len(texts)
    ops = read(root / "events.json")["ops"]
    positions = [i for i, op in enumerate(ops) if op == "preview"]
    assert len(positions) == len(previews)
    i = 0
    for turn, row in enumerate(previews, 1):
        for j, call in enumerate(row["calls"]):
            request, answer = transcripts[i]
            i += 1
            if call["stage"] == "system_outline":
                payload = json.loads(request["messages"][-1]["content"])
                assert payload["description"] == "；补充：".join(texts[:turn])
            if answer is None:
                assert j == len(row["calls"]) - 1
                stop = positions[turn] if turn < len(positions) else len(ops)
                assert not set(ops[positions[turn - 1] : stop]) & {
                    "start",
                    "prepare_system",
                    "preflight_system",
                    "plan_design",
                }
                notice = read(root / f"{turn}.json")
                assert notice.get("error") or notice.get("diagnostic")
                assert not notice.keys() & {
                    "architecture",
                    "parts",
                    "ticket",
                    "save_key",
                }


def failed_preview(root, meter):
    """A failed last preview has no authority to prepare or write a project."""
    assert all(row["op"] == "preview" for row in meter)
    calls = [c for row in meter for c in row["calls"]]
    transcripts = transport(root / "private-model-transcripts", calls)
    assert transcripts[-1][1] is None
    assert meter[-1]["calls"] and not list(root.rglob("*.eprj3"))
    assert not any(root.glob("workbench/study-*"))
    assert not any(
        (root / f).exists()
        for f in ("readback.json", "server-design.json", "design.json")
    )
    ops = read(root / "events.json")["ops"]
    assert not set(ops) & {"start", "prepare_system", "preflight_system", "plan_design"}
    preview_failures(root, meter, transcripts)
    print(
        root.name,
        len(calls),
        "requests,",
        sum(r is None for _, r in transcripts),
        "without replies, no project",
    )
    return 0


def predecessor(root, source):
    """Follow only an adjacent archive, never a path taken from the receipt."""
    name = source["case"]
    assert name and name not in {".", ".."} and Path(name).name == name
    origin = root.parent / name
    assert (
        origin.resolve().parent == root.resolve().parent
        and origin.resolve() != root.resolve()
    )
    return origin


def selection_chain(root, design, source, calls, transcripts):
    """Bind staged BOM corrections and original wiring to their metered inputs."""
    assert len(source["prior"]) == 1 and len(calls) <= 3
    origin = predecessor(root, source)
    original = read(origin / "server-design.json")
    assert fingerprint(original) == source["previous"]
    assert (
        original["description"]
        == design["description"]
        == "；补充：".join(read(origin / "messages.json"))
    )
    assert original["hardware"] == design["hardware"]
    rows = [
        json.loads(line)
        for line in (origin / "meter.jsonl").read_text("utf8").splitlines()
    ]
    metered = [c for row in rows for c in row["calls"]]
    (plan,) = [row for row in rows if row["op"] == "plan_design"]
    (selection,) = source["prior"]
    assert selection == plan["calls"][0] and selection["stage"] == "system_bom"
    assert metered.count(selection) == 1
    tx = transport(origin / "private-model-transcripts", metered)
    request, receipt = tx[metered.index(selection)]
    proposal = json.loads(receipt["choices"][0]["message"]["content"])
    context = json.loads(request["messages"][-1]["content"])
    assert (
        fingerprint(proposal) == source["input"]
        and context["description"] == design["description"]
    )
    before, invalid = system_design.select(proposal, context, allow_incomplete=True)
    assert not invalid
    (review,) = design["bill_reviews"]
    assert review == read(root / "bill.json")
    assert review["before"] == before and review["selection"] == [selection]
    assert [c["stage"] for c in calls] == [
        "system_bom",
        "system_wiring",
        "system_review",
    ][: len(calls)]
    first, reply = transcripts[0]
    payload = json.loads(first["messages"][-1]["content"])
    assert payload["description"] == design["description"]
    assert (payload["keep"], payload["editable"]) == bill_review.split(
        before, review["problems"]
    )
    assert payload["problems"] == review["problems"]
    assert review["usage"] == [calls[0]] and review["response"] == json.loads(
        reply["choices"][0]["message"]["content"]
    )
    assert review["after"] == read(root / "before-wiring.json")["assignments"]
    if design.get("devices"):
        bill_review.verify(design, review, model_review.verify_usage)
    else:
        assert not design.get("review_digest") and not design.get("order_ready")
        # A rejected graph has no compiled devices. Check the bill against
        # the authentic selection and inspected inventory without inventing any.
        problems = bill_review.problems(
            design["description"],
            design["hardware"],
            before,
            **bill_review.checked_scope(review),
        )
        assert problems == review["problems"]
        merged = bill_review.merge(before, problems, deepcopy(review["response"]))
        chosen, invalid = system_design.select(merged, context)
        assert not invalid and chosen == review["after"]
        assert system_design.inspected_bill(design)[-1] == design["instances"]
    if len(calls) > 1:
        request, receipt = transcripts[1]
        payload = json.loads(request["messages"][-1]["content"])
        assert (
            payload["items"] == review["after"]
            and payload["description"] == design["description"]
        )
        if receipt and calls[1]["status"] == "ok":
            wiring = json.loads(receipt["choices"][0]["message"]["content"])
            assert (
                not wiring.pop("additions", []) and [wiring] == design["wiring_inputs"]
            )
            assert design["review_inputs"][0]["receipt"] == calls[1]
            assert set(payload["instances"]) == {
                row["ref"] for row in wiring["connections"]
            }
            assert all(
                design["instances"][r] == code
                for r, code in payload["instances"].items()
            )


def mixed_clearance(design, previous, current):
    """Damage only an authentic, independently resolvable dimensional objection."""
    if not previous or previous["status"] != "blocked" or not current.get("cap_review"):
        return 0
    count = 0
    for finding in previous["response"]["findings"]:
        if finding["kind"] != "block":
            continue

        def resolved(row):
            return control_panel.clearance_resolved(
                previous,
                row,
                current["response"],
                current["cap_review"],
                design["description"],
            )

        if not resolved(finding):
            continue
        for key in ("problem", "basis", "action"):
            for risk in (
                "行程不足",
                "装入时卡住",
                "触点异常",
                "接地短路",
                "插拔路径重叠",
                "外壳与上盖冲突",
                "电压超限",
                "复位脚未确认",
                "弹簧压缩",
                "运动时卡滞",
                "按压后无法回位",
                "卡扣断裂",
                "装配有干涉",
                "摩擦过大",
                "spring travel",
                "contact resistance",
                "housing collision",
                "reset voltage",
                "stuck after press",
            ):
                damaged = deepcopy(finding)
                damaged[key] += "。" + risk
                assert not resolved(damaged), (key, risk)
                count += 1
    return count


def verify(root):
    meter = None
    if (root / "meter.jsonl").is_file():
        meter = [
            json.loads(line)
            for line in (root / "meter.jsonl").read_text("utf8").splitlines()
        ]
        if not (root / "server-design.json").is_file():
            return failed_preview(root, meter)
        design = read(root / "server-design.json")
        (plan,) = [m for m in meter if m["op"] == "plan_design"]
        assert 0 < len(plan["calls"]) <= 4
        calls = [c for m in meter for c in m["calls"]]
        previews = [row for row in meter if row["op"] == "preview"]
        assert previews == meter[: len(previews)] and meter[len(previews)] == plan
        assert all(not row["calls"] for row in meter[len(previews) + 1 :])
        start = sum(len(row["calls"]) for row in previews)
    else:
        # Separate, metered review of the same archived, unedited design.
        design = read(root / "design.json")
        source = read(root / "source.json")
        calls = read(root / "usage.json")
        assert calls and len(source["prior"]) + len(calls) <= 4
        start = 0
        if "input" not in source:
            assert all(c["stage"] == "system_review" for c in calls)
            assert len(calls) <= 2
            assert source["prior"][-1] == design["review_inputs"][0]["receipt"]
            assert source["wiring"] == fingerprint(design["wiring_inputs"][0])
            assert source["prior"][-1]["stage"] == "system_wiring"
            assert source["prior"][-1]["returned"] == "deepseek-flash"
            if [c["stage"] for c in source["prior"]] == [
                "system_bom",
                "system_bom",
                "system_wiring",
            ] and design.get("bill_reviews"):
                origin = predecessor(root, source)
                previous = read(origin / "design.json")
                assert source["previous"] == fingerprint(previous)
                assert previous["wiring_inputs"] == design["wiring_inputs"]
                assert previous["bill_reviews"] == design["bill_reviews"]
                earlier = read(origin / "source.json")
                usage = read(origin / "usage.json")
                assert source["prior"] == earlier["prior"] + usage[:2]
                selection_chain(
                    origin,
                    previous,
                    earlier,
                    usage,
                    transport(origin / "private-model-transcripts", usage),
                )
    if design.get("review_digest"):
        model_review.verify_record(design)
    folder = root / "private-model-transcripts"
    transcripts = transport(folder, calls)
    if meter is not None and any(receipt is None for _, receipt in transcripts[:start]):
        preview_failures(root, previews, transcripts[:start])
    if meter is None and "input" in source:
        selection_chain(root, design, source, calls, transcripts)
    for _, receipt in transcripts[start:]:
        if receipt is None:
            assert not design.get("review_digest") and not design.get("order_ready")
            assert not design.get("devices") and not any(root.glob("workbench/study-*"))
            # Live library queries use private temporary catalog projects.
            # They have no permission to create a user's schematic or PCB.
            assert all(
                f.relative_to(root).parts[0] == "part-lookups"
                and f.name == "ALECE-Catalog.eprj3"
                and f.parent.name in design["lookups"]
                for f in root.rglob("*.eprj3")
            )
            if meter is not None:
                assert not set(read(root / "events.json")["ops"]) & {
                    "start",
                    "prepare_system",
                    "preflight_system",
                }
            else:
                assert not (root / "approved-spec.json").exists()
    reviews = [e for e in design.get("model_reviews", []) if e["status"] != "skipped"]
    audit = [(i, c) for i, c in enumerate(calls, 1) if c["stage"] == "system_review"]
    assert len(reviews) == len(audit)
    if not reviews:
        assert calls and design["status"] == "incomplete"
        assert not design.get("devices") and not design.get("order_ready")
        assert all(call["stage"] != "system_review" for call in calls)
        print(
            root.name,
            "preserved failed design and",
            len(calls),
            "requests,",
            sum(receipt is None for _, receipt in transcripts),
            "without replies",
        )
        return 0
    previous = None
    for entry, (i, call) in zip(reviews, audit, strict=True):
        request, receipt = transcripts[i - 1]
        assert entry["usage"] == [call]
        if receipt is None:
            assert (
                entry["status"] == "unavailable" and entry["reason"] == call["status"]
            )
            assert not review_evidence.submitted(entry)
            assert (
                not {"response", "compiled", "feedback", "bill_before"} & entry.keys()
            )
            assert entry["input_digest"] == fingerprint(
                json.loads(request["messages"][-1]["content"])
            )
            previous = entry
            continue
        assert (
            request["model"]
            == receipt["model"]
            == call["requested"]
            == call["returned"]
            == entry["model"]
            == "deepseek-flash"
        )
        assert call["provider"] == entry["provider"] == "deepseek"
        assert call["input_tokens"] == receipt["usage"]["prompt_tokens"]
        assert call["output_tokens"] == receipt["usage"]["completion_tokens"]
        payload = json.loads(request["messages"][-1]["content"])
        assert fingerprint(payload) == entry["input_digest"]
        assert "open_pin_expected" not in payload
        assert payload.get("open_pin_groups") == entry.get("open_pin_groups")
        if entry.get("draft_checks", 0) >= 11:
            current = design["review_inputs"][entry["source"] - 1]
            assert payload["action_scope"] == acceptance_review.scope(current)
            assert payload["description"] == design["description"]
            assert payload["checks"] == design["plan"]["checks"]
            if "user_excerpts" in payload:
                assert payload["user_excerpts"] == acceptance_review.excerpts(
                    design["description"]
                )
            if current.get("draft_checks", 0) >= 34:
                assert payload["source_options"] == acceptance_review.source_options(
                    design["description"]
                )
            if current.get("draft_checks", 0) >= 35:
                assert payload["source_limits"] == acceptance_review.source_limits(
                    payload["checks"], payload["source_options"]
                )
            assert entry["criteria_binding"] == acceptance_review.binding(
                entry["input_digest"],
                payload["description"],
                payload["checks"],
                current,
            )
            if entry["status"] in ("reviewed", "applied"):
                acceptance_review.validate(entry["response"]["coverage"], payload)
        raw = design["wiring_inputs"][entry["source"] - 1]
        if "control_domains" in payload or "pcb_controls" in payload:
            original = {
                **design,
                "instances": payload["instances"],
                "assignments": payload["items"],
            }
        if "pcb_controls" in payload:
            from alece import branch_review, strap_review

            target = raw
            paired = payload.get("separate_samples", {}).get("maintenance", {})
            if "primary_pull" in paired:
                original = {
                    **original,
                    "review_inputs": design["review_inputs"][: entry["source"]],
                }
                proof, changes = strap_review.inspect(original, raw)
                assert proof == entry["strap_review"]
                assert set(changes) == {paired["sample"], paired["terminal"]}
                target = branch_review.project_contacts(target, changes)
            if entry.get("draft_checks", 0) >= 26 and entry.get("reset_contact"):
                from alece import endpoint_review

                original = {
                    **original,
                    "review_inputs": design["review_inputs"][: entry["source"]],
                }
                contact, delta = endpoint_review.reset_contact(
                    original, target, existing=True
                )
                assert (
                    contact == payload["reset_contact"] == entry["reset_contact"]
                    and delta
                )
                target = branch_review.project_contacts(target, delta)
            _, items = branch_review.inventory(original, target)
            assert payload["pcb_controls"] == control_panel.proposed_clearance(
                original, target, items
            )
        if "control_domains" in payload:
            assert payload["control_domains"] == review_evidence.control_domains(
                original, raw
            )
        table = model_review.pins(raw)
        if "pins_by_net" in payload:
            assert payload["pins_by_net"] == review_evidence.net_index(table)
        assert payload["draft"]["connections"] == raw["connections"]
        if entry.get("draft_checks", 0) >= 8:
            assert payload.get("load_contacts") == entry.get("load_contacts")
        if entry.get("draft_checks", 0) >= 9:
            assert payload.get("reference_review", {}).get(
                "shared_bypass"
            ) == entry.get("shared_bypass")
        if added := entry.get("wired_supplement"):
            assert payload["wired_supplement"] == added
            assert (
                design["added"]
                == design["review_inputs"][entry["source"] - 1]["wired_supplement"]
            )
            for ref, row in added.items():
                assert row["original_pins"] == next(
                    c["nets"] for c in raw["connections"] if c["ref"] == ref
                )
                assert row["code"] == design["instances"][ref]
        if entry.get("draft_checks", 0) >= 6:
            assert payload["check_ids"] == list(
                range(1, len(design["plan"]["checks"]) + 1)
            )
            for fact in entry.get("strap_review", {}).values():
                if branch := fact.get("maintenance"):
                    split = payload["separate_samples"]
                    assert split["maintenance"] == branch
                    assert set(split["terminals"]) == {
                        branch["sample"],
                        branch["terminal"],
                    }
                    if "primary_pull" in branch:
                        assert entry["draft_checks"] >= 43
                        assert not {branch["primary"], branch["sample"]}.intersection(
                            payload.get("bias_review", {}).get("candidates", {})
                        )
                        assert branch["primary_pull"] != branch["pull"]
                        for ref in (branch["primary_pull"], branch["pull"]):
                            assert {table[ref + ".1"], table[ref + ".2"]} == {
                                branch["before"],
                                branch["rail"],
                            }
                            assert branch["codes"][ref] == payload["instances"][ref]
                    else:
                        assert payload["bias_review"]["candidates"][branch["primary"]][
                            "loads"
                        ] == [branch["switch"]]
                    if panel := payload.get("cap_review"):
                        assert branch["switch"] in panel["service"]
                        assert branch["switch"] not in panel["operators"]
        if entry.get("wired_supplement"):
            assert payload["wired_supplement"] == entry["wired_supplement"]
        key = "prior_wiring_gaps"
        if entry.get("draft_checks", 0) >= 7:
            item = next(
                d for d in design["review_inputs"] if d["source"] == entry["source"]
            )
            assert (key in payload) == (key in entry) == (key in item)
            assert payload.get(key) == entry.get(key) == item.get(key)
            if key in payload:
                assert "prior_wiring_gaps" in request["messages"][0]["content"]
            assert entry["draft_binding"] == fingerprint(
                fingerprint(payload), raw["connections"], payload.get(key)
            )
        else:
            assert key not in payload and key not in entry
        assert payload["local"]["single_nets"] == model_review.single_nets(raw)
        if entry.get("circuit_evidence"):
            assert payload["circuit_evidence"] == entry["circuit_evidence"]
            review_evidence.verify(entry, table, model_review.single_nets(raw))
        if previous and previous["source"] == entry["source"]:
            if previous.get("feedback"):
                assert previous["feedback"] == payload["previous_review"]
                review_evidence.confirm(entry, previous["feedback"])
            elif previous.get("reason") == "length":
                assert payload["previous_review"]["reason"]
                assert not entry.get("reviewed_feedback")
                if entry.get("draft_checks", 0) >= 4:
                    assert payload["previous_review"]["truncated"] is True
                    assert request["max_tokens"] >= 6144
        (choice,) = receipt["choices"]
        if choice["finish_reason"] == "length":
            assert call["status"] == entry["reason"] == "length"
            assert entry["status"] == "unavailable"
            assert call["output_tokens"] == request["max_tokens"]
            assert not review_evidence.submitted(entry)
            assert (
                not {"response", "compiled", "feedback", "bill_before"} & entry.keys()
            )
            # A cut-off reply must still be refused by the production decoder,
            # even if it happens to end at a syntactically complete object.
            try:
                providers.decode(
                    "deepseek", json.dumps(receipt), parse=lambda x: x, text_limit=24000
                )
            except providers.ProviderError as exc:
                assert exc.reason == "length"
            else:
                raise AssertionError("截断回复未被拒绝")
        else:
            assert choice["finish_reason"] == "stop" and call["status"] == "ok"
            actual = json.loads(choice["message"]["content"])
            expected = review_evidence.submitted(entry)
            if entry.get("draft_checks", 0) >= 34:
                assert expected == entry["choice_response"]
                if entry["status"] in {"reviewed", "applied"}:
                    raw = expected["coverage"]
                    final = entry["response"]["coverage"]
                    by_check = {r["check"]: r for r in final}
                    assert len(raw) == len(by_check) == len(final)
                    for original in raw:
                        result = by_check[original["check"]]
                        key = original["source"]
                        if key in ("test", "design"):
                            assert result["origin"] == key and not result["quote"]
                        else:
                            assert result["origin"] == "user"
                            assert result["quote"] == payload["source_options"][key]
                            assert result["quote"] in design["description"]
                    for pull in expected.get("add_pulls", []):
                        if entry["draft_checks"] >= 38:
                            assert set(pull) == {"pin", "ref", "code", "rail", "reason"}
                            assert pull in entry["response"]["add_pulls"]
                            fixes = [
                                f
                                for f in expected["findings"]
                                if f["kind"] == "fix" and f["pins"] == [pull["pin"]]
                            ]
                            assert (
                                len(fixes) == 1
                                and fixes[0] in entry["response"]["findings"]
                            )
                            continue
                        assert pull["kind"] == "fix"
                        assert any(
                            f["pins"] == [pull["pin"]]
                            and all(
                                f[k] == pull[k]
                                for k in ("kind", "problem", "basis", "action")
                            )
                            for f in entry["response"]["findings"]
                        )
            if "echoed_program" in entry:
                expected = {**expected, "program": entry["echoed_program"]}
            assert fingerprint(actual) == fingerprint(expected)
            if count := mixed_clearance(design, previous, entry):
                print(root.name, count, "mixed objections retained")
        print(
            root.name,
            i,
            entry["status"],
            call["status"],
            call["output_tokens"],
            "/",
            request["max_tokens"],
            flush=True,
        )
        previous = entry
    if design.get("review_digest"):
        assert reviews[-1]["status"] in {"applied", "reviewed"}
        assert reviews[-1]["usage"][0]["status"] == "ok"
    return sum(transcripts[i - 1][1] is not None for i, _ in audit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    print(
        sum(verify(folder) for folder in parser.parse_args().folders), "份真实复核回执"
    )
