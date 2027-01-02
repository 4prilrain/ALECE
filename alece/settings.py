"""Local model profiles. Never send stored API keys back to the web view."""

import ctypes
import json
import os
import re
import threading
from base64 import b64decode, b64encode
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from . import component_preferences, controllers, local_tools, modes, providers
from .intent import clean


class ConfigError(Exception):
    """Only authored messages may be relayed to the settings page."""


def _dpapi(data, binding, *, decrypt=False):
    """Windows current-user DPAPI; bind each credential to its exact profile and URL."""
    if os.name != "nt":
        raise ConfigError(
            "保存密钥需要 Windows 用户加密服务。仍可使用环境变量或无密钥的本地服务。"
        )

    class Blob(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("data", ctypes.c_void_p)]

    def blob(raw):
        return Blob(
            len(raw), ctypes.cast(ctypes.create_string_buffer(raw), ctypes.c_void_p)
        )

    operation = (
        ctypes.windll.crypt32.CryptUnprotectData
        if decrypt
        else ctypes.windll.crypt32.CryptProtectData
    )
    output = Blob()
    if not operation(
        ctypes.byref(blob(data)),
        None,
        ctypes.byref(blob(binding)),
        None,
        None,
        1,
        ctypes.byref(output),
    ):
        raise ConfigError("Windows 无法处理本机密钥。请重新输入密钥并保存。")
    try:
        return ctypes.string_at(output.data, output.length)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(output.data))


def endpoint(base_url, protocol):
    if protocol not in ("chat", "llama", "responses"):
        raise ConfigError("请选择兼容的 API 格式。")
    try:
        if not isinstance(base_url, str) or not re.fullmatch(r"[!-~]+", base_url):
            raise ValueError
        url = urlsplit(base_url)
        if (
            not url.hostname
            or url.port == 0
            or not re.fullmatch(r"[a-zA-Z0-9.\-:\[\]]+", url.netloc)
            or not re.fullmatch(r"[/a-zA-Z0-9_.~-]*", url.path)
            or any(c in base_url for c in "?#@\\")
            or any(x in (".", "..") for x in url.path.split("/"))
        ):
            raise ValueError
        clean(base_url)
    except ValueError:
        raise ConfigError("请填写完整的 Base URL，不含密钥、查询参数或片段。") from None
    local = url.hostname in ("localhost", "127.0.0.1", "::1")
    if protocol == "llama" and not local:
        raise ConfigError("本地模型结构化输出仅用于本机回环服务。")
    if url.scheme != "https" and not (local and url.scheme == "http"):
        raise ConfigError("远程接口必须使用 HTTPS；HTTP 仅限本机回环地址。")
    suffix = "/responses" if protocol == "responses" else "/chat/completions"
    path = url.path.rstrip("/")
    if path.endswith(("/chat/completions", "/responses")):
        if not path.endswith(suffix):
            raise ConfigError("接口地址与 API 格式不匹配。")
        path = path[: -len(suffix)]
    return f"{url.scheme}://{url.netloc}{path}", local


def _binding(row):
    return (row["id"] + "|" + row["base_url"] + "|" + row["protocol"]).encode("ascii")


def _thinking(row, default="off"):
    value = row.get("thinking", default)
    if value not in ("auto", "on", "off") or (
        row["protocol"] != "llama" and "thinking" in row
    ):
        raise ConfigError("请仅为本地结构化接口选择有效的思考模式。")
    return value


def _validate(form, saved):
    if not isinstance(form, dict) or set(form) - {"thinking"} != {
        "id",
        "label",
        "base_url",
        "model",
        "protocol",
        "key",
    }:
        raise ConfigError("模型配置不完整。")
    base, local = endpoint(form["base_url"], form["protocol"])
    try:
        model = clean(form["model"])
        label = clean(form["label"] or model)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@+~-]*", model):
            raise ValueError
    except ValueError:
        raise ConfigError("请检查名称和模型 ID；密钥只填在 API Key 一栏。") from None
    old = saved.get(form["id"])
    if form["id"] is not None and not old:
        raise ConfigError("原配置已变更，请重新打开设置。")
    key = form["key"]
    same = old and old["base_url"] == base and old["protocol"] == form["protocol"]
    thinking = _thinking(form, old.get("thinking", "off") if same else "off")
    if key == "" and same:
        key = _secret(old)
    # Check retained keys as well, before any public field is saved or returned.
    if key != "" and (
        not providers.valid_key(key)
        or any(
            key == field or (len(key) >= 8 and key in field)
            for field in (label, model, base)
        )
    ):
        raise ConfigError("请检查密钥格式，不要在其他字段重复填写密钥。")
    if not key and not local:
        raise ConfigError("请填写 API Key。更换地址或协议时须重新输入。")
    return {
        "id": old["id"]
        if same and old["model"] == model
        else providers.profile_id(model),
        "label": label,
        "model": model,
        "base_url": base,
        "protocol": form["protocol"],
        **({"thinking": thinking} if form["protocol"] == "llama" else {}),
    }, key


