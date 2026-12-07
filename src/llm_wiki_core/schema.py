"""Closed page records and append-only, indexed type schemas."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import re
import subprocess

import yaml

from .okf import _instant


FIELD_KEYS = {"index", "name", "type", "required", "description", "values", "items",
              "fields", "deprecated", "replaced_by"}
TYPES = {"string", "int", "double", "bool", "datetime", "enum", "array", "map", "record"}
BASE = yaml.safe_load((Path(__file__).parent / "schemas/base.yaml").read_text())["fields"]
DEFAULT_DIRS = {"project": "projects", "pattern": "patterns", "entity": "entities",
                "concept": "entities", "work-history": "work-history"}


def issue(path, check, detail, field=None, severity="error"):
    result = dict(file=str(path), check=check, detail=detail, severity=severity)
    if field is not None:
        result["field"] = field
    return result


def _field_type(spec):
    if not isinstance(spec, dict) or not isinstance(spec.get("type"), str) or spec["type"] not in TYPES:
        raise ValueError("unknown field type")
    kind = spec["type"]
    if kind == "enum":
        values = spec.get("values")
        if not isinstance(values, list) or not values or not all(isinstance(v, str) for v in values) or len(set(values)) != len(values):
            raise ValueError("enum requires unique string values")
    if kind == "record":
        _fields(spec.get("fields"))
    if kind == "array" or "items" in spec:
        items = _item(spec)
        _field_type(items)
        if kind == "array" and items["type"] == "array":
            raise ValueError("arrays cannot contain arrays")


def _item(spec):
    item = spec.get("items")
    return {"type": item} if isinstance(item, str) else item


def _fields(fields):
    if not isinstance(fields, list):
        raise ValueError("fields must be a list")
    indexes, names = set(), set()
    for field in fields:
        if not isinstance(field, dict) or field.keys() - FIELD_KEYS:
            raise ValueError("unknown field keys")
        index, name = field.get("index"), field.get("name")
        if type(index) is not int or index < 1 or index in indexes:
            raise ValueError("index must be positive and unique")
        if not isinstance(name, str) or not name or name in names:
            raise ValueError("name must be a unique string")
        if "replaced_by" in field and not field.get("deprecated"):
            raise ValueError("replaced_by requires deprecated")
        for key in ("deprecated", "required"):
            if key in field and type(field[key]) is not bool:
                raise ValueError(f"{key} must be boolean")
        indexes.add(index)
        names.add(name)
        _field_type(field)


def parse_schema(text, name):
    data = yaml.safe_load(text)
    if not isinstance(data, dict) or data.keys() - {"type", "directory", "fields", "stale_after_days"}:
        raise ValueError("invalid schema keys")
    if data.get("type") != name:
        raise ValueError("type must match schema filename")
    if "directory" in data and not re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(data["directory"])):
        raise ValueError("invalid directory")
    if "stale_after_days" in data and (type(data["stale_after_days"]) is not int or data["stale_after_days"] < 1):
        raise ValueError("invalid stale_after_days")
    _fields(data.get("fields"))
    return data


def _growth(path, old, new, prefix=""):
    current = {f["name"]: f for f in new}
    for before in old:
        key = before["name"]
        field = prefix + key
        after = current.get(key)
        if after is None:
            yield issue(path, "schema_field_removed", "committed field removed", field)
            continue
        if before["index"] != after["index"]:
            yield issue(path, "schema_index_changed", "committed index changed", field)
        yield from _type_growth(path, before, after, field)


def _type_growth(path, before, after, field):
    if before["type"] != after["type"] or ("items" in before) != ("items" in after):
        yield issue(path, "schema_type_changed", "committed type changed", field)
        return
    if "items" in before:
        yield from _type_growth(path, _item(before), _item(after), field + "[]")
    if set(before.get("values", [])) - set(after.get("values", [])):
        yield issue(path, "schema_enum_value_removed", "committed enum value removed", field)
    yield from _growth(path, before.get("fields", []), after.get("fields", []), field + ".")


def schemas(root):
    result, issues = {}, []
    base_names = {f["name"] for f in BASE}
    for file in sorted((root / "_templates").glob("*.schema.yaml")):
        name = file.name.removesuffix(".schema.yaml")
        path = str(file.relative_to(root))
        try:
            schema = parse_schema(file.read_text(), name)
        except (ValueError, yaml.YAMLError) as error:
            issues.append(issue(path, "schema_invalid", str(error)))
            continue
        for f in schema["fields"]:
            if f["name"] in base_names:
                issues.append(issue(path, "schema_conflict", "base field redeclared", f["name"]))
        result[name] = schema
        try:
            previous = subprocess.run(["git", "show", "HEAD:./" + path], cwd=root,
                                      capture_output=True, text=True, check=True)
            old = parse_schema(previous.stdout, name)
            issues.extend(_growth(path, old["fields"], schema["fields"]))
        except (OSError, subprocess.CalledProcessError, ValueError, yaml.YAMLError):
            issues.append(issue(path, "schema_growth_unchecked", "no readable committed schema", severity="info"))
    return result, issues


def _value(path, key, value, spec):
    kind = spec["type"]
    valid = {"int": type(value) is int, "double": type(value) in (float, int),
             "bool": type(value) is bool, "datetime": _instant(value) is not None,
             "string": isinstance(value, (str, date)), "enum": isinstance(value, str),
             "array": isinstance(value, list), "map": isinstance(value, dict),
             "record": isinstance(value, dict)}[kind]
    if not valid:
        yield issue(path, "okf_datetime" if kind == "datetime" else "schema_type", f"expected {kind}", key)
    elif kind == "enum" and value not in spec["values"]:
        yield issue(path, "schema_enum", f"expected one of {spec['values']}", key)
    elif kind == "record":
        yield from check_fields(path, value, spec["fields"], prefix=key + ".")
    elif "items" in spec:
        for index, item in (enumerate(value) if kind == "array" else value.items()):
            yield from _value(path, f"{key}[{index}]", item, _item(spec))


def check_fields(path, record, fields, prefix=""):
    declared = {field["name"]: field for field in fields}
    for key in record.keys() - declared.keys():
        yield issue(path, "schema_unknown_field", "field is not declared", prefix + str(key))
    for key, spec in declared.items():
        if key not in record:
            if spec.get("required"):
                yield issue(path, "schema_missing_field", "required field is missing", prefix + key)
            continue
        if spec.get("deprecated"):
            yield issue(path, "schema_deprecated_field", "deprecated field" + ("; use " + spec["replaced_by"] if "replaced_by" in spec else ""), prefix + key)
            continue
        value = record[key]
        if not prefix and key == "verified" and isinstance(value, dict):
            value = [value]
        yield from _value(path, prefix + key, value, spec)
