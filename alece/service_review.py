"""Compare a draft's open-pin claims with its observed maintenance contacts."""

import re

from . import electrical, som_catalog
from .circuit import require

PROMPT = """
service_notes 中的旧说明可能与接线表相反。先按实查脚号、常通触点、偏置方向和下载条件独立核实。
若现有接线正确，每个冲突写入 kind=verify 的 findings，pins 列对应主控物理脚，在 basis 中列出实际开关位号、按下时连接到哪里以及与原说明的差异，action 写明待实测的采样及启动条件。不要照抄错误说明。
不能因说明写了 NC 就摘除实接的按键或改用固件驱动。若接线不正确且未能修复，列 block。
若 service_notes 中有 pulldown，请独立核对该电阻、主启动键与辅助键，不能把辅助维护动作编进用户动作表。每项用 verify 的 pins 标出主控物理脚，basis 在同一句写明两个位号（辅助键和下拉电阻）、按下与松开分别接到哪里、能否形成用户输入。action 明确实测复位和下载。缺少证据请 block。notes 为空时无需纠正旧说明。
"""

OPEN = re.compile(
    r"(?<![A-Z0-9_])NC(?![A-Z0-9_])|未(?:接(?:线|入|通)?|连(?:接|线)?)(?:外部)?(?:电路|网络|负载)?(?=[，,。；;！!？?、\s]|$)|悬空|留空|空脚|不接外部(?:电路|网络|负载)|"
    r"\b(?:not connected|unconnected|left open|floating)\b",
    re.IGNORECASE,
)
OTHER = re.compile(
    r"(?<![A-Z0-9_])(?:[A-Z]{1,3}\d+\.\w+|(?:GP)?IO\d+)(?![A-Z0-9_])",
    re.IGNORECASE | re.ASCII,
)


def open_claim(note, pin, label):
    """Only correct an unambiguous claim about this particular physical pin."""
    names = {pin.upper(), label.upper(), "GP" + label.upper()}
    for clause in re.split(r"[，,。；;！!？?\n]", note):
        if not OPEN.search(clause) or re.search(
            r"不是|并非|不能|不得|不可|不要|未标|未设|不应|并未|避免|禁止|切勿|不再|"
            r"\b(?:never|not marked|not left|not a|no longer|must not)\b",
            clause,
            re.IGNORECASE,
        ):
            continue
        named = {m.upper() for m in OTHER.findall(clause)}
        if named and named <= names:
            return True
    return False


def inspect(record, raw):
    """Bind the disputed sentence to a unique, normally open, grounded switch."""
    check_pulls = (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0) >= 23
    if not check_pulls and not any(OPEN.search(note) for note in raw.get("issues", ())):
        return {}
    catalog = electrical.repair_catalog(record["catalog"])
    items = electrical.pending_inventory(raw, record["instances"], catalog)
    by_ref = {p["ref"]: p for p in items}
    roles = {r: row["reason"] for row in record["assignments"] for r in row["refs"]}
    access = {row["ref"]: row["access"] for row in raw["mechanical"]}
    signals = {}
    for row in raw["signals"]:
        root, _, pad = row["pin"].partition(".")
        if (
            root not in by_ref
            or pad not in by_ref[root]["pins"]
            or row["pin"] in signals
        ):
            return {}
        signals[row["pin"]] = {"role": row["role"], "net": by_ref[root]["pins"][pad]}
    result = {}
    for pin, control in electrical.hardware_controls(
        items, roles, access, signals
    ).items():
        switch = control.get("switch")
        if (
            not switch
            or control.get("series")
            or control["kind"] not in ("download", "download_aux")
        ):
            continue
        root, pad = pin.split(".")
        chip, key = by_ref[root], by_ref[switch]
        label = chip["labels"][pad]
        conflicts = [msg for msg in raw["issues"] if open_claim(msg, pin, label)]
        profile = som_catalog.CATALOG[chip["mpn"]]
        pull = control.get("pulldown") if check_pulls else None
        if (
            not (conflicts or pull)
            or not electrical.observed_module(chip, catalog[chip["code"]])
            or not electrical.observed_part(key, catalog[key["code"]])
            or switch not in access
            or (int(pad), 0) not in profile.download_straps
        ):
            continue
        result[pin] = {
            "label": label,
            "kind": control["kind"],
            "net": control["net"],
            "switch": switch,
            "contacts": {switch + "." + k: v for k, v in key["pins"].items()},
            "notes": conflicts,
            "source": f"{chip['mpn']} v{profile.revision} Tables 4-1, 4-3",
        }
        if pull:
            part = by_ref[pull]
            require(
                electrical.verified_resistor(
                    part, catalog[part["code"]], "10kΩ", existing=True
                )
                and not re.search(
                    r"辅助下载键|启动采样键|下载按键|boot button|strap key",
                    record["description"],
                    re.IGNORECASE,
                ),
                "无法确认辅助下载键只有维护用途且下拉电阻已实查",
            )
            result[pin]["pulldown"] = {
                "ref": pull,
                "code": part["code"],
                "nominal": part["nominal"],
                "pins": part["pins"],
                "role": roles[pull],
            }
    return result