def _secret(row):
    return (
        _dpapi(
            b64decode(row["sealed"], validate=True), _binding(row), decrypt=True
        ).decode("ascii")
        if row["sealed"]
        else ""
    )


def _target(row, key):
    base, local = endpoint(row["base_url"], row["protocol"])
    if not local and not key:
        raise ConfigError("此模型需要 API Key。")
    url = urlsplit(base)
    path = url.path + (
        "/responses" if row["protocol"] == "responses" else "/chat/completions"
    )
    return (
        row["id"],
        providers.Target(
            url.netloc,
            path,
            row["model"],
            "",
            row["protocol"],
            url.scheme,
            thinking=_thinking(row),
            local=local,
        ),
        key,
    )


def defaults():
    return {
        "controllers": controllers.defaults(),
        "components": component_preferences.defaults(),
        "modes": {key: modes.preset(key) for key in modes.CHOICES},
        "general": {
            "language": "zh-CN",
            "send": "enter",
            "text": "normal",
            "third_party": True,
            "design_preference": "som_first",
            "spacing": "balanced",
        },
        "tools": {kind: "" for kind in local_tools.KINDS},
    }


def _migrate_modes(policies):
    """Read the old preset and its custom descendants without rewriting the file."""
    if not isinstance(policies, dict) or "teach" not in policies:
        return policies
    if modes.TUNE in policies:
        raise ConfigError("工作模式包含重复的微调预设。")
    names = {
        str(item.get("name")).casefold()
        for item in policies.values()
        if isinstance(item, dict)
    }
    migrated = {}
    for key, item in policies.items():
        if isinstance(item, dict):
            item = {**item, "base": modes.canonical(item.get("base"))}
            # These names were valid for user presets before the rename.
            name = item.get("name")
            if (
                isinstance(key, str)
                and key.startswith("custom-")
                and str(name).strip().casefold() in TUNE_NAMES
            ):
                for i in range(1, len(policies) + 2):
                    candidate = f"{name.strip()} ({i})"
                    if candidate.casefold() not in names:
                        item["name"] = candidate
                        names.add(candidate.casefold())
                        break
        migrated[modes.canonical(key)] = item
    return migrated


TUNE_NAMES = {"微调模式", "fine-tune"}


