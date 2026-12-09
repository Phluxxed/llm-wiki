"""Plan record migrations without assigning an unknown author or verification."""
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import re
import subprocess

import yaml

from .config import inspect_wiki_config
from .documents import SYSTEM_EXCLUDE_DIRS, SYSTEM_EXCLUDE_FILES
from .migration import (
    MigrationError,
    MigrationOperation,
    MigrationPlan,
    _migration_root,
    _read_receipt,
    _sha256,
    inspect_migration,
    verify_migration,
)
from .schema import BASE, parse_schema
from .stamp import parts, set_fields

OKF_TARGET = "okf-0.3"
UNKNOWN_AUTHOR = "migration:unrecorded"
RENAMES = {k: "x-llmwiki-" + k for k in ("owner", "category", "mentioned_in", "knowledge_state",
                                         "temporal_claim_revisions", "identity")}


class RecordPlan(MigrationPlan):
    def to_dict(self):
        result = super().to_dict()
        counts = Counter(dict(pages=0, sources=0, schemas=0, templates=0, config=0, adapters=0))
        for op in result["operations"]:
            op.pop("content")
            path = Path(op["path"])
            if path.name == ".llm-wiki.toml":
                group = "config"
            elif path.parts[0] == "scripts":
                group = "adapters"
            elif path.name.endswith(".schema.yaml"):
                group = "schemas"
            elif path.parts[0] == "_templates":
                group = "templates"
            elif path.parts[0] == "sources":
                group = "sources"
            else:
                group = "pages"
            counts[group] += 1
        result.update(kind="record_migration_plan", target="0.3", renames=RENAMES, counts=dict(counts))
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
    if not any(field["name"] in RENAMES and not field.get("deprecated") for field in fields):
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
    """Group old log headings by date and retain their detail and continuation lines."""
    record, body = parts(text)
    text = body if record else text
    if not re.search(r"(?m)^## \[?\d{4}-\d{2}-\d{2}\]?[ \t]+\S", text):
        return text
    groups = defaultdict(list)
    preamble, entry = [], None
    day, grouped = None, False
    for line in text.splitlines():
        daily = re.fullmatch(r"## (\d{4}-\d{2}-\d{2})\s*", line)
        heading = re.fullmatch(r"## \[?(\d{4}-\d{2}-\d{2})\]?\s+(.+)", line)
        bullet = re.fullmatch(r"[*-] \*\*([^*]+)\*\*:?\s*:?\s*(.*)", line)
        if daily:
            day = date.fromisoformat(daily[1]).isoformat()
            groups[day]
            entry, grouped = None, True
        elif heading:
            day = date.fromisoformat(heading[1]).isoformat()
            action, _, detail = heading[2].partition("|")
            if not detail:
                action, detail = "Update", action
            entry = [f"* **{action.strip()}**: {detail.strip()}"]
            groups[day].insert(0, entry)
            grouped = False
        elif day is None:
            if line.startswith("## "):
                raise ValueError("unrecognised log heading")
            preamble.append(line)
        elif grouped and bullet:
            entry = [f"* **{bullet[1]}**: {bullet[2]}"]
            groups[day].append(entry)
        elif entry is not None and line.strip():
            entry.append("  " + line.lstrip())
        elif line.strip():
            raise ValueError("unrecognised log entry")
    if not groups:
        return text
    sections = ["\n".join(preamble).rstrip()]
    for day in sorted(groups, reverse=True):
        entries = ["\n".join(item) for item in groups[day]]
        sections.append(f"## {day}\n\n" + "\n".join(entries))
    return "\n\n".join(section.rstrip() for section in sections if section.strip()) + "\n"


def _history_date(git, relative, body, source):
    log = git("log", "--format=%H %aI", "--", relative).stdout.splitlines()
    if source and log:
        return log[-1].partition(" ")[2]
    for index, row in enumerate(log):
        _, _, timestamp = row.partition(" ")
        if not timestamp:
            continue
        if index + 1 < len(log):
            previous_revision = log[index + 1].split(" ", 1)[0]
            previous = git("show", f"{previous_revision}:./{relative}")
            if previous.returncode == 0 and parts(previous.stdout)[1] == body:
                continue
        return timestamp
    raise ValueError("missing generated actor and time; no committed history to use")


