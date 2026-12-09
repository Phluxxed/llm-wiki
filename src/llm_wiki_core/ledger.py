"""Append-only, hash-checked write grants."""
from contextlib import contextmanager
from datetime import datetime
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sys
import time

from .records import require_version
from .contracts import ContractError
from .stamp import atomic_bytes
from .writes import WriteScope, one_line, workspace


ZERO = "0" * 64


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


@contextmanager
def _lock(root, exclusive):
    directory = root / ".llm-wiki"
    paths = [directory / ("write-ledger." + ext) for ext in ("jsonl", "head", "lock")]
    if any(p.resolve() != p for p in paths):
        raise ContractError("LEDGER_BROKEN", "Unsafe ledger path")
    directory.mkdir(exist_ok=True)
    with paths[2].open("a") as lock:
        end = time.monotonic() + 30
        while True:
            try:
                fcntl.flock(lock, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise ContractError("LEDGER_BUSY", "Ledger lock timed out")
                time.sleep(.05)
        yield paths[:2]


def _read(events, head):
    result = dict(kind="write_ledger", status="absent", events=0, edges=[], problem=None, line=None)
    previous, count = ZERO, 0
    edges = {}
    if not events.exists() and not head.exists():
        return result, previous
    try:
        with events.open(encoding="utf-8") as lines:
            for count, line in enumerate(lines, 1):
                event = json.loads(line)
                fields = {"seq", "event", "writer", "target", "at", "approved_by", "approval", "reason", "prev", "hash"}
                if not isinstance(event, dict) or set(event) != fields or type(event["seq"]) != int or event["seq"] != count:
                    raise ValueError("invalid event or sequence")
                if any(not isinstance(event[k], str) for k in fields - {"seq"}):
                    raise ValueError("event fields must be strings")
                if event["event"] not in {"grant", "revoke"} or event["approval"] not in {"elicitation","cli"} or event["prev"] != previous:
                    raise ValueError("invalid event or preceding hash")
                current = event.pop("hash")
                if _digest(event) != current:
                    raise ValueError("hash mismatch")
                previous = current
                key = (event["writer"], event["target"])
                if event["event"] == "grant":
                    edges[key] = dict(writer=key[0], target=key[1], approved_by=event["approved_by"], approved_at=event["at"],
                                      reason=event["reason"], approval=event["approval"], grant=current)
                else:
                    edges.pop(key, None)
        if json.loads(head.read_text()) != {"events":count, "head":previous}:
            count += 1
            raise ValueError("ledger head mismatch")
    except (ValueError, OSError) as exc:
        return {**result, "status":"broken", "problem":str(exc), "line":max(count, 1), "events":count}, previous
    return {**result, "status":"valid", "events":count, "edges":list(edges.values())}, previous


def read(root):
    root = Path(root).resolve()
    if not (root / ".llm-wiki").exists():
        return _read(root / ".llm-wiki/write-ledger.jsonl", root / ".llm-wiki/write-ledger.head")[0]
    with _lock(root, False) as paths:
        return _read(*paths)[0]


def validate(scope, writer, target, reason, grant):
    if not isinstance(writer, str) or not writer.isprintable() or len(writer) > 200 or not re.fullmatch(r"(project|folder):.+", writer):
        raise ContractError("INVALID_INPUT", "Invalid writer")
    if not (one_line(reason, 300) or not grant and reason == ""):
        raise ContractError("INVALID_INPUT", "Supply a single-line reason")
    prefix, _, name = target.partition(":")
    legal = prefix == "project" and name in scope.index.canonical_by_id
    if prefix == "page":
        legal = name in scope.pages and scope.decision(name)[0] not in {"server_only","not_writable"}
    if not legal:
        raise ContractError("INVALID_TARGET", "Target must name an existing project or writable page")


def append(root, event, writer, target, reason, approval, approved_by):
    root = Path(root).resolve()
    validate(WriteScope(root, workspace()), writer, target, reason, event == "grant")
    with _lock(root, True) as paths:
        state, previous = _read(*paths)
        if state["status"] == "broken":
            raise ContractError("LEDGER_BROKEN", state["problem"], {"line":state["line"]})
        edge = next((e for e in state["edges"] if (e["writer"],e["target"]) == (writer,target)), None)
        if event == "grant" and edge:
            return edge
        if event == "revoke" and not edge:
            raise ContractError("NO_SUCH_GRANT", "No live grant matches")
        data = dict(seq=state["events"]+1, event=event, writer=writer, target=target,
                    at=datetime.now().astimezone().isoformat(timespec="seconds"), approved_by=approved_by,
                    approval=approval, reason=reason, prev=previous)
        data["hash"] = _digest(data)
        with paths[0].open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(data, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        atomic_bytes(paths[1], json.dumps(dict(events=data["seq"], head=data["hash"])).encode())
        return dict(writer=writer, target=target, approved_by=approved_by, approved_at=data["at"],
                    reason=reason, approval=approval, grant=data["hash"])


def live_grant(state, writer, page, owners):
    targets = {"page:" + page, *("project:" + owner for owner in owners if owner != "unknown")}
    return next((e for e in state["edges"] if e["writer"] == writer and e["target"] in targets), None)


def request(root, target, reason):
    require_version(root)
    scope = WriteScope(root, workspace())
    if not scope.enabled:
        raise ContractError("WRITES_DISABLED", "Set [writes] enabled = true")
    validate(scope, scope.writer, target, reason, True)
    if target.startswith("page:"):
        rule, owners = scope.decision(target[5:])
    else:
        rule, owners = scope.decision(scope.index.canonical_by_id[target[8:]].page)
    if rule in {"own_project", "shared_page"}:
        raise ContractError("ACCESS_NOT_NEEDED", "Base rules allow this write")
    if rule not in {"other_project", "no_project"}:
        raise ContractError("ACCESS_NOT_GRANTABLE", "A grant cannot override this rule")
    state = read(root)
    if state["status"] == "broken":
        raise ContractError("LEDGER_BROKEN", state["problem"])
    page = target[5:] if target.startswith("page:") else scope.index.canonical_by_id[target[8:]].page
    edge = live_grant(state, scope.writer, page, owners)
    return scope.writer, edge


def outcome(writer, target, name, edge=None):
    next_step = {"granted":"Retry the write.", "already_granted":"Retry the write.", "declined":"Leave the page unchanged.",
                 "cancelled":"Leave the page unchanged."}[name]
    return dict(kind="write_access", outcome=name, writer=writer, target=target, edge=edge, next_step=next_step)


def fallback(root, writer, target, reason, protocol):
    command = shlex.join(["llm-wiki","ledger","grant","--wiki",str(root),"--writer",writer,"--target",target,"--reason",reason])
    raise ContractError("ELICITATION_UNSUPPORTED", "Grant access from a user terminal: " + command,
                        dict(writer=writer, target=target, command=command, protocol=protocol))


def cli(args):
    root = Path(args.wiki).resolve()
    op = args.ledger_command
    if op in {"list", "verify"}:
        state = read(root)
        if op == "verify":
            state.pop("edges")
        print(json.dumps(state))
        return 3 if state["status"] == "broken" else 0
    scope = WriteScope(root, workspace())
    validate(scope, args.writer, args.target, args.reason, op == "grant")
    actor = getpass.getuser()
    if op == "grant":
        if not sys.stdin.isatty():
            raise ContractError("NEEDS_TERMINAL", "Grant requires a user terminal")
        name = args.target.partition(":")[2]
        if input(f"Grant {args.writer} write access to {args.target}? Type {name} to confirm: ") != name:
            raise ContractError("NOT_CONFIRMED", "Typed confirmation does not match")
    elif not sys.stdin.isatty():
        session = os.environ.get(os.environ.get("LLM_WIKI_SESSION_ID_ENV", "LLM_WIKI_SESSION_ID"))
        if session:
            actor = os.environ.get("LLM_WIKI_ACTOR_PREFIX", "agent") + ":" + session
    print(json.dumps(append(root, op, args.writer, args.target, args.reason, "cli", actor)))
    return 0