def validate_options(data, old=None):
    # An absent field is a legacy profile/client. An empty list is intentional.
    if isinstance(data, dict):
        previous = old or defaults()
        data = deepcopy({"controllers": previous["controllers"], **data})
    if not isinstance(data, dict) or (set(data) | {"components"}) != set(defaults()):
        raise ConfigError("设置项不完整，请重新打开设置。")
    try:
        data["controllers"] = controllers.normalize(data["controllers"])
        if "components" not in data:
            data["components"] = (
                old["components"]
                if old
                else component_preferences.defaults(data["controllers"])
            )
        data["components"] = component_preferences.normalize(
            data["components"], data["controllers"], old["components"] if old else None
        )
        component_preferences.validate_bindings(data["controllers"], data["components"])
    except (TypeError, ValueError) as exc:
        raise ConfigError(str(exc)) from None
    general, tools = data["general"], data["tools"]
    policies = _migrate_modes(data["modes"])
    # Older installs and already-open clients have no source toggle. Never
    # re-enable an explicit opt-out on a partial update from an old client.
    if isinstance(general, dict):
        general.setdefault(
            "design_preference",
            (old or defaults())["general"].get("design_preference", "som_first"),
        )
        general.setdefault(
            "spacing", (old or defaults())["general"].get("spacing", "balanced")
        )
    if isinstance(general, dict) and "third_party" not in general:
        general["third_party"] = (old or defaults())["general"]["third_party"]
    if (
        not isinstance(general, dict)
        or set(general) != set(defaults()["general"])
        or (
            general["language"] not in ("zh-CN", "en")
            or general["send"] not in ("enter", "ctrl")
            or general["text"] not in ("normal", "large", "small")
            or general["spacing"] not in ("compact", "balanced", "large")
            or general["design_preference"] not in modes.DESIGN_PREFERENCES
            or type(general["third_party"]) is not bool
        )
    ):
        raise ConfigError("请检查常规设置。")
    if isinstance(tools, dict):
        tools.setdefault("platformio", previous["tools"].get("platformio", ""))
    if not isinstance(tools, dict) or set(tools) != set(local_tools.KINDS):
        raise ConfigError("请检查本机工具设置。")
    for kind, value in tools.items():
        if (
            not isinstance(value, str)
            or "\0" in value
            or (value and not Path(value).is_absolute())
        ):
            raise ConfigError("请选择本机工具的完整安装路径。")
        # A moved installation should not lock users out of all other settings.
        if old and value and value != old["tools"].get(kind):
            normalized = local_tools.checked(kind, value)
            if not normalized:
                raise ConfigError("未找到匹配的程序，请在本机工具中重新选择。")
            tools[kind] = normalized
    if not isinstance(policies, dict) or not set(modes.CHOICES) <= set(policies):
        raise ConfigError("请保留全部预设模式。")
    names = {
        "常规模式",
        *TUNE_NAMES,
        "专业模式",
        "超能模式",
        "standard",
        "professional",
        "super",
    }
    for key, item in policies.items():
        if not isinstance(item, dict) or set(item) | {"outputs"} != set(
            modes.preset(modes.DEFAULT)
        ):
            raise ConfigError("工作模式信息不完整。")
        base, flags = item["base"], item["permissions"]
        if base not in modes.CHOICES or (
            key in modes.CHOICES and (base != key or item["name"] != "")
        ):
            raise ConfigError("请选择有效的基础模式。")
        # An old client may still save a whole mode without its new fields.
        # Keep a prior explicit choice, including when the policy is custom.
        if "outputs" not in item:
            prior = (old or {}).get("modes", {}).get(key, {})
            item["outputs"] = prior.get("outputs", modes.default_outputs(base)).copy()
        if not modes.valid_outputs(item["outputs"]):
            raise ConfigError("请检查生成外壳和固件的选项。")
        try:
            if key not in modes.CHOICES:
                name = clean(item["name"])
                if (
                    not re.fullmatch(r"custom-[a-f0-9]{12}", key)
                    or name.casefold() in names
                ):
                    raise ValueError
                names.add(name.casefold())
                item["name"] = name
            text = item["prompt"]
            if not isinstance(text, str):
                raise TypeError
            if text.strip():
                clean(text.replace("\n", " "))
            item["prompt"] = text.strip()
        except (TypeError, ValueError):
            raise ConfigError(
                "请使用唯一的模式名称和有效的补充提示词，请勿填写密钥。"
            ) from None
        allowed = modes.preset(base)["permissions"]
        if (
            not isinstance(flags, dict)
            or set(flags) != set(allowed)
            or any(
                type(flag) is not bool or (flag and not allowed[k])
                for k, flag in flags.items()
            )
            or (flags["auto"] and not (flags["draw"] and flags["parts"]))
        ):
            raise ConfigError("请检查模式权限；自动绘制需要超能模式和查库、绘制权限。")
        if not flags["step"]:
            item["outputs"]["case_check"] = False
    data["modes"] = {key: policies[key] for key in modes.CHOICES} | policies
    return data


