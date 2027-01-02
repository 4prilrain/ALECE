"""Built-in models and request-local compatible connections. Credentials are neither CLI options nor run artifacts."""

import getpass
import hashlib
import http.client
import json
import os
import re
import secrets
import sys
import time
import warnings
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from . import modes
from .intent import FORMAT, PROMPT, Decision, strict_json


@dataclass(frozen=True)
class Target:
    host: str
    path: str
    model: str
    env: str
    protocol: str = "responses"
    scheme: str = "https"
    thinking: str = "off"
    local: bool = False


TARGETS = {
    "deepseek": Target(
        "api.deepseek.com",
        "/chat/completions",
        "deepseek-flash",
        "ALECE_DEEPSEEK_API_KEY",
        protocol="chat",
    ),
}
LIMIT = 512 * 1024


_connection = ContextVar("model_connection", default=None)


def profile_id(model):
    return (
        "api-"
        + secrets.token_hex(8)
        + "-"
        + hashlib.sha256(model.encode()).hexdigest()[:16]
    )


def is_profile(provider, model=None):
    return bool(
        isinstance(provider, str)
        and re.fullmatch(r"api-[0-9a-f]{16}-[0-9a-f]{16}", provider)
        and (
            model is None
            or isinstance(model, str)
            and provider.endswith("-" + hashlib.sha256(model.encode()).hexdigest()[:16])
        )
    )


@contextmanager
def bind(provider, target, key):
    """Thread/context local. A draft or model response can never select an endpoint."""
    token = _connection.set((provider, target, key) if target else None)
    try:
        yield provider
    finally:
        _connection.reset(token)


def target_for(provider):
    if provider in TARGETS:
        return TARGETS[provider]
    connection = _connection.get()
    if connection and connection[0] == provider:
        return connection[1]
    raise ProviderError("模型连接不可用。", reason="auth")


on_request = ContextVar("provider_step", default=None)
available_calls = ContextVar("available_calls", default=None)
deadline = ContextVar("provider_deadline", default=None)
_meter = ContextVar("provider_usage", default=None)


def calls_left():
    """Read the active action's allowance without spending a call or resetting it."""
    available = available_calls.get()
    return available() if available else None


def optional_agent(mode, *, reserve):
    """Only spend a discretionary request if every mandatory successor still fits."""
    left = calls_left()
    return mode in ("pro", "super") and (left is None or left > reserve)


@contextmanager
def measure():
    """Opt-in, request-local stage costs. Missing usage is unknown, never zero."""
    calls = []
    token = _meter.set(calls)
    try:
        yield calls
    finally:
        _meter.reset(token)
        if (parent := _meter.get()) is not None:
            parent.extend(calls)


class ProviderError(RuntimeError):
    """Only sanitized diagnostics are shown or kept."""

    def __init__(self, message, *, reason="unknown"):
        super().__init__(message)
        self.reason = reason


def recoverable_output(error):
    return error.reason in ("schema", "structured", "length") or getattr(
        error, "invalid_json", False
    )


def local_correction(provider, error, attempt):
    """Only repair an unusable output, never replay an uncertain request."""
    return not attempt and target_for(provider).local and recoverable_output(error)


def proposals(provider, context, *, name, prompt, schema):
    """At most two attempts total, shared by format and design corrections."""
    for attempt in range(2):
        try:
            value, _ = request(
                provider,
                context,
                credential(provider),
                parse=lambda v: v,
                name=name,
                prompt=prompt,
                schema=schema,
            )
        except ProviderError as exc:
            if not local_correction(provider, exc, attempt):
                raise
            prompt += (
                "\n上一份输出不完整，严格按字段类型填写，精简说明，不附加其他文字。"
            )
            continue
        yield attempt, value


@contextmanager
def time_budget(provider, seconds):
    # A nested graph stage cannot extend the caller's preview deadline.
    end = time.monotonic() + (225 if target_for(provider).local else seconds)
    outer = deadline.get()
    token = deadline.set(min(outer, end) if outer is not None else end)
    try:
        yield
    finally:
        deadline.reset(token)


