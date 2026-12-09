"""Normal operations require OKF 0.3; diagnostic readers remain available."""

from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from llm_wiki_core.compiler import compile_context
from llm_wiki_core.contracts import CompileRequest, ContractError
from llm_wiki_core.documents import collect_pages
from llm_wiki_core.legacy_cli import main as query_main
from llm_wiki_core.records import require_version, version
from llm_wiki_core.snapshot import SnapshotError, publish_snapshot, resolve_snapshot
from llm_wiki_core.stamp import stamp
from llm_wiki_core.wiki_scripts import lint, render
from llm_wiki_mcp.errors import WikiMcpError
from llm_wiki_mcp.registry import doctor, get_wiki, list_wikis, register_wiki
from llm_wiki_mcp import wiki_runtime
from tests.wiki_fixture import create_wiki_root, declare_okf


class VersionGateTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.root = create_wiki_root(self.directory / "wiki", with_scripts=False)
        self.request = CompileRequest(alias="test", question="What is available?")

    def test_only_current_version_passes_shared_gate(self):
        for declaration in (None, '"0.1"', '"0.2"', '"0.3.0"', '"0.4"', '"1.0"', '"invalid"'):
            with self.subTest(declaration=declaration):
                text = f"---\nokf_version: {declaration}\n---\n" if declaration is not None else "# Index\n"
                (self.root / "index.md").write_text(text)
                with self.assertRaises(ContractError) as raised:
                    require_version(self.root)
                self.assertEqual(raised.exception.code, "OKF_VERSION_UNSUPPORTED")
                self.assertIn("migrate to 0.3", raised.exception.message)
                self.assertEqual(raised.exception.details["supported"], "0.3")
        declare_okf(self.root)
        self.assertIsNone(require_version(self.root))
        (self.root / "index.md").unlink()
        with self.assertRaises(ContractError):
            require_version(self.root)

    def test_core_operations_refuse_old_roots_before_writes(self):
        declare_okf(self.root, "0.2")
        before = {path.relative_to(self.root): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        operations = (
            lambda: lint.inspect(self.root),
            lambda: render.run(self.root, self.root / "wiki.html"),
            lambda: compile_context(self.root, self.request),
            lambda: stamp(self.root, "agent/tests"),
            lambda: publish_snapshot(self.root, alias="test", output_root=self.directory / "snapshots"),
        )
        for operation in operations:
            with self.subTest(operation=operation), self.assertRaises((ContractError, SnapshotError)) as raised:
                operation()
            self.assertEqual(raised.exception.code, "OKF_VERSION_UNSUPPORTED")
        self.assertEqual(before, {path.relative_to(self.root): path.read_bytes() for path in self.root.rglob("*") if path.is_file()})
        self.assertFalse((self.directory / "snapshots").exists())
        self.assertEqual(version(self.root), (0, 2))
        self.assertEqual(collect_pages(self.root), {})

    def test_lint_and_query_clis_report_version_error_with_status_two(self):
        declare_okf(self.root, "0.2")
        for args in ([], ["--json"]):
            with self.subTest(args=args):
                error = io.StringIO()
                with redirect_stderr(error), redirect_stdout(io.StringIO()):
                    self.assertEqual(lint.main(args, wiki_root=self.root), 2)
                self.assertIn("OKF_VERSION_UNSUPPORTED", error.getvalue())
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            query_main(["--json"], wiki_root=self.root)
        self.assertEqual(raised.exception.code, 2)

    def test_snapshot_reader_refuses_valid_legacy_snapshot(self):
        declare_okf(self.root, "0.2")
        storage = self.directory / "snapshots"
        # Reproduce a snapshot that a previous publisher could create.
        with patch("llm_wiki_core.snapshot.require_version"):
            publish_snapshot(self.root, alias="test", output_root=storage)
        with self.assertRaises(SnapshotError) as raised:
            resolve_snapshot(alias="test", output_root=storage)
        self.assertEqual(raised.exception.code, "OKF_VERSION_UNSUPPORTED")
        self.assertIn("migrate to 0.3", raised.exception.message)

    def test_snapshot_reader_can_fall_back_to_supported_previous_snapshot(self):
        storage = self.directory / "snapshots"
        current = publish_snapshot(self.root, alias="test", output_root=storage)
        declare_okf(self.root, "0.2")
        with patch("llm_wiki_core.snapshot.require_version"):
            publish_snapshot(self.root, alias="test", output_root=storage)
        resolved = resolve_snapshot(alias="test", output_root=storage)
        self.assertEqual(resolved.status, "last_known_good")
        self.assertEqual(resolved.digest, current["digest"])

    def test_mcp_reads_refuse_old_roots_and_registry_diagnostics_work(self):
        declare_okf(self.root, "0.2")
        with patch.dict(os.environ, {"LLM_WIKI_HOME": str(self.directory / "registry")}):
            register_wiki("test", self.root)
            self.assertEqual(get_wiki("test")["alias"], "test")
            self.assertEqual(list_wikis()["wikis"][0]["alias"], "test")
            self.assertIn("compatibility", doctor("test"))
            operations = (
                lambda: wiki_runtime.agent_manual("test"),
                lambda: wiki_runtime.overview("test"),
                lambda: wiki_runtime.query_pages("test"),
                lambda: wiki_runtime.links("test", "page.md"),
                lambda: wiki_runtime.backlinks("test", "page.md"),
                lambda: wiki_runtime.around("test", "page.md"),
                lambda: wiki_runtime.context_pack("test", "page.md"),
                lambda: wiki_runtime.compiled_context("test", "What is available?"),
                lambda: wiki_runtime.graph_health("test"),
                lambda: wiki_runtime.maintenance_candidates("test"),
                lambda: wiki_runtime.get_page("test", "page.md"),
                lambda: wiki_runtime.get_source_excerpt("test", source="sources/a.md"),
                lambda: wiki_runtime.wiki_reconcile_temporal_candidates("test", []),
            )
            for operation in operations:
                with self.subTest(operation=operation), self.assertRaises(WikiMcpError) as raised:
                    operation()
                self.assertEqual(raised.exception.code, "OKF_VERSION_UNSUPPORTED")


if __name__ == "__main__":
    unittest.main()
