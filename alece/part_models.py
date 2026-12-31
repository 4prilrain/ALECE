"""Optional manufacturer geometry for an exact, independently measured land pattern."""

import math
import os
import time
import urllib.error
import urllib.request
from hashlib import sha256
from http.client import IncompleteRead
from pathlib import Path
from tempfile import NamedTemporaryFile

from .circuit import require

# Espressif WROOM-1 v1.4 p.44, drawing and linked STEP. Dimensions in mm.
# Positive Y points toward the antenna, datum is at the centre of the pad rows.
MODELS = {
    (
        "ESP32-C6-WROOM-1-N8",
        "C5366877",
        "ESPRESSIF(乐鑫)",
        "SMD,25.5x18mm",
        "4ddb69cf57c740f48743694fcb5e392f",
    ): {
        "url": "https://www.espressif.com/sites/default/files/3dmodel/ESP32-C6-WROOM-1.STEP",
        "sha256": "9565ee695edb06a09ae9a7017485ac54391e0ba9f0cab58609fd185e6351f4ac",
        "source": "Espressif ESP32-C6-WROOM-1 v1.4 Fig.11-1, manufacturer V1 STEP",
        "size": [18, 25.5, 3.16558],
        "solids": 207,
        "datum": [9, 9.755],
        "anchors": {
            "1": [-8.75, 8.255],
            "14": [-8.75, -8.255],
            "15": [8.75, -8.255],
            "28": [8.75, 8.255],
            "29": [-2.755, 3.785],
            "37": [-0.255, 1.285],
        },
    }
}


def identity(part):
    return tuple(part.get(k) for k in ("mpn", "code", "maker", "package", "footprint"))


def model_for(part, row):
    profile = MODELS.get(identity(part))
    ref = part["ref"]
    require(
        profile
        and row["ref"] == ref
        and row["code"] == part["code"]
        and row["side"] == 1
        and row["at"][2] == 0,
        "缺少可定位的原厂三维模型",
    )
    x, y, _ = row["at"]
    for number, expected in profile["anchors"].items():
        (pad,) = [p for p in row["geometry"] if p["number"] == number]
        measured = [(pad["x"] - x) * 0.0254, (pad["y"] - y) * 0.0254]
        require(
            pad["layer"] == 1 and math.dist(measured, expected) < 0.01,
            "原厂模型与实际焊盘不匹配",
        )
    return {
        **profile,
        "model": part["mpn"],
        "file": "part-" + profile["sha256"] + ".step",
    }


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


MAX_STEP = 32_000_000
RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


def checked_model(model):
    """The configuration must be reproducible from a single trusted profile."""
    matches = [
        profile
        for (mpn, *_), profile in MODELS.items()
        if model.get("model") == mpn and model.get("sha256") == profile["sha256"]
    ]
    require(len(matches) == 1, "没有唯一的原厂模型")
    (profile,) = matches
    filename = "part-" + profile["sha256"] + ".step"
    require(
        model == {**profile, "model": model["model"], "file": filename}, "模型来源不符"
    )
    return profile


def _verified(data, profile):
    require(
        0 < len(data) <= MAX_STEP and sha256(data).hexdigest() == profile["sha256"],
        "原厂模型校验失败",
    )
    return data


def verify_file(path, profile):
    require(
        path.resolve() == path and path.is_file() and path.stat().st_size <= MAX_STEP,
        "原厂模型路径或大小异常",
    )
    with path.open("rb") as source:
        return _verified(source.read(MAX_STEP + 1), profile)


def _cache_path(cache, model):
    key = sha256(model["url"].encode("utf8")).hexdigest()
    path = cache / key / model["file"]
    require(path.resolve() == path, "模型缓存路径变化")
    return path


def _remember(path, data):
    """Atomic replacement is confined to a source-and-hash keyed cache."""
    path.parent.mkdir(parents=True, exist_ok=True)
    require(path.resolve() == path, "模型缓存路径变化")
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            output.write(data)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _download(profile, errors):
    # Retrying this public, immutable GET never reruns a board export or model request.
    opener = urllib.request.build_opener(NoRedirect())
    for attempt in range(2):
        try:
            with opener.open(profile["url"], timeout=40) as response:
                require(
                    response.status == 200 and response.url == profile["url"],
                    "模型来源不符",
                )
                return _verified(response.read(MAX_STEP + 1), profile)
        except urllib.error.HTTPError as exc:
            exc.close()
            if (
                attempt
                or exc.code not in RETRY_STATUS
                or exc.headers.get("Retry-After")
            ):
                raise
            errors.append(f"HTTP {exc.code}")
        except (
            urllib.error.URLError,
            TimeoutError,
            ConnectionError,
            IncompleteRead,
        ) as exc:
            if attempt:
                raise
            errors.append(type(exc).__name__)
        time.sleep(1)


def shared_library():
    """A read-only collection of public STEP files, separate from user projects."""
    if configured := os.environ.get("ALECE_MODEL_CACHE"):
        folder = Path(configured)
    elif local := os.environ.get("LOCALAPPDATA"):
        folder = Path(local) / "ALECE" / "model-cache"
    else:
        return None
    return (
        folder if folder.is_absolute() and not folder.drive.startswith("\\\\") else None
    )


def fetch(cfg, dest, *, cache=None):
    """No project data leaves the machine. Never substitute a different geometry."""
    log = {}
    for ref, model in cfg.get("manufacturer", {}).items():
        profile = checked_model(model)
        target = dest / model["file"]
        require(target.resolve() == target, "原厂模型路径变化")
        record = log[ref] = {"sha256": profile["sha256"], "issues": []}
        if target.exists():
            verify_file(target, profile)
            record["from"] = "output"
            continue
        local = None
        data = None
        if cache is not None:
            try:
                local = _cache_path(cache, model)
                if local.exists():
                    data = verify_file(local, profile)
            except (OSError, ValueError, RuntimeError):
                record["issues"].append("invalid_cache")
        record["from"] = "cache"
        if data is None and (library := shared_library()) and library != cache:
            try:
                saved = _cache_path(library, model)
                if saved.exists():
                    data = verify_file(saved, profile)
                    record["from"] = "library"
            except (OSError, ValueError, RuntimeError):
                record["issues"].append("invalid_library")
        if data is None:
            record["from"] = "manufacturer"
            data = _download(profile, record["issues"])
        if local is not None and record["from"] != "cache":
            try:
                _remember(local, data)
            except (OSError, ValueError, RuntimeError):
                record["issues"].append("cache_write")
        with target.open("xb") as output:
            output.write(data)
    return log
