"""Local model profiles. Never send stored API keys back to the web view."""

import ctypes
import json
import os
import re
import threading
from base64 import b64decode, b64encode
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from . import modes, providers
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
        if not isinstance(base_url, str) or not re.fullmatch(r"[!-~]{1,320}", base_url):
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
        raise ConfigError("llama.cpp 选项仅用于本机回环服务。")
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


def _validate(form, saved):
    if not isinstance(form, dict) or set(form) != {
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
        if len(label) > 100 or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.:/@+~-]{0,159}", model
        ):
            raise ValueError
    except ValueError:
        raise ConfigError("请检查名称和模型 ID；密钥只填在 API Key 一栏。") from None
    old = saved.get(form["id"])
    if form["id"] is not None and not old:
        raise ConfigError("原配置已变更，请重新打开设置。")
    key = form["key"]
    same = old and old["base_url"] == base and old["protocol"] == form["protocol"]
    if not isinstance(key, str) or (
        key
        and (
            not re.fullmatch(r"[!-~]{1,1024}", key)
            or (len(key) >= 8 and any(key in field for field in (label, model, base)))
        )
    ):
        raise ConfigError("请检查密钥格式，不要在其他字段重复填写密钥。")
    if not key and same:
        key = _secret(old)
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
            url.netloc, path, row["model"], "", "ALECE/0.1", row["protocol"], url.scheme
        ),
        key,
    )


class Settings:
    def __init__(self, root: Path):
        self.path = root / "settings.json"
        self.lock = threading.RLock()

    def _read(self):
        if not self.path.exists():
            return modes.DEFAULT, None, {}
        try:
            obj = json.loads(self.path.read_text("utf8"))
            if (
                obj["mode"] not in modes.CHOICES
                or not isinstance(obj["profiles"], list)
                or len(obj["profiles"]) > 16
            ):
                raise ValueError
            rows = {}
            for row in obj["profiles"]:
                if (
                    set(row)
                    != {"id", "label", "model", "base_url", "protocol", "sealed"}
                    or not providers.is_profile(row["id"], row["model"])
                    or endpoint(row["base_url"], row["protocol"])[0] != row["base_url"]
                    or row["id"] in rows
                    or not isinstance(row["sealed"], str)
                    or not clean(row["label"])
                    or not clean(row["model"])
                ):
                    raise ValueError
                rows[row["id"]] = row
            # Older versions used "local" for both a parser and no saved model.
            startup = obj["startup"]
            if startup == "local":
                startup = None
            if startup not in (None, *providers.TARGETS, *rows):
                raise ValueError
            if startup in providers.TARGETS and not os.getenv(
                providers.TARGETS[startup].env
            ):
                startup = None
            return obj["mode"], startup, rows
        except (OSError, ValueError, KeyError, TypeError, ConfigError):
            raise ConfigError(
                "本机设置文件无法读取。请先检查或备份 settings.json。"
            ) from None

    def public(self):
        with self.lock:
            mode, startup, rows = self._read()
            return {
                "mode": mode,
                "startup": startup,
                "profiles": [
                    {
                        k: row[k]
                        for k in ("id", "label", "model", "protocol", "base_url")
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

    def update(self, mode, provider, remember, form=None, remove=None):
        if (
            mode not in modes.CHOICES
            or type(remember) is not bool
            or (provider is not None and not isinstance(provider, str))
            or (form is not None and remove is not None)
        ):
            raise ConfigError("请检查工作模式和连接配置。")
        with self.lock:
            _, _, rows = self._read()
            if remove is not None:
                if remove not in rows:
                    raise ConfigError("此模型配置已移除。")
                del rows[remove]
                if provider == remove:
                    provider = None
            if form is not None:
                row, key = _validate(form, rows)
                rows.pop(form["id"], None)
                if len(rows) >= 16:
                    raise ConfigError("最多保存 16 个模型。请先移除不再使用的配置。")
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
                "mode": mode,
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