class Settings:
    def __init__(self, root: Path):
        self.path = root / "settings.json"
        self.lock = threading.RLock()

    def _read(self):
        if not self.path.exists():
            return modes.DEFAULT, None, {}, defaults(), []
        try:
            obj = json.loads(self.path.read_text("utf8"))
            obj["mode"] = modes.canonical(obj["mode"])
            if obj["mode"] not in modes.CHOICES or not isinstance(
                obj["profiles"], list
            ):
                raise ValueError
            rows = {}
            for row in obj["profiles"]:
                if (
                    set(row) - {"thinking"}
                    != {"id", "label", "model", "base_url", "protocol", "sealed"}
                    or not providers.is_profile(row["id"], row["model"])
                    or endpoint(row["base_url"], row["protocol"])[0] != row["base_url"]
                    or row["id"] in rows
                    or not isinstance(row["sealed"], str)
                    or not clean(row["label"])
                    or not clean(row["model"])
                ):
                    raise ValueError
                thinking = _thinking(row)
                if row["protocol"] == "llama":
                    # Legacy llama profiles requested no thinking on every call.
                    row["thinking"] = thinking
                rows[row["id"]] = row
            # A retired or unavailable preset must not lock out saved profiles
            # or cause a different connection to be selected automatically.
            startup = obj["startup"]
            if startup is not None and not isinstance(startup, str):
                raise ValueError
            if startup not in rows:
                preset = providers.TARGETS.get(startup)
                if not preset or not os.getenv(preset.env):
                    startup = None
            options = validate_options(obj.get("options", defaults()))
            # Legacy clients forced STEP off for standard. Only migrate the built-in
            # preset; custom policies and later explicit opt-outs stay untouched.
            if "mode_defaults_version" not in obj:
                options["modes"][modes.DEFAULT]["permissions"]["step"] = True
            selected = modes.canonical(obj.get("active_mode", obj["mode"]))
            if options["modes"][selected]["base"] != obj["mode"]:
                raise ValueError
            from . import part_selection

            records = obj.get("part_selections", [])
            if not isinstance(records, list):
                raise TypeError
            return (
                selected,
                startup,
                rows,
                options,
                part_selection.retain(records, options),
            )
        except (OSError, ValueError, KeyError, TypeError, ConfigError):
            raise ConfigError(
                "本机设置文件无法读取。请先检查或备份 settings.json。"
            ) from None

    def public(self):
        with self.lock:
            mode, startup, rows, options, records = self._read()
            return {
                "mode": mode,
                "options": options,
                "part_selections": records,
                "startup": startup,
                "profiles": [
                    {
                        k: row[k]
                        for k in (
                            "id",
                            "label",
                            "model",
                            "protocol",
                            "base_url",
                            "thinking",
                        )
                        if k in row
                    }
                    for row in rows.values()
                ],
            }

    def connect(self, provider, form=None):
        with self.lock:
            if form is not None:
                return _target(*_validate(form, self._read()[2]))
            if not isinstance(provider, str) or not provider:
                raise ConfigError("请先在工作台设置中选择或添加模型。")
            if provider in providers.TARGETS and os.getenv(
                providers.TARGETS[provider].env
            ):
                return provider, None, None
            row = self._read()[2].get(provider)
            if not row:
                raise ConfigError(
                    "模型连接不可用，请在工作台设置中重新选择或添加模型。"
                )
            return _target(row, _secret(row))

    def update(
        self,
        mode,
        provider,
        remember,
        form=None,
        remove=None,
        options=None,
        *,
        adoptions=(),
    ):
        mode = modes.canonical(mode)
        if (
            not isinstance(mode, str)
            or type(remember) is not bool
            or (provider is not None and not isinstance(provider, str))
            or (form is not None and remove is not None)
        ):
            raise ConfigError("请检查工作模式和连接配置。")
        with self.lock:
            from . import part_selection

            prior, _, rows, existing, records = self._read()
            options = (
                existing if options is None else validate_options(options, existing)
            )
            if mode not in options["modes"]:
                raise ConfigError("请选择有效的工作模式。")
            try:
                if adoptions:
                    if (
                        prior != mode
                        or not options["modes"][mode]["permissions"]["parts"]
                        or options["modes"][mode] != existing["modes"][mode]
                        or options["tools"] != existing["tools"]
                        or options["general"]["design_preference"]
                        != existing["general"]["design_preference"]
                        or any(
                            stamp != part_selection.version(prior, existing)
                            for stamp, _ in adoptions
                        )
                    ):
                        raise ValueError("模式或器件偏好已变更，请重新选型。")
                    with (
                        controllers.use(options["controllers"]),
                        component_preferences.use(options["components"]),
                    ):
                        if any(
                            component_preferences.disabled(r["model"])
                            for _, r in adoptions
                        ):
                            raise ValueError("不能采纳已停用的器件。")
                    additions = part_selection.retain(
                        [record for _, record in adoptions],
                        options,
                        adopting=True,
                    )
                    records.extend(additions)
                records = part_selection.retain(records, options)
            except ValueError as exc:
                raise ConfigError(str(exc)) from None
            if remove is not None:
                if remove not in rows:
                    raise ConfigError("此模型配置已移除。")
                del rows[remove]
                if provider == remove:
                    provider = None
            if form is not None:
                row, key = _validate(form, rows)
                rows.pop(form["id"], None)
                provider = row["id"]
                rows[provider] = {
                    **row,
                    "sealed": b64encode(
                        _dpapi(key.encode("ascii"), _binding(row))
                    ).decode("ascii")
                    if key
                    else "",
                }
            if (
                provider is not None
                and provider not in rows
                and not (
                    provider in providers.TARGETS
                    and os.getenv(providers.TARGETS[provider].env)
                )
            ):
                raise ConfigError("请选择已配置的模型。")
            data = {
                "mode": options["modes"][mode]["base"],
                "active_mode": mode,
                "mode_defaults_version": 2,
                "part_selections": records,
                "options": options,
                "startup": provider if remember else None,
                "profiles": list(rows.values()),
            }
            root = self.path.parent
            if root.resolve() != root or self.path.resolve() != self.path:
                raise ConfigError("设置目录已更改，请检查保存位置。")
            root.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(
                "w", encoding="utf8", dir=root, delete=False
            ) as handle:
                tmp = Path(handle.name)
                json.dump(data, handle, ensure_ascii=False)
            try:
                tmp.replace(self.path)
            finally:
                tmp.unlink(missing_ok=True)
            return {**self.public(), "selected": provider}
