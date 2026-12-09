from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from llm_wiki_core.compiler import compile_context
from llm_wiki_core.contracts import CompileRequest
from llm_wiki_core.maintenance import build_maintenance_packet
from tests.wiki_fixture import base_fm, declare_okf, write_md


class SourceProviderTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = declare_okf(Path(self._tmp.name))
        (self.root / "sources").mkdir()
        (self.root / "sources" / "runtime.md").write_text(
            "The canonical runtime owns traversal behavior.",
            encoding="utf-8",
        )
        write_md(
            self.root / "systems" / "runtime.md",
            base_fm(
                title="Runtime",
                source="sources/runtime.md",
                knowledge_state="current",
            ),
            "Runtime summary.",
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_source_excerpt_is_the_authority_not_the_page_reference(self):
        request = CompileRequest.from_mapping(
            {"alias": "test", "question": "What does Runtime own?", "seeds": []}
        )

        response = compile_context(self.root, request).to_dict()

        page = next(item for item in response["evidence"] if item["provider"] == "frontmatter")
        source = next(item for item in response["evidence"] if item["provider"] == "source")
        self.assertIn("source_reference", page["authority_signals"])
        self.assertNotIn("authority", page["roles"])
        self.assertEqual(source["source"], "sources/runtime.md")
        self.assertEqual(source["authority_signals"], ["source_excerpt"])
        self.assertIn("authority", source["roles"])
        self.assertTrue(response["stop"]["sufficient"])

    def test_unsafe_source_path_is_diagnostic_and_never_read(self):
        (self.root / "secret.md").write_text("do not leak", encoding="utf-8")
        write_md(
            self.root / "systems" / "escape.md",
            base_fm(title="Escape", source="../secret.md", knowledge_state="current"),
            "Escape summary.",
        )
        request = CompileRequest.from_mapping(
            {"alias": "test", "question": "What does Escape contain?", "seeds": []}
        )

        response = compile_context(self.root, request).to_dict()

        self.assertNotIn("do not leak", str(response))
        diagnostic = next(item for item in response["diagnostics"] if item["code"] == "SOURCE_PATH_INVALID")
        self.assertEqual(diagnostic["provider"], "source")
        self.assertEqual(diagnostic["details"]["source"], "../secret.md")

    def test_plural_local_source_is_retrieved_without_fetching_external_resources(self):
        write_md(
            self.root / "systems" / "plural.md",
            base_fm(
                title="Plural", status="stable",
                sources=[{"resource": "/sources/runtime.md"}, {"resource": "https://example.com/no-fetch"}],
                verified={"by": "human:vik", "at": "2026-01-01T00:00:00Z"},
            ),
            "Plural source references.",
        )
        response = compile_context(self.root, CompileRequest.from_mapping({
            "alias": "test", "question": "What does canonical runtime own?", "seeds": ["systems/plural.md"],
        })).to_dict()
        source = next(item for item in response["evidence"] if item["provider"] == "source")
        self.assertEqual(source["source"], "sources/runtime.md")
        self.assertIn("canonical runtime owns traversal", source["content"])
        self.assertNotIn("metadata", source)

    def test_native_sources_report_missing_and_unsafe_local_paths_and_keep_spaces(self):
        (self.root / "notes").mkdir(exist_ok=True)
        (self.root / "notes" / "secret.md").write_text("private marker", encoding="utf-8")
        (self.root / "sources" / "release note.md").write_text("Canonical release policy.", encoding="utf-8")
        write_md(self.root / "notes" / "release.md", base_fm(
            title="Release", knowledge_state="current", sources=[
                {"resource": "../sources/release note.md"},
                {"resource": "/sources/missing.md"},
                {"resource": "/notes/secret.md"},
                {"resource": "../../outside.md"},
                {"resource": "/sources/invalid\x00.md"},
                {"resource": "all queries in project X"},
                {"resource": "https://example.com/no-fetch"},
            ],
        ), "Release policy.")
        response = compile_context(self.root, CompileRequest.from_mapping({
            "alias": "test", "question": "What is Release policy?", "seeds": ["notes/release.md"],
        })).to_dict()
        sources = [item for item in response["evidence"] if item["provider"] == "source"]
        self.assertEqual([item["source"] for item in sources], ["sources/release note.md"])
        self.assertNotIn("private marker", str(response))
        diagnostics = [item for item in response["diagnostics"] if item["provider"] == "source"]
        self.assertEqual(sorted(item["code"] for item in diagnostics), [
            "SOURCE_NOT_FOUND", "SOURCE_PATH_INVALID", "SOURCE_PATH_INVALID", "SOURCE_PATH_INVALID",
        ])
        packet = build_maintenance_packet(self.root, alias="test")
        gaps = [item for item in packet["candidates"]
                if item["page"] == "notes/release.md" and item["kind"] == "source_gap"]
        self.assertEqual(len(gaps), 4)
        self.assertEqual({item["evidence"][0]["locator"]["field"] for item in gaps}, {"sources"})

    def test_native_runtime_uses_prefixed_state_and_plural_source_fields(self):
        write_md(self.root / "notes" / "native.md", {
            "title": "Native", "type": "article", "knowledge_state": "current",
            "source": "sources/runtime.md", "x-llmwiki-knowledge_state": "historical",
            "sources": [{"resource": "/sources/runtime.md"}],
        }, "Native runtime policy.")
        response = compile_context(self.root, CompileRequest.from_mapping({
            "alias": "test", "question": "What is Native runtime policy?", "seeds": ["notes/native.md"],
            "state_view": "historical",
        })).to_dict()
        native = next(item for item in response["evidence"] if item["page"] == "notes/native.md" and item["provider"] == "seed")
        self.assertEqual(native["authored_state"], "historical")
        self.assertEqual(native["source"], "/sources/runtime.md")


if __name__ == "__main__":
    unittest.main()
