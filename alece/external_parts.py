"""User-sourced parts are independent of stock, library and fabrication evidence."""

import hashlib
import io
import json
import math
import re
import subprocess
import zipfile
from base64 import b64encode
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from . import local_tools, mechanical, providers, requirements

MX = r"(?<![a-z])(?:cherry\s*MX(?:2A)?(?![a-z0-9])|MX(?:2A)?(?:-[a-z0-9]{4})?(?![a-z0-9])\s*(?:(?:[35三五]\s*(?:脚|针|pin)|热插拔)\s*)*+(?:机械键盘开关|机械键盘轴|机械轴|键轴|轴体|轴|[青茶红黑银]轴|switch(?:es)?))"
SWITCH = MX + r"|机械轴(?:体)?|机械键轴|机械键盘轴|键轴"
CAP = r"(?:\d+(?:\.\d+)?\s*U\s*)?(?:键帽|keycaps?)"
BUY = r"(?:自行购买|自行采购|自己买|自购|自备|外购|另购)"
PINS = r"(?:[35三五]\s*(?:脚|针|pin)\s*)?"
COUNT = requirements.NUM + r"(?:个|颗|只|枚|把|台)?\s*"
SCRIPT = Path(__file__).with_name("skills") / "external_step.py"


# Only these exact Keyboardio files use the Y-up datum. See docs/external-parts.md.
REFERENCE = {
    "7a06d112acc9c4c61b326c96370491a768bfc6a90a4362d64d0c42fb885a2f40": ("switch", 7.0),
    "af8a988dca65073c1ceec507662236df1f4f6eaa810a4bc7f51e7c48c9a394a3": ("cap", 11.6),
}


def requires_layout(text):
    spec = plan(text)
    return bool(spec and spec["requires_layout"])


def _requested(pattern, clause):
    # Keep negation in scope through qualifiers in “不要自购 4 颗 MX 轴”.
    prefix = rf"(?:{BUY}\s*)?(?:{COUNT})?{PINS}"
    return requirements.positive(
        rf"(?:{prefix}(?:{SWITCH}|{CAP})(?:和|与|或|、))?{prefix}(?:{pattern})", clause
    )


