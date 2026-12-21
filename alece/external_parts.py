"""User-sourced parts are independent of stock, library and fabrication evidence."""

import hashlib
import io
import json
import re
import subprocess
import zipfile
from base64 import b64encode
from pathlib import Path
from tempfile import TemporaryDirectory

from . import local_tools, mechanical, requirements

MX = r"(?<![a-z])(?:cherry\s*MX(?:2A)?(?![a-z0-9])|MX(?:2A)?(?:-[a-z0-9]{4})?(?![a-z0-9])\s*(?:机械键盘开关|机械键盘轴|机械轴|键轴|轴体|轴|[青茶红黑银]轴|switch(?:es)?))"
SWITCH = MX + r"|机械轴(?:体)?|机械键轴|机械键盘轴|键轴"
CAP = r"(?:\d+(?:\.\d+)?\s*U\s*)?(?:键帽|keycaps?)"
BUY = r"(?:自行购买|自行采购|自己买|自购|自备|外购|另购)"
COUNT = requirements.NUM + r"(?:个|颗|只|枚|把|台)?\s*"
SCRIPT = Path(__file__).with_name("skills") / "external_step.py"


# Only these exact Keyboardio files use the Y-up datum. See docs/external-parts.md.
REFERENCE = {
    "7a06d112acc9c4c61b326c96370491a768bfc6a90a4362d64d0c42fb885a2f40": ("switch", 6.5),
    "af8a988dca65073c1ceec507662236df1f4f6eaa810a4bc7f51e7c48c9a394a3": ("cap", 11.1),
}


def requires_layout(text):
    spec = plan(text)
    return bool(spec and spec["requires_layout"])


def _requested(pattern, clause):
    # Keep negation in scope through qualifiers in “不要自购 4 颗 MX 轴”.
    prefix = rf"(?:{BUY}\s*)?(?:{COUNT})?"
    return requirements.positive(
        rf"(?:{prefix}(?:{SWITCH}|{CAP})(?:和|与|或|、))?{prefix}(?:{pattern})", clause
    )


