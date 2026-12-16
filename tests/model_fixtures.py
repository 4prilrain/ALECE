"""Fixed provider responses for workbench tests. Never infer a design from the prompt."""

import json

BRIEF = {
    "goal": "核对输入的电路规格",
    "blocks": ["输入", "输出"],
    "questions": ["外接设备是什么？"],
    "checks": ["核对接口"],
    "candidate": "",
}
OUTLINE = {
    "blocks": [
        {"name": "无线通信", "kind": "link", "incoming": "外部信号", "outgoing": "设备"}
    ],
    "questions": [],
    "checks": ["核对接口"],
}


def station(light="keep", serial="keep"):
    return {"decision": "propose", "light": light, "serial": serial}


def response(model, content, protocol="chat"):
    text = json.dumps(content, ensure_ascii=False)
    if protocol == "chat":
        result = {
            "choices": [
                {
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 40, "completion_tokens": 7},
        }
    else:
        result = {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": text}],
                }
            ],
            "usage": {"input_tokens": 40, "output_tokens": 7},
        }
    return json.dumps({"model": model, **result}, ensure_ascii=False)