def _convert_sources(record):
    current = record.get("sources", [])
    if not isinstance(current, list) or any(not isinstance(item, dict) for item in current):
        raise ValueError("invalid sources list")
    converted = list(current)
    resources = {item.get("resource") for item in current if isinstance(item.get("resource"), str)}
    used_ids = {item.get("id") for item in current if isinstance(item.get("id"), str)}
    for field in ("source", "evidence"):
        entries = record.get(field) or []
        if isinstance(entries, str):
            entries = [entries]
        if not isinstance(entries, list) or not all(isinstance(entry, str) for entry in entries):
            raise ValueError(f"reconcile {field} with sources before migration")
        for entry in entries:
            resource = entry.strip()
            if not resource or resource in resources:
                continue
            if resource.startswith("sources/"):
                resource = "/" + resource
            if resource in resources:
                continue
            source_id = Path(resource).stem if resource.startswith("/") else f"source-{len(converted) + 1}"
            if source_id in used_ids:
                raise ValueError(f"ambiguous source id {source_id}")
            used_ids.add(source_id)
            resources.add(resource)
            converted.append({"id": source_id, "resource": resource})
    return converted


def _update_record(git, relative, text, source, template):
    renamed = rename_page(text)
    record, body = parts(renamed)
    if not record and not source:
        if template:
            return text
        raise ValueError("page has no frontmatter")
    changes = {}
    if source:
        if "type" not in record:
            changes["type"] = "Reference"
        if "title" not in record:
            heading = re.search(r"(?m)^# (.+)$", body)
            changes["title"] = heading[1].strip() if heading else Path(relative).stem
        if "resource" not in record:
            changes["resource"] = "/" + relative
    if "generated" not in record and not template:
        changes["generated"] = {"by": UNKNOWN_AUTHOR, "at": _history_date(git, relative, body, source)}
    if not source:
        status = record.get("status")
        if isinstance(status, str) and status.casefold() in {"draft", "stable", "deprecated", "current", "active"}:
            status = status.casefold()
            if status != record["status"]:
                changes["status"] = status
            if status in {"current", "active"}:
                changes["status"] = "stable"
        if any(field in record for field in ("source", "evidence")):
            changes.update(sources=_convert_sources(record), source=None, evidence=None)
        for field in ("timestamp", "last_reviewed", "source_mode"):
            if field in record:
                changes[field] = None
    if not changes:
        return renamed
    if renamed == body:
        metadata = yaml.safe_dump(changes, sort_keys=False, allow_unicode=True)
        return "---\n" + metadata + "---\n" + body
    updated = set_fields(renamed, changes)
    if parts(updated)[1] != body:
        raise ValueError("conversion would change the page body")
    return updated


def _update_index(text, relative):
    record, body = parts(text)
    if relative != "index.md":
        return body if record else text
    unsupported = [k for k in record if k not in {"okf_version", "title", "description", "license"} and not str(k).startswith("x-")]
    if unsupported:
        raise ValueError(f"unsupported root index fields: {unsupported}")
    if not record:
        return '---\nokf_version: "0.3"\n---\n' + body
    declared = record.get("okf_version")
    if str(declared) == "0.3":
        return text
    if declared is not None and str(declared) not in {"0.1", "0.2"}:
        raise ValueError(f"unsupported migration input version: {declared}")
    return set_fields(text, {"okf_version": "0.3"})


def _field_spec(value):
    kind = {str: "string", int: "int", bool: "bool", float: "double", dict: "map"}.get(type(value))
    if isinstance(value, list):
        item_kinds = {type(item) for item in value}
        kind = {str: "string", dict: "map"}.get(next(iter(item_kinds))) if len(item_kinds) == 1 else None
        return {"type": "array", "items": kind} if kind else None
    return {"type": kind} if kind else None


