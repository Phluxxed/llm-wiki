"""Host-controlled MCP form elicitation for write grants."""
from dataclasses import replace
import getpass
import os
from pathlib import Path

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.resolve import Elicit
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel

from llm_wiki_core import ledger
from llm_wiki_core.contracts import ContractError
from .errors import WikiMcpError
from .registry import get_wiki


class EmptyForm(BaseModel):
    pass


def permission(alias: str, target: str, reason: str, ctx: Context):
    try:
        root = Path(get_wiki(alias)["path"]).resolve()
        writer, edge = ledger.request(root, target, reason)
        if edge:
            return ledger.outcome(writer, target, "already_granted", edge)
        caps = ctx.client_capabilities
        form = caps.elicitation if caps else None
        if (os.environ.get("LLM_WIKI_USER_ONLY_ELICITATION") != "1" or form is None
                or form.form is None and form.url is not None):
            ledger.fallback(root, writer, target, reason, ctx.protocol_version)
        return Elicit(f"Allow {writer} to write {target}?\nReason given: {reason}", EmptyForm)
    except (ContractError, WikiMcpError) as exc:
        return exc


def finish(root, target, reason, decision):
    value = getattr(decision, "data", None)
    if isinstance(value, (ContractError, WikiMcpError)):
        raise value
    if isinstance(value, dict):
        return value
    writer, existing = ledger.request(root, target, reason)
    if existing:
        return ledger.outcome(writer, target, "already_granted", existing)
    if decision.action == "accept" and isinstance(value, EmptyForm):
        edge = ledger.append(root, "grant", writer, target, reason, "elicitation", getpass.getuser())
        return ledger.outcome(writer, target, "granted", edge)
    return ledger.outcome(writer, target, "declined" if decision.action == "decline" else "cancelled")


async def refresh_expired(ctx, call_next):
    try:
        return await call_next(ctx)
    except MCPError as exc:
        params = ctx.params or {}
        if (ctx.method != "tools/call" or params.get("name") != "wiki_request_write_access"
                or not isinstance(exc.data, dict) or exc.data.get("reason") != "invalid_request_state"):
            raise
        fresh = {k: v for k, v in params.items() if k not in {"requestState", "inputResponses"}}
        result = await call_next(replace(ctx, params=fresh))
        notice = ("Your answer to the last dialog couldn't be used, most likely because it was open for "
                  "more than 10 minutes. Nothing was granted, so here is the same question again.\n\n")
        if isinstance(result, dict):
            for request in (result.get("inputRequests") or {}).values():
                if request.get("method") == "elicitation/create":
                    request["params"]["message"] = notice + request["params"]["message"]
        return result