def confirmed(answer, pin, proof):
    """A declared fix or a generic measurement reminder is not an attestation."""
    match = re.compile(
        rf"(?<![A-Z0-9_]){re.escape(proof['switch'])}(?![A-Z0-9_])", re.IGNORECASE
    )
    for row in answer["findings"]:
        if row["kind"] != "verify" or pin not in row["pins"]:
            continue
        for clause in re.split(r"[。；;！!？?\n]", row["basis"]):
            if not match.search(clause):
                continue
            if (pull := proof.get("pulldown")) and not (
                re.search(
                    rf"(?<![A-Z0-9_]){re.escape(pull['ref'])}(?![A-Z0-9_])",
                    clause,
                    re.IGNORECASE,
                )
                and re.search(
                    r"松开|释放|未按|常态|空闲|断开|release|idle|open",
                    clause,
                    re.IGNORECASE,
                )
                and re.search(r"按下|按压|闭合|press|closed", clause, re.IGNORECASE)
                and re.search(r"下拉|pull[ -]?down", clause, re.IGNORECASE)
                and not re.search(
                    r"上拉|为高|高电平|拉高|pull[ -]?up|\bhigh\b",
                    clause,
                    re.IGNORECASE,
                )
                and re.search(r"复位|reset", row["action"], re.IGNORECASE)
                and re.search(r"下载|download", row["action"], re.IGNORECASE)
            ):
                continue
            if re.search(
                r"未接|未连|未实接|不接|未能|不能(?!形成用户输入|产生用户输入)|不拉低|隔离|悬空|断开不|未接地|"
                r"\b(?:disconnected|unconnected|not|never)\b",
                clause,
                re.IGNORECASE,
            ):
                continue
            if re.search(
                r"接地|到地|至地|GND|拉低|低电平|"
                r"\b(?:ground|pulls? low)\b",
                clause,
                re.IGNORECASE,
            ):
                return True
    return False


def verify(proofs, answer):
    for pin, proof in proofs.items():
        require(
            confirmed(answer, pin, proof),
            f"{pin} 的空脚说明与实际触点冲突，须在 verify 的 basis 核实开关位号和按下路径",
        )


def verify_pins(proofs, parts):
    mapped = {d["ref"]: d for d in parts}
    for pin, proof in proofs.items():
        root, pad = pin.split(".")
        key = mapped[proof["switch"]]
        if pull := proof.get("pulldown"):
            part = mapped[pull["ref"]]
            require(
                all(part[k] == pull[k] for k in ("code", "nominal", "pins"))
                and electrical.auxiliary_pull(
                    part, proof["net"], pull["role"], proof["label"]
                )
                and {p["ref"] for p in parts if proof["net"] in p["pins"].values()}
                == {root, key["ref"], pull["ref"]},
                "辅助下载支路的下拉、负载或实际连接已变化",
            )
        require(
            mapped[root]["pins"][pad] == proof["net"]
            and mapped[root]["labels"][pad] == proof["label"]
            and {key["ref"] + "." + n: net for n, net in key["pins"].items()}
            == proof["contacts"]
            and electrical.switch_matches(key, key)
            and electrical.switch_valid(key)
            and set(key["pins"].values()) == {proof["net"], "GND"},
            "实接的维护键或采样脚与复核依据不符",
        )


def download_note(controls, note):
    """Do not mistake a dedicated strap switch for one-button automatic entry."""
    candidates = [
        (pin, row["switch"])
        for pin, row in controls.items()
        if row.get("kind") == "download"
        and row.get("switch")
        and re.search(
            rf"(?<![A-Z0-9_]){re.escape(row['switch'])}(?![A-Z0-9_])",
            note,
            re.IGNORECASE,
        )
    ]
    if len(candidates) != 1:
        return []
    pin, key = candidates[0]
    updated = re.sub(
        r"(?:未设置|无|没有|未提供)独立(?:的)?下载(?:按键|键|按钮)",
        f"{key} 是实接 {pin} 的下载选择键，不能单凭该键保证进入下载模式",
        note,
    )
    return [updated] if updated != note else []


def corrected(proofs, note):
    result = []
    for pin, proof in proofs.items():
        if note not in proof["notes"]:
            continue
        mode = (
            "辅助下载键单独按下不能进入下载模式。"
            if proof["kind"] == "download_aux"
            else "松开后正常启动需为高，按下用于下载。"
        )
        result.append(
            f"{pin}（{proof['label']}）实接 {proof['net']}，按下 {proof['switch']} 时接地。"
            + mode
            + "须实测复位时的电平、保持时间和实际下载。"
        )
    # Preserve independent warnings in a compound note.
    if result:
        retained = [
            clause
            for clause in re.split(r"[。；;\n]", note)
            if clause.strip()
            and not any(
                open_claim(clause, pin, fact["label"]) for pin, fact in proofs.items()
            )
        ]
        result.extend(retained)
    return result
