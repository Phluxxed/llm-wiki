"""Stamp hand edits without changing the page body or its verifications."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import fcntl
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

import yaml

from .contracts import ContractError
from .documents import SYSTEM_EXCLUDE_DIRS, SYSTEM_EXCLUDE_FILES, parse_frontmatter
from .okf import _ACTOR
from .records import version
from .schema import schemas


@contextmanager
def write_lock(root, timeout=30):
    folder = root / ".llm-wiki"
    if folder.is_symlink() or (folder / "write.lock").is_symlink():
        raise ContractError("WIKI_BUSY", "Unsafe write lock")
    folder.mkdir(exist_ok=True)
    with (folder / "write.lock").open("a") as handle:
        end = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise ContractError("WIKI_BUSY", "Another writer holds the wiki lock")
                time.sleep(0.05)
        yield


def atomic_bytes(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            if path.exists():
                os.fchmod(out.fileno(), path.stat().st_mode & 0o777)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def parts(text):
    match = re.match(r"\A---\r?\n(.*?)^---[ \t]*(\r?\n|$)", text, re.M | re.S)
    if not match:
        return {}, text
    record = yaml.safe_load(match[1])
    if not isinstance(record, dict):
        return {}, text
    return record, text[match.end():]


def set_fields(text, changes):
    """Use YAML node marks so unrelated frontmatter and body bytes survive."""
    head = re.match(r"\A---\r?\n(.*?)^---[ \t]*(?:\r?\n|$)", text, re.M | re.S)
    if not head:
        raise ContractError("NO_FRONTMATTER", "No frontmatter to update")
    source = head[1]
    node = yaml.compose(source)
    if not isinstance(node, yaml.MappingNode):
        raise ContractError("NO_FRONTMATTER", "Expected a frontmatter mapping")
    eol = "\r\n" if "\r\n" in text[:head.end()] else "\n"
    pending = dict(changes)
    for key, value in reversed(node.value):
        if key.value not in pending:
            continue
        replacement = pending.pop(key.value)
        # Collections in block style can include trailing newline in end_mark.
        end = value.end_mark.index
        if replacement is None:
            while end < len(source) and source[end] in "\r\n":
                end += 1
            source = source[:key.start_mark.index] + source[end:]
        else:
            encoded = yaml.safe_dump(replacement, default_flow_style=True, sort_keys=False, width=1000000).removesuffix("\n").removesuffix("\n...")
            tail = source[end:]
            if end and source[end - 1] == "\n":
                encoded += eol
            source = source[:key.end_mark.index] + ": " + encoded + tail
    for key, value in pending.items():
        if value is not None:
            source += key + ": " + yaml.safe_dump(value, default_flow_style=True, sort_keys=False, width=1000000).strip().removesuffix("\n...") + eol
    return text[:head.start(1)] + source + text[head.end(1):]


def stamp(root, actor):
    root = Path(root).resolve()
    if not _ACTOR.fullmatch(actor):
        raise ContractError("INVALID_INPUT", "Invalid actor")
    result = dict(ran=False, reason="", stamped=[], skipped=[])
    if version(root) < (0, 2):
        return {**result, "reason": "unsupported OKF version"}
    def git(*args):
        return subprocess.run(["git", *args], cwd=root, capture_output=True)
    if git("rev-parse", "--is-inside-work-tree").returncode:
        return {**result, "reason": "not in git"}
    with write_lock(root, timeout=0):
        tracked = git("diff", "--name-only", "--relative", "-z", "HEAD", "--", ".")
        fresh = git("ls-files", "--others", "--exclude-standard", "-z", "--", ".")
        if tracked.returncode or fresh.returncode:
            raise ContractError("INVALID_INPUT", "Cannot enumerate changes against HEAD")
        types, errors = schemas(root)
        bad = {i["file"] for i in errors if i["severity"] == "error"}
        for raw in sorted(set((tracked.stdout + fresh.stdout).split(b"\0")) - {b""}):
            rel = Path(os.fsdecode(raw))
            path = root / rel
            if path.suffix != ".md" or path.name in SYSTEM_EXCLUDE_FILES or any(p.startswith(".") for p in rel.parts):
                continue
            if rel.parts[0] in SYSTEM_EXCLUDE_DIRS - {"sources"} or path.resolve() != path or not path.is_file():
                continue
            reason = ""
            if rel.parts[0] == "sources":
                reason = "source"
            else:
                text = path.read_bytes().decode()
                record, body = parts(text)
                name = record.get("type")
                if not record:
                    reason = "no frontmatter"
                elif f"_templates/{name}.schema.yaml" in bad:
                    reason = "invalid type schema"
                else:
                    old = git("show", "HEAD:./" + rel.as_posix())
                    if old.returncode == 0:
                        before, old_body = parts(old.stdout.decode())
                        if body == old_body:
                            reason = "frontmatter only"
                        elif before.get("generated") != record.get("generated"):
                            reason = "generated already changed"
                    elif "generated" in record:
                        template = root / "_templates" / f"{name}.md"
                        template_record = parse_frontmatter(template.read_text()) if template.is_file() and template.resolve().parent == root / "_templates" else {}
                        if record["generated"] != template_record.get("generated"):
                            reason = "page has its own generated"
            if reason:
                result["skipped"].append(dict(page=rel.as_posix(), reason=reason))
                continue
            at = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
            days = types.get(name, {}).get("stale_after_days")
            deadline = (at + timedelta(days=days)).isoformat() if days else None
            atomic_bytes(path, set_fields(text, {"generated": {"by": actor, "at": at.isoformat()}, "stale_after": deadline}).encode())
            result["stamped"].append(dict(page=rel.as_posix(), at=at.isoformat(), stale_after=deadline))
    return {**result, "ran": True}
