"""Validation of MCP tool arguments against the tool's `inputSchema` (subset of JSON Schema).

The schema comes from the server (untrusted): it is checked before use, and arguments proposed by the
model are validated against it before anything is sent. Supported keywords: type (or list of types),
enum, const, properties, required, additionalProperties (bool), items, minimum, maximum, minLength,
maxLength, minItems, maxItems, description, title, default. Other keywords (anyOf, $ref, pattern…) are
reported at discovery as "not checked": the tool can still be allowed, but those constraints are left
to the server.
"""
from __future__ import annotations

import json
from typing import Any

SUPPORTED = frozenset({"type", "enum", "const", "properties", "required", "additionalProperties", "items",
                       "minimum", "maximum", "minLength", "maxLength", "minItems", "maxItems", "description",
                       "title", "default", "$schema", "examples", "format"})
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
MAX_ARGS_BYTES = 20_000   # arguments sent to a server, serialized
MAX_DEPTH = 8


class SchemaError(ValueError):
    """Invalid arguments (message sent back to the model)."""


def unsupported_keywords(schema: Any, path: str = "") -> list[str]:
    """Schema keywords that are not checked locally (reported to the user at discovery)."""
    out: list[str] = []
    if not isinstance(schema, dict):
        return out
    for k, v in schema.items():
        if k not in SUPPORTED:
            out.append(f"{path or '/'}:{k}")
    for name, sub in (schema.get("properties") or {}).items():
        out += unsupported_keywords(sub, f"{path}/{name}")
    if isinstance(schema.get("items"), dict):
        out += unsupported_keywords(schema["items"], f"{path}[]")
    return out


def check_schema(schema: Any) -> None:
    """The input schema of a tool must describe an object (MCP requirement)."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise SchemaError("inputSchema must be an object schema (\"type\": \"object\")")
    if not isinstance(schema.get("properties", {}), dict) or not isinstance(schema.get("required", []), list):
        raise SchemaError("inputSchema: properties must be an object and required a list")


def _type_ok(value: Any, typ: str) -> bool:
    if typ == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if typ == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    py = TYPES.get(typ)
    return py is not None and isinstance(value, py) and not (typ != "boolean" and isinstance(value, bool))


def _coerce(value: Any, types: list[str]) -> Any:
    """Small models often write numbers and booleans as text: safe coercion only."""
    if not isinstance(value, str):
        return value
    s = value.strip()
    if "integer" in types:
        try:
            return int(s)
        except ValueError:
            pass
    if "number" in types:
        try:
            return float(s)
        except ValueError:
            pass
    if "boolean" in types and s.lower() in {"true", "false"}:
        return s.lower() == "true"
    return value


def _validate(value: Any, schema: dict[str, Any], where: str, depth: int) -> Any:
    if depth > MAX_DEPTH:
        raise SchemaError(f"{where}: nested too deeply")
    raw_type = schema.get("type")
    types = [raw_type] if isinstance(raw_type, str) else list(raw_type or [])
    if types:
        value = _coerce(value, types)
        if not any(_type_ok(value, t) for t in types):
            raise SchemaError(f"{where} must be of type {' or '.join(types)}")
    if "const" in schema and value != schema["const"]:
        raise SchemaError(f"{where} must be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        raise SchemaError(f"{where} must be one of: {', '.join(map(str, schema['enum']))}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise SchemaError(f"{where} must be ≥ {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise SchemaError(f"{where} must be ≤ {schema['maximum']}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            raise SchemaError(f"{where} too short (min {schema['minLength']})")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise SchemaError(f"{where} too long ({len(value)} characters, max {schema['maxLength']})")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise SchemaError(f"{where}: at least {schema['minItems']} item(s)")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise SchemaError(f"{where}: at most {schema['maxItems']} item(s)")
        if isinstance(schema.get("items"), dict):
            value = [_validate(v, schema["items"], f"{where}[{i}]", depth + 1) for i, v in enumerate(value)]
    if isinstance(value, dict):
        props: dict[str, Any] = schema.get("properties") or {}
        for req in schema.get("required") or []:
            if req not in value:
                raise SchemaError(f"missing required argument: {where}.{req}" if where != "arguments" else
                                  f"missing required argument: {req}")
        if schema.get("additionalProperties") is False or (where == "arguments" and props):
            # At the top level, unknown arguments are refused as soon as the schema lists its properties
            # (a model inventing a parameter is a mistake to report, not something to send).
            unknown = sorted(set(value) - set(props))
            if unknown:
                raise SchemaError(f"unknown argument(s): {', '.join(unknown)} (expected: {', '.join(props) or 'none'})")
        value = {k: (_validate(v, props[k], f"{k}" if where == "arguments" else f"{where}.{k}", depth + 1)
                     if isinstance(props.get(k), dict) else v) for k, v in value.items()}
    return value


def validate_arguments(schema: dict[str, Any], args: Any) -> dict[str, Any]:
    """Arguments proposed by the model → validated (and safely coerced) arguments, or SchemaError."""
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise SchemaError("arguments must be a JSON object")
    out = _validate(args, schema, "arguments", 0)
    size = len(json.dumps(out, ensure_ascii=False).encode())
    if size > MAX_ARGS_BYTES:
        raise SchemaError(f"arguments too large ({size} bytes, max {MAX_ARGS_BYTES})")
    return out