def plan(text):
    """Derive reservations from user facts only; never put them in the SMT BOM."""
    clauses = list(requirements.user_clauses(text))

    def wants(pattern):
        return any(_requested(pattern, c) for c in clauses)

    switch = wants(SWITCH)
    cap = any(
        _requested(CAP, c)
        and not re.search(r"打印|自制|建模", c)
        and (
            switch or wants(BUY) or not re.search(r"大(?:号|尺寸)?键帽|键帽.{0,4}大", c)
        )
        for c in clauses
    )
    items = []
    if switch:
        items.append(
            ("switch", "机械轴体", "核对具体型号、定位柱、焊脚、定位板与按压行程")
        )
        if wants(r"热插拔|hot[- ]?swap"):
            items.append(("socket", "热插拔轴座", "另核对轴座焊盘、朝向和板底净空"))
    if cap or (switch and not re.search(CAP + r"|裸轴|只要轴体", text, re.IGNORECASE)):
        items.append(
            (
                "cap",
                "键帽" if cap else "键帽（建议配套）",
                "仅装配，核对十字柄、键宽、高度和行别",
            )
        )
    other = []
    for c in requirements.user_clauses(
        text, split=lambda t: re.split(r"[，,。；;！？!?\n]", t)
    ):
        if requirements.positive(BUY, c) and not re.search(
            SWITCH + "|" + CAP, c, re.IGNORECASE
        ):
            qty = re.search(
                BUY + r"\s*" + requirements.NUM + r"(?:个|只|枚|台|条|根)", c
            )
            other.append(
                {
                    "role": "other",
                    "label": c,
                    "quantity": requirements.number(qty[1]) if qty else None,
                    "check": "核对固定方式、接口和外形图",
                }
            )
    if not items and not other:
        return None
    result = {
        "items": [],
        "requires_layout": bool(items)
        or any(
            not re.fullmatch(
                rf"{BUY}\s*(?:{COUNT}(?:条|根)?)?(?:USB\s*)?(?:数据线|电源线|耳机)",
                o["label"].strip(),
                re.IGNORECASE,
            )
            for o in other
        )
        or bool(re.search(r"预留|占位", text)),
        "centres_mm": [],
        "note": "待确认规格和安装基准，未在 PCB 上放置。",
    }
    if not result["requires_layout"]:
        result["note"] = "板外自备附件，不占板上位置。请核对接口。"
    if (
        not items
        and len(other) == 1
        and other[0]["quantity"] in (None, 1)
        and not re.search(r"和|与|、|以及|还有", other[0]["label"])
    ):
        dims = re.findall(
            r"(?:预留|占位)(?:空间|尺寸)?\s*[:：]?\s*(\d{1,3}(?:\.\d{1,3})?)\s*[×x*]\s*(\d{1,3}(?:\.\d{1,3})?)\s*(?:mm|毫米)",
            text,
            re.IGNORECASE,
        )
        if len(dims) == 1 and all(1 <= float(x) <= 500 for x in dims[0]):
            width, height = map(float, dims[0])
            result.update(
                size_mm=[width, height],
                centres_mm=[[width / 2, height / 2]],
                note="按输入尺寸预留一处矩形空间。左上为原点，未绑定板框、焊盘和安装孔。",
            )
    if items:
        # Counts in unrelated clauses (LEDs, encoders, pins) are not key counts.
        pattern = COUNT + r"(?:" + SWITCH + "|" + CAP + r"|独立按键|按键|键位|键(?!盘))"
        counts = {
            requirements.number(m[1])
            for c in clauses
            for m in re.finditer(pattern, c, re.IGNORECASE)
            if not re.search(r"[fF]$", c[: m.start()])
            and not requirements.negated(c[: m.start()])
        }
        count = (
            next(iter(counts))
            if len(counts) == 1
            and not re.search(r"至少|至多|大约|左右|[0-9]\s*[-~至到]\s*\d", text)
            else None
        )
        result["items"] = [
            {"role": r, "label": n, "quantity": count, "check": c} for r, n, c in items
        ]
        mx = wants(MX) or (switch and wants(r"(?<![a-z])MX(?:2A)?(?![a-z0-9])"))
        if mx:
            result["items"][0]["label"] = "MX 机械轴体"
        pitches = re.findall(
            r"(?:键距|中心距|pitch)\s*(?:为|[:：=])?\s*(\d{1,3}(?:\.\d{1,3})?)\s*(?:mm|毫米)",
            text,
            re.IGNORECASE,
        )
        pitches += re.findall(
            r"(\d{1,3}(?:\.\d{1,3})?)\s*(?:mm|毫米)\s*(?:键距|中心距|pitch)",
            text,
            re.IGNORECASE,
        )
        pitch = float(pitches[0]) if pitches else 19.05
        sizes = re.findall(r"(\d+(?:\.\d+)?)\s*U(?![a-z])", text, re.IGNORECASE)
        # Only infer a grid if both axes are explicitly named, never from a board size.
        grid_pattern = requirements.NUM + r"[行排]\s*" + requirements.NUM + "列"
        grids = re.findall(grid_pattern, text)
        grid = [requirements.number(n) for n in grids[0]] if len(grids) == 1 else []
        remaining = re.sub(grid_pattern, "", text, count=1) if grid else text
        custom = re.search(
            r"矮轴|磁轴|光轴|low[- ]?profile|异形|空格键|分体|错列|卫星轴|\d\s*[×x*]\s*\d|[排行列]布置|[一二两三四五六七八九十\d][排行列]|(?:键帽|键宽)[为用宽约:： ]{0,4}\d+(?:\.\d+)?\s*(?:mm|毫米)|\d+\s*(?:mm|毫米)\s*(?:宽的?)?键帽",
            remaining,
            re.IGNORECASE,
        )
        pitch_mentions = len(re.findall(r"键距|中心距|pitch", text, re.IGNORECASE))
        if (
            mx
            and count is not None
            and 1 <= count <= 12
            and not custom
            and (not grid or grid[0] * grid[1] == count)
            and all(float(u) == 1 for u in sizes)
            and 19.05 <= pitch <= 30
            and len(pitches) == pitch_mentions <= 1
        ):
            columns = grid[1] if grid else (count if count <= 4 else (count + 1) // 2)
            rows = (count + columns - 1) // columns
            result.update(
                pitch_mm=pitch,
                size_mm=[
                    round(columns * pitch, 4),
                    round(rows * pitch, 4),
                ],
                centres_mm=[
                    [
                        round((i % columns + 0.5) * pitch, 4),
                        round((i // columns + 0.5) * pitch, 4),
                    ]
                    for i in range(count)
                ],
                note=f"1U 等距预留草图 · 键距 {pitch:g} mm（{'按输入' if pitches else '暂定'}）。原点在预留区左上，向右、向下为正。不是板框、焊盘或开孔图。",
            )
        elif mx:
            result["note"] = (
                "请核对键数、键宽和排列。仅对 1–12 个等距 1U 键生成预留草图，不猜测特殊键位。"
            )
    if items and other:
        result["note"] += " 其他自购件未定位，不纳入本次键位装配。"
    result["items"].extend(other)
    return result


def assemble(spec):
    """Only the native picker can supply a path. Model files stay on the local machine."""
    exe = mechanical.executable()
    if not exe or not spec or not spec["centres_mm"]:
        raise ValueError("请先配置 FreeCAD 并确认预留尺寸或等距键位。")
    models = {}
    with TemporaryDirectory(prefix="alece-external-") as tmp:
        root = Path(tmp)
        for item in spec["items"]:
            role = item["role"]
            if role == "other" and "pitch_mm" in spec:
                continue
            filename = local_tools.browse(role)
            if not filename:
                return {"cancelled": True}
            path = Path(filename)
            if (
                path.suffix.lower() not in (".step", ".stp")
                or not path.is_file()
                or path.stat().st_size > 16_000_000
            ):
                raise ValueError("请选择不超过 16 MB 的 STEP 文件。")
            with path.open("rb") as stream:
                raw = stream.read(16_000_001)
            if len(raw) > 16_000_000:
                raise ValueError("请选择不超过 16 MB 的 STEP 文件。")
            digest = hashlib.sha256(raw).hexdigest()
            if not raw.lstrip().startswith(b"ISO-10303-21;") or digest in {
                m["sha256"] for m in models.values()
            }:
                raise ValueError("模型格式错误或不同角色重复使用同一文件。")
            expected, lift = REFERENCE.get(digest, (role, 0))
            if expected != role:
                raise ValueError("选中的参考文件与当前角色不符。请按顺序选择模型。")
            models[role] = {
                "file": path.name,
                "sha256": digest,
                "rotate_x_deg": 90 if lift else 0,
                "lift_mm": lift,
            }
            (root / f"{role}.step").write_bytes(raw)
        data = {
            "lifts": {r: m["lift_mm"] for r, m in models.items()},
            "centres": spec["centres_mm"],
            "cell": [spec["pitch_mm"]] * 2 if "pitch_mm" in spec else spec["size_mm"],
        }
        (root / "input.json").write_text(json.dumps(data), "ascii")
        subprocess.run(
            [str(exe), "-I", str(SCRIPT)],
            cwd=root,
            env=mechanical.worker_env(exe),
            check=True,
            timeout=90,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        report = json.loads((root / "checked.json").read_text("ascii"))
        output = root / "assembly.step"
        if (
            report["instances"] != len(models) * len(spec["centres_mm"])
            or not 128 < output.stat().st_size <= 48_000_000
        ):
            raise ValueError("装配体回读数量或大小异常。")
        manifest = {
            "reservation": spec,
            "models": models,
            "readback": report,
            "status": "仅装配 models 中列出的用户指定模型，未验证料号、孔位、行程和装配配合。STEP 坐标为 (x, -y, 0)，PCB 顶面为 Z=0。",
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(output, "assembly.step")
            archive.writestr(
                "assembly.json", json.dumps(manifest, ensure_ascii=False, indent=2)
            )
        return {
            "zip": b64encode(buf.getvalue()).decode("ascii"),
            "models": models,
            "report": report,
        }