def _centres(count, columns, pitch):
    """Keep large regular arrays parametric if coordinate JSON exceeds the UI budget."""
    rows = []
    remaining = providers.LIMIT - len("[]")
    # Even the shortest pair occupies at least [0,0]. Do not expand an
    # arbitrarily large integer supplied in a single user sentence.
    if count * len("[0,0]") > remaining:
        return []
    for i in range(count):
        point = [
            round((i % columns + 0.5) * pitch, 4),
            round((i // columns + 0.5) * pitch, 4),
        ]
        remaining -= len(json.dumps(point, separators=(",", ":"))) + bool(i)
        if remaining < 0:
            return []
        rows.append(point)
    return rows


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
            switch
            or wants(BUY)
            or not re.search(r"大(?:号|尺寸)?键帽|键帽(?:(?!不|和|与).)*?大", c)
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
        if switch and re.fullmatch(
            rf"(?:用户|轴体|轴座|热插拔轴座)?\s*{BUY}(?:热插拔轴座|轴座|轴体)?",
            c.strip(),
        ):
            continue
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
            r"(?:预留|占位)(?:空间|尺寸)?\s*[:：]?\s*(\d+(?:\.\d+)?)\s*[×x*]\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)",
            text,
            re.IGNORECASE,
        )
        if len(dims) == 1 and all(
            math.isfinite(float(x)) and float(x) > 0 for x in dims[0]
        ):
            width, height = map(float, dims[0])
            result.update(
                size_mm=[width, height],
                centres_mm=[[width / 2, height / 2]],
                note="按输入尺寸预留一处矩形空间。左上为原点，未绑定板框、焊盘和安装孔。",
            )
    if items:
        # Counts in unrelated clauses (LEDs, encoders, pins) are not key counts.
        pattern = (
            COUNT
            + PINS
            + r"(?:"
            + SWITCH
            + "|"
            + CAP
            + r"|独立按键|按键|键位|键(?!盘))"
        )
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
            r"(?:键距|中心距|pitch)\s*(?:为|[:：=])?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)",
            text,
            re.IGNORECASE,
        )
        pitches += re.findall(
            r"(?<![.\d])(\d+(?:\.\d+)?)\s*(?:mm|毫米)\s*(?:键距|中心距|pitch)",
            text,
            re.IGNORECASE,
        )
        pitch = float(pitches[0]) if pitches else 19.05
        sizes = re.findall(r"(\d+(?:\.\d+)?)\s*U(?![a-z])", text, re.IGNORECASE)
        # Only infer a grid if both axes are explicitly named, never from a board size.
        grid_pattern = requirements.NUM + r"[行排]\s*" + requirements.NUM + "列"
        grid_pattern = rf"(?:{grid_pattern})|(?:{requirements.NUM}[×x*]\s*{requirements.NUM}(?:排列|排布|布局|键位))"
        # Repeating a dimension in a clarification does not create another grid.
        grids = {
            tuple(requirements.number(n) for n in match if n)
            for match in re.findall(grid_pattern, text)
        }
        grid = next(iter(grids)) if len(grids) == 1 else ()
        remaining = re.sub(grid_pattern, "", text) if grid else text
        custom = re.search(
            r"矮轴|磁轴|光轴|low[- ]?profile|异形|空格键|分体|错列|卫星轴|\d\s*[×x*]\s*\d|[排行列]布置|[一二两三四五六七八九十\d][排行列]|(?:键帽|键宽)[为用宽约:： ]*\d+(?:\.\d+)?\s*(?:mm|毫米)|\d+\s*(?:mm|毫米)\s*(?:宽的?)?键帽",
            remaining,
            re.IGNORECASE,
        )
        pitch_mentions = len(re.findall(r"键距|中心距|pitch", text, re.IGNORECASE))
        legs = {
            3 if p in "3三" else 5
            for p in re.findall(r"([35三五])\s*(?:脚|针|pin)", text, re.IGNORECASE)
        }
        if (
            mx
            and len(legs) <= 1
            and count is not None
            and count > 0
            and len(grids) <= 1
            and not custom
            and (not grid or grid[0] * grid[1] == count)
            and all(Decimal(u) == 1 for u in sizes)
            and math.isfinite(pitch)
            and pitch >= 19.05
            and len(pitches) == pitch_mentions
            and len(set(map(Decimal, pitches))) <= 1
        ):
            columns = grid[1] if grid else (count if count <= 4 else (count + 1) // 2)
            rows = (count + columns - 1) // columns
            try:
                size = [round(n * pitch, 4) for n in (columns, rows)]
            except OverflowError:
                size = []
            if not size or not all(
                math.isfinite(n) and math.ulp(n) < pitch for n in size
            ):
                result["note"] = "键区尺寸超出可准确表示的范围，请核对键数与单位。"
                result["items"].extend(other)
                return result
            result.update(
                mx={
                    "legs": next(iter(legs), 5),
                    "socket": any(r == "socket" for r, _, _ in items),
                    "columns": columns,
                    "rows": rows,
                    "pitch_mm": pitch,
                },
                pitch_mm=pitch,
                size_mm=size,
                centres_mm=_centres(count, columns, pitch),
                note=f"1U 等距预留草图 · 键距 {pitch:g} mm（{'按输入' if pitches else '暂定'}）。原点在预留区左上，向右、向下为正。不是板框、焊盘或开孔图。",
            )
            if not result["centres_mm"]:
                result["note"] += (
                    f" 完整坐标超过 {providers.LIMIT:,} 字节，保留 {rows} 行、{columns} 列、"
                    f"{count} 个位置。按行顺序填充，行列从 1 起算，中心为"
                    " ((列号 − 0.5) × 键距, (行号 − 0.5) × 键距)，未展开装配。"
                )
        elif mx:
            result["note"] = (
                "请核对键数、键宽、键距和排列。预留草图按等距 1U、键距至少 19.05 mm 估算，不猜测特殊键位。"
            )
    if items and other:
        result["note"] += " 其他自购件未定位，不纳入本次键位装配。"
    result["items"].extend(other)
    return result


def native_mx(text):
    """Only bind known, complete 1U assemblies; keep all other requests editable."""
    spec = plan(text)
    if not spec or not spec.get("mx") or not spec["centres_mm"]:
        return None
    if {r["role"] for r in spec["items"]} - {"switch", "cap", "socket"} or not any(
        r["role"] == "cap" for r in spec["items"]
    ):
        return None
    if re.search(
        r"无定位板|不(?:需要|用|要|带)定位板|无钢板|无板|无焊盘|矩阵|二极管|反装|南向|卫星轴|非标|MX2A|MX-[A-Z0-9]{4}|混用|混合|侧装|矮轴|磁轴|光轴|异形|(?:[01246789四六七八九])脚",
        text,
        re.IGNORECASE,
    ):
        return None
    if re.search(
        r"大(?:号|尺寸)?键帽|宽键帽|加大键|侧刻异形|[\d.]\s*(?:mm|毫米)\s*(?:厚的?)?定位板|(?:定位板|行程|板厚|开孔|孔径)[^，,。；;]*?\d+(?:\.\d+)?\s*(?:mm|毫米)",
        text,
        re.IGNORECASE,
    ):
        return None
    if spec["mx"]["socket"] and re.search(r"焊接式|直接焊|直焊", text):
        return None
    return {**spec["mx"], "count": len(spec["centres_mm"])}


_MODEL_KEY = r"(switch|socket|cap|other)-([a-f0-9]{64})"


def library_entries(folder):
    """Keep each original basename separate from its role and content digest."""
    entries = []
    if not folder.is_dir() or folder.resolve() != folder:
        return entries
    for item in sorted(folder.iterdir()):
        if item.resolve() != item:
            continue
        if match := re.fullmatch(_MODEL_KEY, item.name):
            if not item.is_dir():
                continue
            files = list(item.iterdir())
            if len(files) != 1:
                continue
            path = files[0]
            if path.suffix.lower() not in (".stp", ".step"):
                continue
            name = path.name
        elif match := re.fullmatch(_MODEL_KEY + r"-(.+)\.step", item.name):
            # Existing flat copies stored a shortened, sanitised label.
            path, name = item, match[3]
        else:
            continue
        if path.is_file() and path.resolve() == path:
            entries.append(
                {"role": match[1], "id": match[2], "name": name, "path": path}
            )
    return entries


def _remember_model(library, role, model, source):
    key = f"{role}-{model['sha256']}"
    name = model["file"]
    if (
        not re.fullmatch(_MODEL_KEY, key)
        or Path(name).name != name
        or Path(name).suffix.lower() not in (".stp", ".step")
        or library.resolve() != library
    ):
        raise ValueError("本机模型库路径或名称无效。")
    # A directory component for the digest leaves the entire filename component
    # available. Never overwrite an existing model or follow a redirected path.
    folder = library / key
    folder.mkdir(exist_ok=True)
    if folder.resolve() != folder or any(folder.iterdir()):
        raise ValueError("本机模型库目录已改变或已有副本。")
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != model["sha256"]:
        raise ValueError("模型内容已改变，未保存到本机模型库。")
    with (folder / name).open("xb") as stream:
        stream.write(raw)


def assemble(spec, *, native=None, library=None, selected=None, remember=False):
    """Accept picker files or exact IDs from the user's own local library."""
    exe = mechanical.executable()
    if not exe or not spec or not spec["centres_mm"]:
        raise ValueError("请先配置 FreeCAD 并确认预留尺寸或等距键位。")
    models = {}
    selected = {} if selected is None else selected
    if (
        type(remember) is not bool
        or not isinstance(selected, dict)
        or not all(isinstance(v, str) for v in selected.values())
    ):
        raise ValueError("模型选择无效。")
    entries = library_entries(library) if library else []
    binding = None
    with TemporaryDirectory(prefix="alece-external-") as tmp:
        root = Path(tmp)
        if native:
            binding = json.loads((native / "case/mx.json").read_bytes())
            if binding["mx"] != {**spec["mx"], "count": len(spec["centres_mm"])}:
                raise ValueError("工程与预留基准不符。")
            for name in ("board", "plate", "base", "lid", "spacer"):
                path = (
                    native
                    / ("manufacturing-review" if name == "board" else "case")
                    / (name + ".step")
                )
                if (
                    not path.is_file()
                    or path.resolve() != path
                    or path.stat().st_size > 32_000_000
                ):
                    raise ValueError("缺少已核对的原生板或结构 STEP。")
                raw = path.read_bytes()
                binding.setdefault("sha256", {})[name] = hashlib.sha256(raw).hexdigest()
                (root / (name + ".step")).write_bytes(raw)
        roles = {item["role"] for item in spec["items"]}
        if binding:
            roles.discard("socket")
        if "pitch_mm" in spec:
            roles.discard("other")
        if selected.keys() - roles:
            raise ValueError("选择了与此次装配不符的模型角色。")
        for item in spec["items"]:
            role = item["role"]
            if role not in roles:
                continue
            cached = None
            if role in selected:
                cached = next(
                    (
                        e
                        for e in entries
                        if e["role"] == role and e["id"] == selected[role]
                    ),
                    None,
                )
                if not cached:
                    raise ValueError("请重新选择本机库中的模型。")
            filename = cached["path"] if cached else local_tools.browse(role)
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
            if cached and digest != cached["id"]:
                raise ValueError("模型库文件已更改，请重新选择。")
            expected, lift = REFERENCE.get(digest, (role, 0))
            if role == "switch" and lift and spec.get("mx", {}).get("legs") == 3:
                raise ValueError("该参考轴有五脚，三脚轴请选实际三脚模型。")
            if expected != role:
                raise ValueError("选中的参考文件与当前角色不符。请按顺序选择模型。")
            models[role] = {
                "file": cached["name"] if cached else path.name,
                "rotate_z_deg": 180 if role == "switch" and lift else 0,
                "sha256": digest,
                "rotate_x_deg": 90 if lift else 0,
                "lift_mm": lift,
            }
            (root / f"{role}.step").write_bytes(raw)
        data = {
            "binding": binding,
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
            timeout=180 if binding else 90,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        report = json.loads((root / "checked.json").read_text("ascii"))
        if report["instances"] != len(models) * len(spec["centres_mm"]):
            raise ValueError("装配体回读数量异常。")
        output = mechanical.read_step(root / "assembly.step", 48_000_000)
        manifest = {
            "reservation": spec,
            "models": models,
            "readback": report,
            "status": "仅装配 models 中列出的用户指定模型，未验证料号、孔位、行程和装配配合。STEP 坐标为 (x, -y, 0)，PCB 顶面为 Z=0。",
        }
        if binding:
            manifest["binding"] = binding
            manifest["status"] = (
                "原生 PCB 键区装配，原点为板框左下，PCB 顶面 Z=0。按位号绑定，非键区器件不参与。未验证轴芯运动、触点及实物配合。"
            )
        if remember and library:
            if library.resolve() != library:
                raise ValueError("本机模型库路径已改变。")
            library.mkdir(parents=True, exist_ok=True)
            for role, model in models.items():
                if role in selected or any(
                    e["id"] == model["sha256"] and e["role"] == role for e in entries
                ):
                    continue
                _remember_model(library, role, model, root / f"{role}.step")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("assembly.step", output)
            archive.writestr(
                "assembly.json", json.dumps(manifest, ensure_ascii=False, indent=2)
            )
        return {
            "zip": b64encode(buf.getvalue()).decode("ascii"),
            "models": models,
            "report": report,
        }
