"""Offline source selection. Never run imported code or change live library data."""

import json
import re
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from . import component_preferences, jlc_specs, primary_sources
from .requirements import negated

INDEX = Path(__file__).with_name("skills") / "easyeda-index.json"

# Only the reviewed adapter output may enter a design prompt.
INDEX_SHA256 = "37472199685adfac3597390c1c40ebb11628a7212c5bd886f379e88af3dfbdfd"

_enabled = ContextVar("third_party_sources", default=True)


@contextmanager
def sources(third_party):
    """One setting per operation, including nested steps and copied worker contexts."""
    token = _enabled.set(third_party is True)
    try:
        yield
    finally:
        _enabled.reset(token)


@lru_cache(maxsize=1)
def _index():
    text = INDEX.read_text(encoding="utf-8")
    if sha256(text.encode()).hexdigest() != INDEX_SHA256:
        raise ValueError("Unexpected third-party index")
    return json.loads(text)


def _supplement():
    if not _enabled.get():
        return None
    try:
        return _index()
    except (OSError, ValueError):
        # An unavailable optional package must not disable primary sources.
        return None


def _process_matches(query, documents, normalize):
    """Allow a list of process topics without widening a component lookup."""
    words = {
        normalize(word)
        for word in re.split(r"[\s,，、]+", query)
        if word and normalize(word) not in ("嘉立创", "jlc")
    }
    if not words or any(len(w) < 2 for w in words):
        return []
    hits = []
    found = set()
    for doc in documents:
        if doc["kind"] != "process" or not doc["url"].startswith(
            "https://www.jlc.com/"
        ):
            continue
        text = normalize(doc["title"] + " " + doc["notes"])
        if common := {w for w in words if w in text}:
            hits.append((len(common), doc))
            found.update(common)
    if found != words:
        return []
    return [doc for _, doc in sorted(hits, key=lambda pair: -pair[0])]


def search(query):
    """Read-only discovery. A catalog hit is never a verified library result."""

    def normalize(s):
        return re.sub(r"[\s_.-]+", "", s.casefold())

    key = normalize(query)
    if not key:
        raise ValueError("请输入器件型号、立创编号或模块关键词。")

    def matches(*values):
        return any(key in normalize(v) for v in values if v)

    primary = [d for d in primary_sources.catalog_cards() if matches(*d.values())]
    documents = primary_sources.documents()
    primary.extend(d for d in documents if matches(*d.values()))
    if not primary and re.search(r"[\s,，、]", query.strip()):
        primary.extend(_process_matches(query, documents, normalize))
    data = _supplement()
    result = {
        "primary": primary,
        "third_party": "enabled"
        if data
        else "unavailable"
        if _enabled.get()
        else "disabled",
        "parts": [],
        "modules": [],
        "scope": jlc_specs.SELECTION_POLICY
        + "编号供查库，不证明库存或实物可用。第三方记录仅供参考。",
    }
    seen = set()
    for doc in primary:
        if doc["mpn"] and doc["mpn"] not in seen:
            seen.add(doc["mpn"])
            result["parts"].append(
                {
                    **{k: doc[k] for k in ("mpn", "code", "package")},
                    "source": doc["title"],
                }
            )
    if not data:
        return result
    result["supplement"] = {k: data[k] for k in ("source", "version", "revision")}
    result["supplement"]["license"] = "MIT"
    result["parts"].extend(
        {**p, "source": data["source"]}
        for p in data["parts"]
        if matches(p["id"], p["mpn"], p["code"], p["value"], p["package"])
    )
    for item in data["modules"]:
        anchor = item.get("anchor", {})
        if matches(
            item["id"],
            item["title"],
            item["category"],
            anchor.get("code"),
            anchor.get("mpn"),
            *item["constraints"],
        ):
            result["modules"].append({**item, "source": data["source"]})
    return result


def _mentioned(text, name):
    return any(
        not negated(text[: match.start()])
        for match in re.finditer(
            r"(?<![A-Z0-9_.+-])" + re.escape(name) + r"(?![A-Z0-9_.+-])",
            text,
            re.IGNORECASE,
        )
    )


def primary_parts(text):
    return {
        mpn: f"官方资料索引 · {code}，须实时查库核对封装和引脚"
        for mpn, code in (
            primary_sources.DOCUMENT_CODES | component_preferences.CODES
        ).items()
        if _mentioned(text, mpn) or _mentioned(text, code)
    }


def requested_parts(text):
    """Only suggest lookup of explicit full MPNs/C-numbers, never family substitutions."""
    result = {}
    data = _supplement()
    if not data:
        return {}
    parts = data["parts"]
    # A duplicated mapping or family prefix cannot select a variant reliably.
    names = Counter(p["mpn"].upper() for p in parts)
    codes = Counter(p["code"] for p in parts)
    for part in parts:
        mpn, code = part["mpn"].upper(), part["code"]
        if (
            not code
            or component_preferences.CODES.get(mpn, code) != code
            or component_preferences.BY_CODE.get(code, mpn) != mpn
            or primary_sources.known(mpn, code)
            or names[mpn] != 1
            or codes[code] != 1
            or not re.fullmatch(r"[A-Z0-9][A-Z0-9_./+()#-]{1,46}[A-Z0-9+)]", mpn)
            or not re.search("[0-9]", mpn)
        ):
            continue
        family = any(other.startswith(mpn + "-") for other in names)
        for name in (code,) if family else (mpn, code):
            if _mentioned(text, name):
                result[mpn] = f"easyeda-agent 索引候选 {code}，仍须实时查库确认"
                break
        if len(result) >= 4:
            break
    return result


def wiring_references(library):
    """Match principal devices only. Never infer a circuit from a shared resistor."""
    data = _supplement()
    if not data:
        return {}
    references = []
    for row in data["modules"]:
        anchor = row.get("anchor")
        if not anchor or row["maturity"] != "topology_ready":
            continue
        if (
            primary_sources.known(anchor["mpn"].upper(), anchor["code"])
            or component_preferences.CODES.get(anchor["mpn"].upper(), anchor["code"])
            != anchor["code"]
            or component_preferences.BY_CODE.get(anchor["code"], anchor["mpn"].upper())
            != anchor["mpn"].upper()
        ):
            continue
        live = library.get(anchor["code"])
        if (
            live
            and live["code"] == anchor["code"]
            and live["mpn"].upper() == anchor["mpn"].upper()
            and live["labels"] == anchor["labels"]
        ):
            references.append(
                {
                    "id": row["id"],
                    "code": anchor["code"],
                    "scenario": row["title"],
                    "checks": row["constraints"],
                }
            )
    if not references:
        return {}
    return {
        "source": data["source"],
        "version": data["version"],
        "revision": data["revision"],
        "modules": references,
    }
