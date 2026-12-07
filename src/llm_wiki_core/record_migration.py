"""Plan record migrations without assigning an unknown author or verification."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import subprocess

import yaml

from .documents import SYSTEM_EXCLUDE_FILES
from .migration import MigrationOperation, MigrationPlan, _sha256, inspect_migration
from .records import require_version
from .schema import BASE, parse_schema
from .stamp import parts, set_fields

RENAMES = {k: "x-llmwiki-" + k for k in ("owner", "category", "mentioned_in", "knowledge_state",
                                         "temporal_claim_revisions", "identity")}


class RecordPlan(MigrationPlan):
    def to_dict(self):
        result = super().to_dict()
        counts = Counter(dict(pages=0, sources=0, schemas=0, templates=0, config=0))
        for op in result["operations"]:
            op.pop("content")
            path = Path(op["path"])
            group = ("config" if path.name == ".llm-wiki.toml" else "schemas" if path.name.endswith(".schema.yaml")
                     else "templates" if path.parts[0] == "_templates" else "sources" if path.parts[0] == "sources" else "pages")
            counts[group] += 1
        result.update(kind=self.translated_customizations[0], renames=RENAMES, counts=dict(counts))
        result.pop("translated_customizations")
        return result


def rename_page(text):
    record, body = parts(text)
    if not record:
        return text
    for old, new in RENAMES.items():
        if old in record and new in record:
            raise ValueError(f"both {old} and {new}")
    head = text[:len(text) - len(body)]
    for old, new in RENAMES.items():
        head = re.sub(r"(?m)^" + old + r"(?=:[ \t]*(?:[^\n]*))", new, head)
    head = re.sub(r"(?m)^created:[^\n]*\n", "", head)
    after, after_body = parts(head + body)
    expected = {RENAMES.get(k, k): v for k, v in record.items() if k != "created"}
    if after != expected or after_body != body:
        raise ValueError("cannot rename without changing YAML values or body")
    return head + body


def rename_schema(text, name):
    parsed = parse_schema(text, name)
    fields = parsed["fields"]
    if not fields:
        return text
    blocks = list(re.finditer(r"(?m)^  - index:.*(?:\n(?:    [^\n]*|[ \t]*$))*", text))
    if len(blocks) != len(fields) or not re.search(r"(?m)^fields:\s*\n  - index:", text):
        raise ValueError("expected fields: followed by two-space index blocks")
    next_index = max(f["index"] for f in fields)
    additions = []
    for match, field in reversed(list(zip(blocks, fields))):
        old = field["name"]
        if old not in RENAMES or field.get("deprecated"):
            continue
        if any(f["name"] == RENAMES[old] for f in fields):
            raise ValueError(f"schema declares both {old} and {RENAMES[old]}")
        new = dict(field, name=RENAMES[old])
        additions.insert(0, new)
        replacement = re.sub(r"(?m)^    required:.*\n?", "", match[0]).rstrip()
        replacement += f"\n    deprecated: true\n    replaced_by: {RENAMES[old]}\n"
        text = text[:match.start()] + replacement + text[match.end():]
    if additions:
        last = list(re.finditer(r"(?m)^  - index:.*(?:\n(?:    [^\n]*|[ \t]*$))*", text))[-1]
        appended = ""
        for new in additions:
            next_index += 1
            new["index"] = next_index
            block = yaml.safe_dump([new], sort_keys=False)
            appended += "".join("  " + line for line in block.splitlines(True))
        text = text[:last.end()].rstrip() + "\n" + appended + text[last.end():]
    parse_schema(text, name)
    return text


def _legacy_log(text):
    if not re.search(r"(?m)^## \[", text):
        return text
    groups = defaultdict(list)
    preamble = []
    for line in text.splitlines():
        match = re.fullmatch(r"## \[(\d{4}-\d{2}-\d{2})\]\s*([^|]+?)\s*\|\s*(.*)", line)
        if match:
            day, action, note = match.groups()
            groups[day].insert(0, f"* **{action.strip()}**: {note}")
        elif not groups:
            preamble.append(line)
        elif line.strip():
            raise ValueError("unrecognised multiline log entry")
    return "\n".join(preamble).rstrip() + "\n\n" + "\n".join(f"## {day}\n\n" + "\n".join(groups[day]) + "\n" for day in sorted(groups, reverse=True))


def plan_records(root, target):
    root = Path(root).resolve()
    prefix = target == "x-prefix"
    if prefix:
        require_version(root)
    blockers = []
    changes = {}
    observations = defaultdict(dict)
    folders = defaultdict(set)
    def git(*args):
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    status = git("status", "--porcelain", "-z", "--untracked-files=all", "--", ".")
    if status.returncode:
        blockers.append("wiki is not in git")
    dirty = {entry[3:] for entry in status.stdout.split("\0") if len(entry) >= 4}
    def change(rel, original, updated):
        if original == updated:
            return
        if rel in dirty:
            blockers.append(f"{rel}: uncommitted changes")
        before = _sha256(original.encode()) if original is not None else None
        changes[rel] = MigrationOperation("replace" if before else "create", rel, updated, before)
    for file in sorted(root.rglob("*")):
        rel = file.relative_to(root).as_posix()
        if any(part.startswith(".") for part in Path(rel).parts) and rel != ".llm-wiki.toml":
            continue
        if file.is_symlink() or not file.is_file() or rel.startswith(("scripts/", "evals/")):
            continue
        if file.suffix not in (".md", ".yaml") and rel != ".llm-wiki.toml":
            continue
        if file.name in SYSTEM_EXCLUDE_FILES and rel not in ("index.md", "log.md"):
            continue
        text = file.read_bytes().decode()
        try:
            if rel == ".llm-wiki.toml":
                updated = re.sub(r'(?ms)(^\[state\][^\[]*?^field\s*=\s*["\x27])knowledge_state(?=["\x27])', r"\1x-llmwiki-knowledge_state", text)
            elif file.name.endswith(".schema.yaml"):
                updated = rename_schema(text, file.name.removesuffix(".schema.yaml"))
            elif rel == "index.md":
                updated = text if prefix else (set_fields(text, {"okf_version": "0.3"}) if parts(text)[0] else '---\nokf_version: "0.3"\n---\n' + text)
            elif rel == "log.md":
                updated = text if prefix else _legacy_log(text)
            elif file.suffix == ".md":
                updated = rename_page(text)
                record, body = parts(updated)
                if not prefix:
                    if rel.startswith("sources/"):
                        if updated != text or not {"type", "title", "resource", "generated"} <= record.keys():
                            raise ValueError("immutable source requires author-supplied metadata")
                    elif not record.get("generated"):
                        raise ValueError("missing generated actor and time; provenance cannot be inferred")
                    else:
                        for key in ("source", "evidence", "source_mode"):
                            if key in record:
                                raise ValueError(f"reconcile {key} with sources before migration")
                        updated = set_fields(updated, {k: None for k in ("timestamp", "last_reviewed") if k in record})
                        typ = record.get("type")
                        if not isinstance(typ, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", typ):
                            raise ValueError("unknown page type or template")
                        if not rel.startswith("_templates/"):
                            folders[typ].add(Path(rel).parts[0])
                        extra = observations[typ]
                        for key, value in record.items():
                            if key in {f["name"] for f in BASE} | {"timestamp", "last_reviewed"}:
                                continue
                            kind = {str:"string", int:"int", bool:"bool", float:"double", dict:"map"}.get(type(value))
                            spec = {"type": kind}
                            if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
                                spec = {"type": "array", "items": "string"}
                            if not spec["type"] or extra.get(key, spec) != spec:
                                raise ValueError(f"ambiguous schema for {key}")
                            extra[key] = spec
            else:
                continue
            change(rel, text, updated)
        except (ValueError, yaml.YAMLError) as exc:
            blockers.append(f"{rel}: {exc}")
    if not prefix:
        for name, fields in observations.items():
            path = f"_templates/{name}.schema.yaml"
            if (root / path).exists():
                continue
            if len(folders[name]) != 1:
                blockers.append(f"{name}: placement ambiguous")
                continue
            schema = dict(type=name, directory=next(iter(folders[name])), fields=[
                dict(index=i, name=k, **s) for i, (k, s) in enumerate(sorted(fields.items()), 1)])
            change(path, None, yaml.safe_dump(schema, sort_keys=False))
        adapters = inspect_migration(root)
        blockers.extend(adapters.blockers)
        for op in adapters.operations:
            if op.path not in changes:
                if op.path in dirty:
                    blockers.append(f"{op.path}: uncommitted changes")
                changes[op.path] = op
    ops = tuple(changes[k] for k in sorted(changes))
    kind = "prefix_migration_plan" if prefix else "record_migration_plan"
    payload = [str(root), kind, sorted(blockers), [op.to_dict() for op in ops]]
    return RecordPlan(root, ops, tuple(sorted(blockers)), (kind,), _sha256(json.dumps(payload, sort_keys=True).encode()))


def verify_records(root, receipt):
    from .wiki_scripts import lint
    problems = []
    directory = root / ".llm-wiki/migrations" / receipt["receipt_id"]
    for op in receipt["operations"]:
        file = root / op["path"]
        if file.resolve() != file or not file.is_file() or _sha256(file.read_bytes()) != op["after_sha256"]:
            problems.append(op["path"])
            continue
        if receipt["migration_target"] == "x-prefix" and file.suffix == ".md" and op.get("backup"):
            before = (directory / op["backup"]).read_bytes().decode()
            if rename_page(before).encode() != file.read_bytes():
                problems.append(op["path"])
    issues = [i for i in lint.inspect(root)[1] if i.get("severity") != "info"]
    return dict(status="failed" if issues or problems else "passed", issues=issues, changed_files=problems)