def plan_records(root):
    root = Path(root).expanduser().resolve()
    blockers, changes = [], {}
    observations, folders = defaultdict(dict), defaultdict(set)

    def git(*args):
        return subprocess.run(["git", "--no-optional-locks", *args], cwd=root, capture_output=True, text=True)

    status = git("status", "--porcelain", "-z", "--untracked-files=all", "--", ".")
    if status.returncode:
        blockers.append("wiki is not in git")
    dirty = {entry[3:] for entry in status.stdout.split("\0") if len(entry) >= 4}
    wiki_config = inspect_wiki_config(root).config
    source_dir = wiki_config.content.source_directory if wiki_config else "sources"
    adapter_plan = inspect_migration(root)
    blockers.extend(adapter_plan.blockers)

    def change(relative, original, updated):
        if original == updated:
            return
        if relative in dirty:
            blockers.append(f"{relative}: uncommitted changes")
        before = _sha256(original.encode()) if original is not None else None
        changes[relative] = MigrationOperation("replace" if before else "create", relative, updated, before)

    for op in adapter_plan.operations:
        original = (root / op.path).read_bytes().decode() if op.before_sha256 else None
        change(op.path, original, op.content)
    conf = root / ".llm-wiki.toml"
    if conf.is_file() or conf.name in changes:
        original = conf.read_bytes().decode() if conf.is_file() else None
        content = changes[conf.name].content if conf.name in changes else original
        updated = re.sub(r'(?ms)(^\[state\][^\[]*?^field\s*=\s*["\x27])knowledge_state(?=["\x27])', r"\1x-llmwiki-knowledge_state", content)
        change(conf.name, original, updated)

    base = {field["name"] for field in BASE}
    sources = Path(source_dir)
    for file in sorted(root.rglob("*")):
        relative = file.relative_to(root)
        rel = relative.as_posix()
        if any(part.startswith(".") or part in SYSTEM_EXCLUDE_DIRS - {"_templates", "sources"} for part in relative.parts):
            continue
        if file.is_symlink() or not file.is_file() or file.resolve() != file:
            continue
        if not (file.suffix == ".md" or relative.parent == Path("_templates") and file.name.endswith(".schema.yaml")):
            continue
        if file.name in SYSTEM_EXCLUDE_FILES and file.name not in {"index.md", "log.md"}:
            continue
        try:
            text = file.read_bytes().decode()
            source = relative.is_relative_to(sources)
            template = relative.is_relative_to("_templates")
            if file.name.endswith(".schema.yaml"):
                updated = rename_schema(text, file.name.removesuffix(".schema.yaml"))
            elif rel == "log.md":
                updated = _legacy_log(text)
            elif file.name == "index.md" and not source and not template:
                updated = _update_index(text, rel)
            else:
                updated = _update_record(git, rel, text, source, template)
                if not source:
                    record, _ = parts(updated)
                    if not record and template:
                        continue
                    typ = record.get("type")
                    if not isinstance(typ, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", typ):
                        raise ValueError("unknown page type or template")
                    if not template:
                        folders[typ].add(relative.parts[0])
                    if not (root / "_templates" / f"{typ}.schema.yaml").is_file():
                        extra = observations[typ]
                        for key, value in record.items():
                            if key in base:
                                continue
                            spec = _field_spec(value)
                            if not spec or extra.get(key, spec) != spec:
                                raise ValueError(f"ambiguous schema for {key}")
                            extra[key] = spec
            change(rel, text, updated)
        except (ValueError, yaml.YAMLError) as exc:
            blockers.append(f"{rel}: {exc}")
    index = root / "index.md"
    if index.is_symlink() or not index.is_file():
        blockers.append("index.md: required wiki index must be a regular file")
    for name, fields in observations.items():
        if len(folders[name]) != 1:
            if fields or folders[name]:
                blockers.append(f"{name}: placement ambiguous")
            continue
        schema = dict(type=name, directory=next(iter(folders[name])), fields=[
            dict(index=i, name=k, **spec) for i, (k, spec) in enumerate(sorted(fields.items()), 1)
        ])
        change(f"_templates/{name}.schema.yaml", None, yaml.safe_dump(schema, sort_keys=False))
    ops = tuple(changes[k] for k in sorted(changes))
    blockers = tuple(sorted(set(blockers)))
    payload = [str(root), OKF_TARGET, blockers, [op.to_dict() for op in ops]]
    return RecordPlan(root, ops, blockers, (), _sha256(json.dumps(payload, sort_keys=True).encode()))


def verify_record_migration(root):
    latest = _migration_root(root) / "latest.json"
    receipt = _read_receipt(latest)
    if receipt.get("migration_target") != OKF_TARGET or receipt.get("wiki_root") != str(root):
        raise MigrationError("MIGRATION_RECEIPT_MISMATCH", "Expected an OKF 0.3 receipt for this wiki")
    if receipt.get("status") != "applied":
        raise MigrationError("MIGRATION_RECEIPT_INVALID", "Expected an applied migration receipt")
    return verify_records(root, receipt)


def verify_records(root, receipt):
    from .migration import _safe_receipt_root, _safe_target, _validate_receipt_backups, _validate_receipt_targets
    from .wiki_scripts import lint

    operations = receipt["operations"]
    _validate_receipt_targets(operations, OKF_TARGET)
    directory = _safe_receipt_root(root / ".llm-wiki/migrations", receipt["receipt_id"])
    _validate_receipt_backups(directory, operations)
    problems = []
    for op in operations:
        file = _safe_target(root, op["path"], OKF_TARGET)
        if not file.is_file() or _sha256(file.read_bytes()) != op["after_sha256"]:
            problems.append(op["path"])
            continue
        if file.suffix == ".md" and op.get("backup"):
            before = (directory / op["backup"]).read_bytes().decode()
            after = file.read_bytes().decode()
            if op["path"] == "log.md":
                unchanged = _legacy_log(before) == after
            else:
                unchanged = parts(before)[1] == parts(after)[1]
            if not unchanged:
                problems.append(op["path"])
    issues = [i for i in lint.inspect(root)[1] if i.get("severity") != "info"]
    runtime = verify_migration(root)
    passed = not issues and not problems and runtime["status"] == "passed"
    return dict(status="passed" if passed else "failed", issues=issues, changed_files=problems, runtime=runtime)