def remaining(cap=45):
    limit = deadline.get()
    if limit is None:
        return cap
    seconds = limit - time.monotonic()
    if seconds < 1:
        raise ProviderError("规划已超时。", reason="timeout")
    return min(seconds, cap)


def valid_key(value):
    """An HTTP credential must be nonempty and contain no whitespace or controls."""
    return isinstance(value, str) and re.fullmatch(r"[!-~]+", value) is not None


def credential(provider):
    target = target_for(provider)
    if is_profile(provider):
        return _connection.get()[2]
    value = os.getenv(target.env)
    if not value:
        if not sys.stdin.isatty():
            raise ProviderError(
                f"未设置 {target.env}。请在交互式终端中运行，按隐藏提示输入。"
            )
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                value = getpass.getpass(
                    f"{provider} → {target.host}，请输入新密钥（不回显、不保存）："
                )
            except (getpass.GetPassWarning, EOFError):
                raise ProviderError("无法安全读取，请改用交互式终端。") from None
    if not valid_key(value):
        raise ProviderError("密钥格式不正确，请检查空格和不可见字符。")
    return value


def uses_grammar(provider):
    return is_profile(provider) and target_for(provider).protocol == "llama"


NETLIST_STAGES = {"native_graph", "system_wiring"}
PLAN_STAGES = {
    "system_bom",
    "system_wiring",
    "system_review",
    "circuit_plan",
    "circuit_review",
    "system_outline",
    "interaction_graph",
    "hardware_architecture",
    "part_queries",
    "native_graph",
    "connection_check",
    "part_selection",
    "part_review",
    "pin_allocation",
    "wiring_requirements",
}


