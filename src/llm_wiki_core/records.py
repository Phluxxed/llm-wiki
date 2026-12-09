"""Validation shared by lint, stamping and write tools."""
from datetime import date
from pathlib import Path
import re

from .contracts import ContractError
from .documents import parse_frontmatter, split_frontmatter_and_body
from .okf import _ACTOR, validate_metadata
from .schema import BASE, check_fields, issue, schemas


def version(root):
    index = Path(root) / "index.md"
    found = parse_frontmatter(index.read_text()).get("okf_version") if index.is_file() else None
    return tuple(map(int, str(found).split("."))) if re.fullmatch(r"\d+\.\d+(?:\.\d+)*", str(found)) else (0,)


def require_version(root):
    """Require the current format at normal operation entry points."""
    index = Path(root) / "index.md"
    found = parse_frontmatter(index.read_text()).get("okf_version") if index.is_file() else None
    if str(found) != "0.3":
        raise ContractError(
            "OKF_VERSION_UNSUPPORTED",
            "Wiki requires OKF 0.3. Run llm-wiki migrate inspect, then migrate to 0.3.",
            {"path": str(index), "found": found, "supported": "0.3"},
        )


def okf_structure(root):
    issues = []
    if version(root) < (0, 3):
        return issues
    for path in [root / "log.md", *root.rglob("index.md")]:
        rel = path.relative_to(root)
        if not path.is_file() or any(p.startswith(".") for p in rel.parts):
            continue
        text = path.read_text()
        if path == root / "index.md":
            for key in parse_frontmatter(text):
                if key not in {"okf_version", "title", "description", "license"} and not str(key).startswith("x-"):
                    issues.append(issue(rel, "okf_index_field", "unsupported root index field", key))
        elif text.startswith("---"):
            issues.append(issue(rel, "okf_frontmatter_forbidden", "control file must have no frontmatter"))
        if rel.as_posix() == "log.md":
            days = re.findall(r"^## (.*)$", text, re.M)
            try:
                dates = [date.fromisoformat(day) for day in days]
                if dates != sorted(set(dates), reverse=True):
                    raise ValueError
            except ValueError:
                issues.append(issue(rel, "okf_log_date", "expected unique date headings, newest first"))
    return issues


def lint_records(root, pages):
    types, issues = schemas(root)
    for source in (root / "sources").rglob("*.md"):
        if source.resolve().is_relative_to(root):
            text = source.read_text()
            pages_source = {"file": source.relative_to(root).as_posix(), "fm": parse_frontmatter(text), "text": text}
            issues.extend(_record(root, pages_source, types, source=True))
    for page in pages:
        issues.extend(_record(root, page, types))
    return issues


def _record(root, page, types, *, source=False):
    path, fm = page["file"], page["fm"]
    fields = BASE + ([] if source else types.get(str(fm.get("type")), {}).get("fields", []))
    if source:
        fields = [{**f, "required": f["name"] in {"title", "type", "resource", "generated"}} for f in fields]
    found = list(check_fields(path, fm, fields))
    yield from found
    reported = {i["field"] for i in found}
    for detail in validate_metadata(fm):
        field = detail.split()[0]
        if re.split(r"[.\[]", field)[0] in reported:
            continue
        yield issue(path, "okf_datetime" if "datetime" in detail else "okf_metadata", detail, field)
    if isinstance(fm.get("generated"), dict) and "at" not in fm["generated"]:
        yield issue(path, "okf_datetime", "generated.at is required", "generated.at")
    owner = fm.get("x-llmwiki-owner")
    if isinstance(owner, str) and not _ACTOR.fullmatch(owner):
        yield issue(path, "okf_actor", "invalid actor", "x-llmwiki-owner")
    for tag in fm.get("tags", []) if isinstance(fm.get("tags"), list) else []:
        if isinstance(tag, str) and not re.fullmatch(r"[a-z0-9_-]+", tag):
            yield issue(path, "okf_tag", "invalid tag", "tags")
    if isinstance(fm.get("description"), str) and "\n" in fm["description"]:
        yield issue(path, "okf_description", "description must be one line", "description")
    for key in ("x-llmwiki-mentioned_in", "superseded_by"):
        value = fm.get(key)
        refs = value if isinstance(value, list) else [value] if isinstance(value, str) else []
        for ref in refs:
            if not isinstance(ref, str):
                continue
            target = (root / ref.lstrip("/")).resolve()
            if not target.is_relative_to(root) or not target.is_file() or (key == "superseded_by" and target.suffix != ".md"):
                yield issue(path, "okf_reference", f"missing wiki target {ref}", key)
        if key == "superseded_by" and value and fm.get("status") != "deprecated":
            yield issue(path, "okf_superseded_status", "replacement on active page", key, "warning")
    _, body = split_frontmatter_and_body(page["text"])
    if len(body.encode()) > 120 * 1024:
        yield issue(path, "okf_body_size", "body exceeds 120 KiB", severity="warning")
    if not source:
        ids = {str(s.get("id")) for s in fm.get("sources", []) if isinstance(s, dict)} if isinstance(fm.get("sources", []), list) else set()
        prose = re.sub(r"(?ms)^\s*(`{3,}|~{3,})[^\n]*\n.*?^\s*\1\s*$|`[^`\n]*`", "", body)
        for missing in sorted(set(re.findall(r"\[\^([^\]]+)\]", prose)) - ids):
            yield issue(path, "okf_source_id", f"no source with id {missing}", "sources")
