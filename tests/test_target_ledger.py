import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mcp import Client
from mcp.types import ElicitResult
from llm_wiki_core import ledger
from llm_wiki_core.contracts import ContractError, WorkspaceIdentity
from llm_wiki_core.writes import WriteScope, write, workspace
from llm_wiki_mcp.mcp_server import create_server
from llm_wiki_mcp.registry import register_wiki
from tests.test_target_writes import setup_wiki
from tests.wiki_fixture import write_md


class LedgerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "wiki"
        self.root.mkdir()
        setup_wiki(self.root)
        (self.root / "wiki-agent.md").write_text("Wiki")
        (self.root / "_templates/project.schema.yaml").write_text("type: project\ndirectory: projects\nfields:\n  - {index: 1, name: x-llmwiki-identity, type: map}\n")
        self.page = "projects/other.md"
        write_md(self.root / self.page, {"type":"project","title":"Other","description":"Other","tags":[],"status":"stable",
                                          "x-llmwiki-owner":"team:test","x-llmwiki-category":"Projects",
                                          "x-llmwiki-identity":{"project_id":"other","aliases":["other"]},
                                          "generated":{"by":"process:fixture","at":"2026-01-01"}}, "Some prose.")
        self.writer = "folder:" + workspace().directory_alias
        self.target = "project:other"
        env = patch.dict(os.environ, {"LLM_WIKI_HOME":str(Path(tmp.name) / "home"), "LLM_WIKI_USER_ONLY_ELICITATION":"1"})
        env.start()
        self.addCleanup(env.stop)
        register_wiki("wiki", self.root)

    def event(self, kind):
        return ledger.append(self.root, kind, self.writer, self.target, "test", "cli", "tester")

    def test_tamper_grant_revoke_and_tty(self):
        self.event("grant")
        self.event("grant")
        self.event("revoke")
        self.event("grant")
        state = ledger.read(self.root)
        self.assertEqual((state["events"], len(state["edges"])), (3, 1))
        path = self.root / ".llm-wiki/write-ledger.jsonl"
        original = path.read_bytes()
        rows = original.splitlines(keepends=True)
        for tampered in [b"".join(rows[:-1]), b"".join(rows[1:]), original.replace(b"tester", b"forged"), rows[0]+original]:
            path.write_bytes(tampered)
            self.assertEqual(ledger.read(self.root)["status"], "broken")
            with self.assertRaises(ContractError) as error:
                write(self.root, "edit", page=self.page, old_text="prose", new_text="text", model="test", log_note="edit")
            self.assertEqual(error.exception.code, "WRITE_FORBIDDEN")
        path.write_bytes(original)
        command = [sys.executable, "-m", "llm_wiki_core.cli", "ledger", "grant", "--wiki", str(self.root),
                   "--writer",self.writer,"--target",self.target,"--reason","test"]
        result = subprocess.run(command, input="", capture_output=True, text=True)
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "NEEDS_TERMINAL")

    def test_broken_ledger_keeps_project_ownership(self):
        self.event("grant")
        ledger_head = self.root / ".llm-wiki/write-ledger.head"
        ledger_head.write_text("{}")
        self.assertEqual(ledger.read(self.root)["status"], "broken")
        owner = WriteScope(self.root.resolve(), WorkspaceIdentity("other"))
        visitor = WriteScope(self.root.resolve(), workspace())
        self.assertIn(self.page, owner.describe()["may_edit"])
        self.assertNotIn(self.page, visitor.describe()["may_edit"])

    def test_legacy_and_modern_dialog(self):
        async def run(mode):
            seen = []
            action = "decline"
            async def answer(ctx, params):
                seen.append(params.message)
                self.assertFalse(params.requested_schema["properties"])
                return ElicitResult(action=action, content={} if action=="accept" else None)
            args = {"alias":"wiki","target":self.target,"reason":"repair catalogue"}
            async with Client(create_server(), mode=mode, elicitation_callback=answer) as client:
                for action, expected in [("decline","declined"),("cancel","cancelled"),("accept","granted"),("accept","already_granted")]:
                    response = await client.call_tool("wiki_request_write_access", args)
                    self.assertFalse(response.is_error, response.content)
                    self.assertEqual(response.structured_content["outcome"], expected)
                self.assertEqual(len(seen), 3)
                response = await client.call_tool("wiki_edit_page", dict(alias="wiki", page=self.page, old_text="prose", new_text="prose!", model="test", log_note="edit"))
                self.assertEqual(response.structured_content.get("rule"), "ledger_grant", response.content)
                self.assertIn("via grant", response.structured_content["log_line"])
            self.event("revoke")
        for mode in ("legacy", "2026-07-28"):
            with self.subTest(mode=mode):
                asyncio.run(run(mode))

    def test_fresh_dialog_after_expiry_and_cli_fallback(self):
        from mcp.types import InputRequiredResult
        import time
        async def run():
            async def answer(ctx, params):
                return ElicitResult(action="decline")
            args = dict(alias="wiki", target=self.target, reason="review")
            async with Client(create_server(), mode="2026-07-28", elicitation_callback=answer) as client:
                session = client.session
                first = await session.call_tool("wiki_request_write_access", args, allow_input_required=True)
                self.assertIsInstance(first, InputRequiredResult)
                at = time.time()
                with patch("mcp.server.request_state.time.time", return_value=at + 601):
                    result = await session.call_tool("wiki_request_write_access", args, request_state=first.request_state,
                        input_responses={k:ElicitResult(action="accept", content={}) for k in first.input_requests}, allow_input_required=True)
                self.assertIsInstance(result, InputRequiredResult)
                self.assertIn("Nothing was granted", next(iter(result.input_requests.values())).params.message)
                self.assertFalse(ledger.read(self.root)["edges"])
            async with Client(create_server(), mode="2026-07-28") as client:
                result = await client.call_tool("wiki_request_write_access", args)
                self.assertEqual(result.structured_content["error"]["code"], "ELICITATION_UNSUPPORTED")
        asyncio.run(run())
