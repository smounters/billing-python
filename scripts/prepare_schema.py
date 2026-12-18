"""Relaxes openapi.json for response parsing: the server validates, the SDK only reads what it gets."""

import json
import re
import sys
from pathlib import Path

DROP = {
    "required",
    "not",
    "title",
    "examples",
    "example",
    "maxLength",
    "minLength",
    "pattern",
    "minimum",
    "maximum",
    "maxItems",
    "minItems",
    "exclusiveMinimum",
    "exclusiveMaximum",
}


def relax(node: object, names: bool = False) -> object:
    if isinstance(node, dict):
        out = {
            k: relax(v, k == "properties" and not names)
            for k, v in node.items()
            if names or k not in DROP
        }
        if not names and out.get("format") == "email":
            del out["format"]
        return out
    if isinstance(node, list):
        return [relax(v) for v in node]
    return node


# proto3 JSON omits zero values; defaults restore them, so an empty list reads as [] and not None.
ZERO = {"array": [], "string": "", "boolean": False, "integer": 0, "number": 0}


def zero_defaults(schema: dict[str, object]) -> None:
    props = schema.get("properties")
    if not isinstance(props, dict):
        return
    for prop in props.values():
        if not isinstance(prop, dict) or "default" in prop:
            continue
        kind = prop.get("type")
        if kind == "object" and "additionalProperties" in prop:
            prop["default"] = {}
        elif kind == "string" and prop.get("format") == "int64":
            prop["default"] = 0
        elif isinstance(kind, str) and kind in ZERO and "enum" not in prop and "format" not in prop:
            prop["default"] = ZERO[kind]


def varnames(name: str, values: list[str]) -> list[str] | None:
    prefix = re.sub(r"(?<!^)(?=[A-Z])", "_", name.rsplit(".", 1)[-1]).upper() + "_"
    names = [v.removeprefix(prefix) for v in values]
    if (
        all(v.startswith(prefix) for v in values)
        and len(set(names)) == len(names)
        and all(n.isidentifier() for n in names)
    ):
        return names
    return None


def main(src: str, dst: str) -> None:
    spec = json.loads(Path(src).read_text(encoding="utf-8"))
    schemas = spec["components"]["schemas"]
    for name, schema in schemas.items():
        if schema.get("type") == "string" and "enum" in schema:
            names = varnames(name, schema["enum"])
            if names:
                schema["x-enum-varnames"] = names
    spec["components"]["schemas"] = {k: relax(v) for k, v in schemas.items()}
    for schema in spec["components"]["schemas"].values():
        zero_defaults(schema)
    Path(dst).write_text(json.dumps(spec, indent=1), encoding="utf-8")


main(sys.argv[1], sys.argv[2])
