"""Negative cases for the actual LCEDA copper, solder-mask and stencil exports."""

import json
import re

from alece import pcb_delivery as package


def native_rules(data, key, reject):
    """Keep all Gerber files unchanged while altering only the board rules."""
    lines = data.decode("utf-8-sig").splitlines(keepends=True)
    for i, line in enumerate(lines):
        if not line.startswith('{"type":"RULE"'):
            continue
        head, body = line.split("||", 1)
        tag = json.loads(json.loads(head)["id"])[1]
        if tag not in ("SOLDER", "PASTE"):
            continue
        changed = lines.copy()
        changed[i] = ""
        reject("missing native " + tag, {key: "".join(changed).encode()})
        if tag == "SOLDER":
            for field in ("padTopExpan", "padBotExpan"):
                values, tail = body.rsplit("|", 1)
                rule = json.loads(values)
                rule["ruleContext"][field] += 1
                changed[i] = head + "||" + json.dumps(rule) + "|" + tail
                reject("altered native " + field, {key: "".join(changed).encode()})


def examples(layers, cam, reject):
    for key, data in layers.items():
        ext = key.split(".")[-1]
        if ext not in ("GTL", "GBL", "GTS", "GBS", "GTP", "GBP"):
            continue
        # LCEDA can declare an unused tool before the one it actually selects.
        # Change one selected tool of each kind, including the first pad tool.
        active = set(re.findall(rb"G54D(\d+)\*", data))
        seen = set()
        for tool in re.finditer(rb"%ADD(\d+)(C|O|R|RoundRect),([\d.]+)", data):
            if tool[1] not in active or tool[2] in seen:
                continue
            seen.add(tool[2])
            size = f"{float(tool[3]) + 0.01:.5f}".encode()
            changed = data[: tool.start(3)] + size + data[tool.end(3) :]
            reject(
                f"{ext} enlarged {tool[2].decode()} tool D{tool[1].decode()}",
                {cam: package._zip({**layers, key: changed})},
            )
        start = data.index(b"G04 Pad Start*")
        end = data.index(b"G04 Pad End*", start)
        commands = list(re.finditer(rb"G01X(\d+)Y(\d+)D03\*", data[start:end]))
        if commands:
            # Keep a separate case for mounts. Choose a component land as well.
            indices = (
                (0, -1) if len(commands) > 1 and ext not in ("GTP", "GBP") else (0,)
            )
            for index in indices:
                m = commands[index]
                left, right = data[: start + m.start()], data[start + m.end() :]
                pos = m[0]
                for label, token in (
                    (
                        "moved",
                        b"G01X"
                        + str(int(m[1]) + 1250).encode()
                        + b"Y"
                        + m[2]
                        + b"D03*",
                    ),
                    ("missing", b""),
                    ("duplicate", pos + b"\n" + pos),
                ):
                    new = left + token + right
                    reject(
                        f"{ext} pad {index} {label}",
                        {cam: package._zip({**layers, key: new})},
                    )
        if ext not in ("GTP", "GBP"):
            continue
        obj = re.search(rb"G36\*.*?G37\*", data, re.DOTALL)
        if obj:
            before, after = data[: obj.start()], data[obj.end() :]
            moved = re.sub(
                rb"X(\d+)Y(\d+)D01\*",
                lambda v: b"X" + str(int(v[1]) + 6).encode() + b"Y" + v[2] + b"D01*",
                obj[0],
                count=1,
            )
            assert obj[0] != moved
            for label, token in (
                ("missing", b""),
                ("vertex", moved),
                ("duplicate", obj[0] + b"\n" + obj[0]),
                ("clear", b"%LPC*%\n" + obj[0] + b"\n%LPD*%"),
            ):
                reject(
                    f"{ext} custom {label}",
                    {cam: package._zip({**layers, key: before + token + after})},
                )