def local_budget(stage, text, schema):
    # Larger inputs and independently required output blocks need more room.
    if stage not in PLAN_STAGES:
        return 768
    if stage == "native_graph":
        return 4096
    slots = sum(k.startswith(("item_", "event_")) for k in schema.get("properties", {}))
    extra = 512 * (len(text.encode("utf-8")) // 256) + 256 * slots
    return min(4096, 2048 + extra)


def without_links(value):
    if isinstance(value, str):
        return re.sub(
            r"(?i)(?:https?|file)://[^\s，；。！？、）]+", "[链接已省略]", value
        )
    if isinstance(value, dict):
        return {without_links(k): without_links(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [without_links(v) for v in value]
    return value


def payload(provider, history, *, prompt=PROMPT, schema=FORMAT, name="panel_intent"):
    target = target_for(provider)
    policy = modes.active.get()
    if policy and name not in ("connection_check", "drawing_question"):
        prompt = modes.stage_prompt(prompt, name, policy.get("base"))
        if policy.get("prompt"):
            prompt += (
                "\n工作模式补充偏好（遵守原有事实、校验和输出格式）：\n"
                + policy["prompt"]
            )
    # Keep links on the local evidence cards and in signed receipts only.
    # Strip them from the transport copy, without mutating the caller's records.
    prompt = without_links(prompt)
    text = json.dumps(without_links(history), ensure_ascii=False)
    circuit = name in PLAN_STAGES
    # A pin-by-pin review or a set of coupled repairs can be as large as
    # the wiring response. Reserve room without adding any provider calls.
    fields = schema.get("properties", {})
    # The number of schema fields is a poor predictor of the required evidence.
    # A repetitive bill or a long list of open pins expands a single field.
    detailed = (
        name == "system_review"
        and isinstance(history, dict)
        and (
            len(history.get("instances", {})) >= 32
            or len(history.get("open_pin_groups", [])) >= 6
            or len(history.get("local", {}).get("issues", [])) >= 4
        )
    )
    full_table = name in NETLIST_STAGES or (
        name == "system_review"
        and (
            detailed
            or any(
                k in fields
                for k in (
                    "voices",
                    "coupling_nodes",
                    "rebind_signals",
                    "reference_decisions",
                )
            )
            or ("open_checks" in fields and len(fields) >= 6)
            or (
                isinstance(history, dict)
                and history.get("previous_review", {}).get("truncated") is True
            )
        )
    )
    if target.protocol in ("chat", "llama"):
        # The official Flash endpoint can otherwise spend its entire JSON
        # allowance on reasoning. Do not send vendor flags to generic gateways.
        flash = TARGETS["deepseek"]
        disable_thinking = (
            target.host.lower() == flash.host and target.model == flash.model
        )
        # Template switches are opt-in, never inferred from a model name or port.
        constrained = target.protocol == "llama"
        thinking = constrained and (
            target.thinking == "on"
            or (
                target.thinking == "auto"
                and name in ("circuit_review", "system_review")
            )
        )
        tokens = 1600 if circuit else 384
        if target.local:
            # Generic local Chat has no portable reasoning switch. Leave headroom
            # but do not inject extension fields, or increase paid remote limits.
            reserve = (1024 if thinking else 0) if constrained else 2048
            tokens = local_budget(name, text, schema) + reserve
        if full_table:
            tokens = max(tokens, 6144)
        if name in ("system_bom", "system_review"):
            tokens = max(tokens, 3072)
        return {
            "model": target.model,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": text},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": name, "strict": True, "schema": schema},
            }
            if constrained
            else {"type": "json_object"},
            **(
                {
                    "chat_template_kwargs": {"enable_thinking": thinking},
                    "temperature": 0.2,
                }
                if constrained
                else {}
            ),
            **({"reasoning_budget_tokens": 1024} if thinking else {}),
            **({"thinking": {"type": "disabled"}} if disable_thinking else {}),
            **(
                {"temperature": 0.2}
                if disable_thinking
                and name
                in (
                    "system_outline",
                    "native_graph",
                    "part_queries",
                    "system_bom",
                    "system_wiring",
                    "system_review",
                )
                else {}
            ),
            "max_tokens": tokens,
            "stream": False,
        }
    return {
        "model": target.model,
        "store": False,
        "stream": False,
        "instructions": prompt,
        "input": [{"role": "user", "content": [{"type": "input_text", "text": text}]}],
        "max_output_tokens": 6144
        if full_table
        else 4096
        if name in ("system_outline", "connection_check")
        else 3072
        if circuit
        else 1024,
        "text": {
            "format": {
                "type": "json_schema",
                "name": name,
                "schema": schema,
                "strict": True,
            }
        },
    }


def http_reason(response):
    """Classify bounded error data; never forward the server's free-form text."""
    status = response.status
    if status in (400, 422, 502):
        try:
            raw = response.read(8193)
            if len(raw) <= 8192:
                data = strict_json(raw.decode("utf-8-sig"))
                error = data.get("error") if isinstance(data, dict) else None
                if (
                    isinstance(error, dict)
                    and error.get("code") == "structured_output_failed"
                ):
                    message = error.get("message")
                    if error.get("finish_reason") == "length" or (
                        isinstance(message, str)
                        and re.search(r"\bfinish_reason=length\b", message)
                    ):
                        return "length"
                    return "structured"
        except (http.client.HTTPException, OSError, ValueError):
            pass  # Even an unreadable error body must preserve the HTTP status.
    return {
        401: "auth",
        403: "auth",
        429: "limited",
        402: "balance",
        502: "gateway",
        503: "unavailable",
        504: "gateway_timeout",
    }.get(status, "http")


def response_timeout(target, cap):
    """Use the existing action deadline for slow responses, never a new request."""
    if target == TARGETS["deepseek"] and deadline.get() is not None:
        cap = 75
    return remaining(cap)


def _connect(target, client, cap):
    """A second handshake is safe only before any HTTP request has been sent."""
    if target != TARGETS["deepseek"] or deadline.get() is None:
        return client(target.host, timeout=remaining(cap))
    # Keep both handshakes inside the existing action and leave time to answer.
    # Never retry an HTTP failure, a certificate error, or a send/read timeout.
    for attempt in range(2):
        connection = client(target.host, timeout=remaining(12))
        try:
            connection.connect()
            connection.sock.settimeout(remaining(cap))
            return connection
        except (TimeoutError, ConnectionResetError, ConnectionAbortedError):
            connection.close()
            if attempt or remaining(cap) < 5:
                raise
        except BaseException:
            connection.close()
            raise


def post(target, body, key):
    client = (
        http.client.HTTPSConnection
        if target.scheme == "https"
        else http.client.HTTPConnection
    )
    # Allow prompt processing plus generation at ~40 tokens/s on a local server.
    cap = 45
    if target.local:
        tokens = body.get("max_tokens", body.get("max_output_tokens", 0))
        cap = min(180, max(45, 20 + tokens / 40))
    connection = None
    phase = "connect"
    try:
        connection = _connect(target, client, cap)
        phase = "send"
        connection.request(
            "POST",
            target.path,
            body=json.dumps(body, ensure_ascii=False).encode(),
            headers={
                **({"Authorization": "Bearer " + key} if key else {}),
                "Content-Type": "application/json",
                "User-Agent": "ALECE/0.1",
                "Accept": "text/event-stream, application/json"
                if body["stream"]
                else "application/json",
            },
        )
        # Keep the connect timeout short. A queued non-streaming generation can
        # exceed it after the server has accepted a potentially billable request.
        phase = "response"
        if connection.sock is not None:
            connection.sock.settimeout(response_timeout(target, cap))
        response = connection.getresponse()
        phase = "body"
        if connection.sock is not None:
            connection.sock.settimeout(response_timeout(target, cap))
        if response.status != 200:
            raise ProviderError(
                f"HTTP {response.status}，已停止；没有重定向、重试或切换模型。",
                reason=http_reason(response),
            )
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ProviderError("响应超出大小限制。")
        return raw.decode("utf-8-sig")
    except ProviderError as exc:
        if exc.reason == "timeout":
            exc.transport_stage = phase
        raise
    except TimeoutError:
        error = ProviderError("供应商响应超时。", reason="timeout")
        error.transport_stage = phase
        raise error from None
    except (http.client.HTTPException, OSError, UnicodeError, ValueError):
        error = ProviderError("供应商连接异常或超时，未自动重试。", reason="network")
        error.transport_stage = phase
        raise error from None
    finally:
        if connection is not None:
            connection.close()


def completed(raw):
    if raw.lstrip().startswith("{"):
        return strict_json(raw)
    result = None
    for line in raw.splitlines():
        if not line.startswith("data:") or line[5:].strip() == "[DONE]":
            continue
        event = strict_json(line[5:])
        if event["type"] in ("response.failed", "response.incomplete", "error"):
            raise ValueError("response failed")
        if event["type"] == "response.completed":
            if result is not None:
                raise ValueError("multiple completions")
            result = event["response"]
    if not result:
        raise ValueError("missing completion")
    return result


def compatible_model(requested, actual):
    return (
        isinstance(requested, str)
        and isinstance(actual, str)
        and (
            actual == requested
            or bool(re.fullmatch(re.escape(requested) + r"-\d{4}-\d{2}-\d{2}", actual))
        )
    )


def valid_receipt(provider, requested, actual):
    # Offline verification must still work after a profile was deleted or on another PC.
    if is_profile(provider):
        return is_profile(provider, requested) and compatible_model(requested, actual)
    return (
        provider in TARGETS
        and requested == TARGETS[provider].model
        and matches_model(provider, actual)
    )


def matches_model(provider, actual):
    if is_profile(provider):
        return compatible_model(target_for(provider).model, actual)
    accepted = {TARGETS[provider].model}
    if provider == "deepseek":
        accepted.update({"DeepSeek-V4.1-Flash-1017", "deepseek-v4.1-flash-1017"})
    return isinstance(actual, str) and actual in accepted


def decode(provider, raw, *, parse=Decision.parse, text_limit=LIMIT, observed=None):
    target = target_for(provider)
    try:
        response = (
            completed(raw) if target.protocol == "responses" else strict_json(raw)
        )
        actual = response["model"]
        if not matches_model(provider, actual):
            raise ProviderError(
                "响应型号与目标不符，未作为该模型的结果。", reason="model"
            )
        if response.get("error"):
            raise ValueError("error")
        # Measure even truncated or empty completions when the model identity and
        # usage are valid. Preserve the original failure; never log response text.
        fields = (
            ("input_tokens", "output_tokens")
            if target.protocol == "responses"
            else ("prompt_tokens", "completion_tokens")
        )
        usage = response.get("usage") or {}
        costs = [usage.get(k) for k in fields]
        if any(v is not None and (type(v) is not int or v < 0) for v in costs):
            raise ValueError("invalid usage")
        meta = {
            "provider": provider,
            "requested": target.model,
            "returned": actual,
            "input_tokens": costs[0],
            "output_tokens": costs[1],
        }
        if observed is not None:
            observed.update(meta)
        if target.protocol in ("chat", "llama"):
            (choice,) = response["choices"]
            if choice["finish_reason"] == "length":
                raise ProviderError("模型输出达到上限。", reason="length")
            msg = choice["message"]
            if (
                choice["finish_reason"] != "stop"
                or msg.get("tool_calls")
                or msg.get("refusal")
            ):
                raise ValueError("invalid completion")
            text = msg["content"]
            if not isinstance(text, str) or not text.strip():
                raise ProviderError("渠道没有返回正文。", reason="empty")
        else:
            if (
                response.get("status") == "incomplete"
                and (response.get("incomplete_details") or {}).get("reason")
                == "max_output_tokens"
            ):
                raise ProviderError("模型输出达到上限。", reason="length")
            if response.get("status") != "completed":
                raise ValueError("incomplete")
            (msg,) = [
                item for item in response["output"] if item["type"] != "reasoning"
            ]
            (part,) = msg["content"]
            if (
                msg["type"] != "message"
                or part["type"] != "output_text"
                or msg.get("status", "completed") != "completed"
            ):
                raise ValueError("not text")
            text = part["text"]
        if (
            msg["role"] != "assistant"
            or not isinstance(text, str)
            or len(text) > text_limit
        ):
            raise ValueError("invalid text")
        try:
            data = strict_json(text)
        except ValueError:
            # Only a completed assistant text with a syntax error qualifies for
            # a new graph. Refusals and transport/protocol errors stay final.
            exc = ProviderError("模型输出不是有效的 JSON。", reason="format")
            exc.invalid_json = True
            raise exc from None
        try:
            decision = parse(data)
        except (KeyError, ValueError, AttributeError, TypeError, IndexError):
            raise ProviderError(
                "回复结构不符合当前阶段要求。", reason="schema"
            ) from None
        return decision, meta
    except (KeyError, ValueError, AttributeError, TypeError, IndexError):
        raise ProviderError(
            "响应不完整、被拒绝或未通过结构校验；未执行工程操作。", reason="format"
        ) from None


validation_fields = ContextVar("validation_fields", default=())


def request(provider, history, key, *, parse=Decision.parse, **format_options):
    start = time.monotonic()
    stage = format_options.get("name", "panel_intent")
    if track := on_request.get():
        track(stage)
    calls = _meter.get()
    meta = {
        "provider": provider,
        "requested": target_for(provider).model,
        "returned": None,
        "input_tokens": None,
        "output_tokens": None,
    }
    status = "interrupted"
    validation_token = validation_fields.set(())
    try:
        raw = post(
            target_for(provider), payload(provider, history, **format_options), key
        )
        remaining()
        decision, meta = decode(
            provider,
            raw,
            parse=parse,
            observed=meta,
        )
        status = "ok"
        return decision, meta
    except ProviderError as err:
        status = err.reason
        if phase := getattr(err, "transport_stage", None):
            meta["transport_stage"] = phase
        raise
    finally:
        if stage == "system_outline" and validation_fields.get():
            meta["invalid_fields"] = list(validation_fields.get())
        validation_fields.reset(validation_token)
        meta["elapsed_ms"] = round((time.monotonic() - start) * 1000)
        if calls is not None:
            calls.append({"stage": stage, "status": status, **meta})
