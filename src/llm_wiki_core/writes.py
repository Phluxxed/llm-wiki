"""Project-scoped writes through one lock, lint check and rollback boundary."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

import yaml

from .config import inspect_wiki_config
from .contracts import ContractError, WorkspaceIdentity
from .documents import collect_pages, parse_frontmatter
from .okf import _ACTOR
from .project import ProjectIndex
from .records import require_version
from .schema import DEFAULT_DIRS, schemas
from .stamp import atomic_bytes, parts, set_fields, write_lock
from .wiki_scripts import lint, render


def remote_name(raw):
    if "://" in raw:
        parsed = urlsplit(raw)
        if parsed.scheme not in {"http", "https", "ssh", "git"} or not parsed.hostname:
            return None
        host, path = parsed.hostname, parsed.path
    else:
        match = re.fullmatch(r"(?:[^/ @:]+@)?([\w.-]+):([^\\].*)", raw)
        if not match or len(match[1]) == 1:
            return None
        host, path = match.groups()
    return (host + "/" + path.strip("/")).lower().removesuffix(".git")


def workspace(cwd=None):
    cwd = Path(cwd or Path.cwd())
    def git(*args):
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    found = git("rev-parse", "--show-toplevel")
    folder = Path(found.stdout.strip()) if not found.returncode else cwd
    output = git("config", "--get-regexp", r"^remote\..*\.url$").stdout
    remotes = []
    for line in output.splitlines():
        _, _, url = line.partition(" ")
        name = remote_name(url)
        if name and len(name) <= 200 and name not in remotes:
            remotes.append(name)
    return WorkspaceIdentity(folder.name[:128], tuple(remotes[:16]))


def settings(root):
    state = inspect_wiki_config(root)
    if state.error:
        raise ContractError(state.error.code, state.error.message, state.error.details)
    return state.config


def one_line(value, limit=None):
    return isinstance(value, str) and bool(value.strip()) and len(value.splitlines()) == 1 and value == value.strip() and (limit is None or len(value) <= limit)


class WriteScope:
    def __init__(self, root, caller):
        self.root = root
        self.caller = caller
        config = settings(root)
        self.enabled = bool(config and config.raw.get("writes", {}).get("enabled"))
        self.pages = collect_pages(root, content=config.content if config else None)
        self.index = ProjectIndex.from_pages(self.pages)
        self.project = self.index.resolve(caller)
        self.writer = ("project:" + self.project.project_id if self.project.status == "matched"
                       else "folder:" + (caller.directory_alias or "unknown"))
        self.schemas, issues = schemas(root)
        self.bad_types = {Path(i["file"]).name.removesuffix(".schema.yaml") for i in issues if i["severity"] == "error"}
        self.types, self.unplaced = {}, {}
        reserved = {"sources", "scripts", "evals", "_templates", "review-feed", "hygiene-log",
                    config.content.source_directory if config else "sources"}
        types = set(self.schemas) | self.bad_types or set(DEFAULT_DIRS)
        self.concept_fallback = not any((root / "_templates" / name).exists() for name in ("concept.md", "concept.schema.yaml"))
        if self.concept_fallback and "entity" in types:
            types.add("concept")
        for name in sorted(types):
            key = self.template_name(name)
            folder = self.schemas.get(key, {}).get("directory", DEFAULT_DIRS.get(key))
            if not folder or folder in reserved or (name == "project" and folder != "projects"):
                self.unplaced[name] = "missing or reserved directory"
            else:
                self.types[name] = folder

    def template_name(self, name):
        return "entity" if self.concept_fallback and name == "concept" else name

    def decision(self, page, create=False):
        p = Path(page)
        folder = p.parent.as_posix()
        if page in ("index.md", "log.md"):
            return "server_only", []
        if (p.as_posix() != page or len(p.parts) != 2 or p.is_absolute() or p.suffix != ".md" or p.name.startswith(".")
                or folder not in set(self.types.values()) | {"review-feed", "hygiene-log"}
                or (self.root / p).resolve() != self.root / p):
            return "not_writable", []
        if create and folder == "projects":
            return ("project_session_cannot_create_project" if self.project.project_id else "new_project_page"), []
        owners = set(self.index.membership.get(page, ()))
        record = self.pages.get(page)
        if record and record.type in self.unplaced:
            return "not_writable", []
        if record and "projects" in record.frontmatter:
            listed = record.frontmatter["projects"]
            if not isinstance(listed, list) or not all(isinstance(v, str) for v in listed):
                owners.add("unknown")
            else:
                owners.update(listed)
        if folder == "projects":
            owner = next((v.project_id for v in self.index.identities if v.page == page and v.project_id in self.index.canonical_by_id), "unknown")
            owners.add(owner)
        if folder in {"review-feed", "hygiene-log"} and p.stem != "_global":
            key = p.stem.replace("-", "_")
            if key in self.index.canonical_by_id:
                owners.add(key)
        rule = ("shared_page" if not owners else "own_project" if self.project.project_id in owners
                else "other_project" if self.project.project_id else "no_project")
        return rule, sorted(owners)

    def describe(self):
        from .ledger import live_grant, read
        ledger = read(self.root)
        project_page = self.project.page

        def may_edit(page):
            rule, owners = self.decision(page)
            if rule == "own_project":
                return True
            return (
                rule in {"other_project", "no_project"}
                and ledger["status"] != "broken"
                and live_grant(ledger, self.writer, page, owners) is not None
            )

        return dict(kind="write_scope", writes_enabled=self.enabled, writer=self.writer, project=self.project.to_dict(),
                    project_page=project_page, project_page_sections=headings(self.pages[project_page].body) if project_page else [],
                    may_edit=sorted(page for page in self.pages if may_edit(page)),
                    shared_dirs=sorted(set(self.types.values()) - {"projects"} | {"review-feed", "hygiene-log"}),
                    may_create=sorted(t for t in self.types if self.enabled and (t != "project" or not self.project.project_id)),
                    page_types=self.types, unplaced_types=self.unplaced)


def headings(body):
    return re.findall(r"(?m)^## ([^\n]+)$", body)


def _create(scope, name, title, description, body, tags, fields, sources):
    actual = scope.template_name(name)
    template = scope.root / "_templates" / f"{actual}.md"
    if template.resolve() != template:
        raise ContractError("TYPE_SCHEMA_INVALID", "Unsafe template path")
    text = template.read_text() if template.is_file() else ""
    defaults = parse_frontmatter(text)
    missing = [h for h in headings(text) if h not in headings(body)]
    if missing:
        raise ContractError("MISSING_SECTIONS", "Template headings are required", {"missing": missing})
    allowed = {f["name"] for f in scope.schemas.get(actual, {}).get("fields", []) if not f.get("deprecated")}
    if (scope.root / "_templates/ontology.yaml").is_file():
        allowed.update({"x-llmwiki-kind", "x-llmwiki-aliases", "x-llmwiki-relations"})
    if fields.keys() - allowed or fields.keys() & {"x-llmwiki-identity", "projects"}:
        raise ContractError("INVALID_INPUT", "Undeclared or ownership field", {"allowed": sorted(allowed - {"x-llmwiki-identity", "projects"})})
    record = dict(type=name, title=title, description=description, tags=tags or [], status="draft")
    for key in ("x-llmwiki-owner", "x-llmwiki-category"):
        if key in defaults:
            record[key] = defaults[key]
    record["generated"] = {}
    if sources:
        record["sources"] = sources
    record.update({k:v for k,v in defaults.items() if k not in record and k not in {"sources", "stale_after", "verified", "projects", "x-llmwiki-identity"}})
    record.update(fields)
    if name == "project":
        alias = scope.caller.directory_alias
        record["x-llmwiki-identity"] = dict(project_id=re.sub(r"[^a-z0-9]+", "_", alias.lower()).strip("_"),
                                            aliases=[alias], remotes=list(scope.caller.remotes))
    return "---\n" + yaml.safe_dump(record, sort_keys=False, allow_unicode=True) + "---\n" + body


def index_line(text, page, record):
    line = f"* [{record['title']}](./{page}) - {record['description']}"
    existing = re.compile(r"(?m)^[-*] \[[^\n]*?\]\((?:\./|/)?" + re.escape(page) + r"\)[^\n]*$")
    if existing.search(text):
        return existing.sub(lambda m: line, text, count=1)
    directory = Path(page).parent.name
    names = [directory.replace("-", " ").title(), record.get("x-llmwiki-category"), "Other"]
    for heading in filter(None, names):
        match = re.search(r"(?mi)^## " + re.escape(str(heading)) + r"[ \t]*$", text)
        if match:
            start = match.end()
            next_heading = re.search(r"(?m)^## ", text[start:])
            end = start + next_heading.start() if next_heading else len(text)
            block = text[start:end].rstrip() + "\n"
            entries = list(re.finditer(r"(?m)^\* \[([^\]]*)\].*$", block))
            pos = next((m.start() for m in entries if m[1].casefold() > str(record["title"]).casefold()), len(block))
            return text[:start] + block[:pos] + line + "\n" + block[pos:] + "\n" + text[end:]
    return text.rstrip() + f"\n\n## {names[1] or 'Other'}\n\n{line}\n"


def log_entry(text, day, line):
    header = "## " + day
    match = re.search(r"(?m)^" + header + "$", text)
    if match:
        return text[:match.end()] + "\n\n" + line + "\n" + text[match.end():].lstrip("\n")
    first = re.search(r"(?m)^## ", text)
    pos = first.start() if first else len(text)
    return text[:pos].rstrip() + "\n\n" + header + "\n\n" + line + "\n\n" + text[pos:]


def write(root, action, *, model, log_note, page=None, caller=None, **inputs):
    root = Path(root).resolve()
    config = settings(root)
    if not config or not config.raw.get("writes", {}).get("enabled"):
        raise ContractError("WRITES_DISABLED", "Set [writes] enabled = true")
    if not one_line(log_note, 300):
        raise ContractError("INVALID_INPUT", "log_note must be one line of 1 to 300 characters")
    require_version(root)
    prefix = os.environ.get("LLM_WIKI_ACTOR_PREFIX", "agent")
    if not model:
        raise ContractError("MODEL_REQUIRED", "Supply the session model")
    actor = prefix + "/" + model
    if "/" in model or not _ACTOR.fullmatch(actor):
        raise ContractError("INVALID_INPUT", "Invalid model or actor prefix")
    now = datetime.now().astimezone()
    with write_lock(root):
        scope = WriteScope(root, caller or workspace())
        if action == "relate":
            from .ontology import Ontology
            ontology = Ontology(root, scope.pages)
            ontology.require()
            if all(inputs.get(k) is None for k in ("add", "remove", "kind", "aliases")):
                raise ContractError("INVALID_INPUT", "Supply a relation, kind or alias change")
            page = ontology.page(page)
        create = action == "create"
        if create:
            name = inputs["type"]
            if name in scope.bad_types:
                raise ContractError("TYPE_SCHEMA_INVALID", "Invalid type schema")
            if name in scope.unplaced:
                raise ContractError("TYPE_HAS_NO_FOLDER", scope.unplaced[name])
            if name not in scope.types:
                raise ContractError("INVALID_INPUT", "Unknown page type", {"types": sorted(scope.types)})
            if not all(one_line(inputs[k]) for k in ("title", "description")):
                raise ContractError("INVALID_INPUT", "Title and description must be single lines")
            slug = re.sub(r"[^a-z0-9]+", "-", inputs["title"].lower()).strip("-")[:80].rstrip("-")
            if not slug:
                raise ContractError("INVALID_INPUT", "Title needs a filename character")
            page = f"{scope.types[name]}/{slug}.md"
        rule, owners = scope.decision(page, create)
        grant = None
        if rule not in {"own_project", "shared_page", "new_project_page"}:
            details = dict(rule=rule, writer=scope.writer, owner_projects=owners)
            if rule in {"other_project", "no_project"}:
                target = "project:" + owners[0] if len(owners) == 1 and owners[0] != "unknown" else "page:" + page
                details.update(ledger_target=target, next_step=f"Request write access to {target}.")
                from .ledger import read, live_grant
                ledger = read(root)
                grant = live_grant(ledger, scope.writer, page, owners)
                if ledger["status"] == "broken":
                    details["ledger_problem"] = ledger["problem"]
            if not grant:
                raise ContractError("WRITE_FORBIDDEN", details.get("next_step", rule) + " " + details.get("ledger_problem", ""), details)
            rule = "ledger_grant"
        path = root / page
        if create and path.exists():
            raise ContractError("PAGE_EXISTS", "Page already exists")
        if not create and not path.is_file():
            raise ContractError("PAGE_NOT_FOUND", "Page does not exist")
        index, log, html = (root / f for f in ("index.md", "log.md", "wiki.html"))
        paths = (path, index, log, html)
        if any(p.resolve() != p for p in paths):
            raise ContractError("WRITE_FORBIDDEN", "Unsafe wiki control path", {"rule":"not_writable", "writer":scope.writer, "owner_projects":owners})
        before = {p: p.read_bytes() if p.exists() else None for p in paths}
        lint_before = lint.inspect(root)[1]
        if create:
            text = _create(scope, name, inputs["title"], inputs["description"], inputs["body"], inputs.get("tags"),
                           inputs.get("fields") or {}, inputs.get("sources"))
            old = {}
        else:
            text = before[path].decode()
            old, body = parts(text)
            if not old:
                raise ContractError("NO_FRONTMATTER", "Page has no frontmatter")
            if action == "relate":
                text = set_fields(text, ontology.edit(page, old, inputs))
            elif action == "edit":
                needle = inputs["old_text"]
                matches = text.count(needle) if needle else 0
                if matches != 1:
                    raise ContractError("EDIT_AMBIGUOUS" if matches else "EDIT_NO_MATCH", "Edit needs one exact match", {"matches": matches})
                text = text.replace(needle, inputs["new_text"], 1)
            elif action == "append":
                if not inputs["text"].strip():
                    raise ContractError("INVALID_INPUT", "Text is empty")
                match = re.search(r"(?ms)^## " + re.escape(inputs["section"]) + r"\s*?$(.*?)(?=^## |\Z)", body)
                if not match:
                    raise ContractError("SECTION_NOT_FOUND", "Unknown section", {"sections":headings(body)})
                edited = body[:match.end()].rstrip() + "\n\n" + inputs["text"].strip() + "\n\n" + body[match.end():]
                text = text[:len(text)-len(body)] + edited
        record, _ = parts(text)
        locked = [k for k in ("type", "x-llmwiki-identity", "projects") if not create and record.get(k) != old.get(k)]
        if locked:
            raise ContractError("OWNERSHIP_FIELD_CHANGED", "Ownership fields are protected", {"fields":locked})
        if not create and record.get("verified") != old.get("verified"):
            raise ContractError("INVALID_INPUT", "Use confirm to record verification")
        name = scope.template_name(record.get("type"))
        if name in scope.bad_types:
            raise ContractError("TYPE_SCHEMA_INVALID", "Invalid type schema")
        days = scope.schemas.get(name, {}).get("stale_after_days")
        event = dict(by=actor, at=now.isoformat())
        changes = {}
        if action == "confirm":
            prior = record.get("verified", [])
            changes["verified"] = [*(prior if isinstance(prior, list) else [prior]), event]
        else:
            changes["generated"] = event
        changes["stale_after"] = (now + timedelta(days=days)).isoformat() if days else None
        text = set_fields(text, changes)
        verb = "Creation" if create else "Verification" if action == "confirm" else "Update"
        via = f" via grant {grant['grant'][:12]} on {grant['target']}" if grant else ""
        line = f"* **{verb}**: {page[:-3]} — {log_note} ({actor}, from {scope.writer}{via})"
        try:
            path.parent.mkdir(exist_ok=True)
            atomic_bytes(path, text.encode())
            if create or any(old.get(k) != record.get(k) for k in ("title", "description")):
                atomic_bytes(index, index_line((before[index] or b"").decode(), page, record).encode())
            atomic_bytes(log, log_entry((before[log] or b"").decode(), now.date().isoformat(), line).encode())
            lint_after = lint.inspect(root)[1]
            keys = Counter(json.dumps(i, sort_keys=True) for i in lint_before)
            new = []
            for item in lint_after:
                key = json.dumps(item, sort_keys=True)
                if keys[key] == 0:
                    new.append(item)
                else:
                    keys[key] -= 1
            if new:
                raise ContractError("LINT_REGRESSION", "Write introduces lint issues", {"new_issues":new})
            render.run(root, html)
        except BaseException:
            for p, data in before.items():
                if data is None:
                    p.unlink(missing_ok=True)
                else:
                    atomic_bytes(p, data)
            raise
        return dict(kind="write", page=page, action="create" if create else "confirm" if action=="confirm" else "update",
                    writer=scope.writer, rule=rule, log_line=line, lint_before=len(lint_before), lint_after=len(lint_after), rendered=True)
