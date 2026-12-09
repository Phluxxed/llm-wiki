from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from llm_wiki_core.cli import main
from llm_wiki_core.wiki_scripts import render
from tests.wiki_fixture import create_wiki_root, write_md


class MigrationCliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = create_wiki_root(Path(self._tmp.name) / "wiki")
        self.index = self.root / "index.md"
        self.index.write_text('---\nokf_version: "0.2"\n---\n\n## Notes\n* [A](./notes/a.md) - Example note\n')
        self.original_index = self.index.read_bytes()
        (self.root / "log.md").write_text("# Log\n\n## [2026-06-23] init | Created wiki\n  Imported the original entries.\n")
        template = self.root / "_templates/note.md"
        template.parent.mkdir()
        template.write_text("## Body\n")
        self.source = self.root / "sources/original.md"
        self.source.parent.mkdir()
        self.source.write_text("# Original source\n\nOriginal source text.\n")
        self.original_source = self.source.read_bytes()
        self.page = self.root / "notes/a.md"
        write_md(self.page, {
            "type": "note", "title": "A", "description": "Example note", "status": "stable", "tags": [],
            "owner": "team:example", "category": "Notes", "source": "sources/original.md",
        }, "## Body\n\nText from the original source.\n")
        self.original_page = self.page.read_bytes()
        for args in (("init",), ("add", "."), ("-c", "user.name=Test", "-c",
                     "user.email=test@example.invalid", "commit", "-m", "fixture")):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def tearDown(self):
        self._tmp.cleanup()

    def call(self, args: list[str]) -> tuple[int, dict]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main(args)
        return code, json.loads(stdout.getvalue())

    def test_doctor_and_migration_workflow_are_explicit_cli_commands(self):
        doctor_code, doctor = self.call(["doctor", "--wiki", str(self.root)])
        inspect_code, plan = self.call(["migrate", "inspect", "--wiki", str(self.root)])
        apply_code, receipt = self.call(
            [
                "migrate",
                "apply",
                "--wiki",
                str(self.root),
                "--plan-hash",
                plan["plan_hash"],
            ]
        )
        verify_code, verification = self.call(["migrate", "verify", "--wiki", str(self.root)])

        self.assertEqual(doctor_code, 0)
        self.assertEqual(doctor["compatibility"]["status"], "migration_available")
        self.assertEqual(inspect_code, 0)
        self.assertEqual(apply_code, 0)
        self.assertEqual(receipt["status"], "applied")
        self.assertEqual(plan["target"], "0.3")
        self.assertIn(b'0.3', self.index.read_bytes())
        self.assertIn(b'x-llmwiki-owner', self.page.read_bytes())
        self.assertIn(b'migration:unrecorded', self.page.read_bytes())
        self.assertIn(b'/sources/original.md', self.page.read_bytes())
        self.assertTrue(self.source.read_bytes().endswith(self.original_source))
        log = (self.root / "log.md").read_text()
        self.assertIn("**init**: Created wiki", log)
        self.assertIn("  Imported the original entries.", log)
        self.assertEqual(verify_code, 0)
        self.assertEqual(verification["status"], "passed")
        html = self.root / "wiki.html"
        render.run(self.root, html)
        self.assertIn("Imported the original entries.", html.read_text())
        code, rollback = self.call(["migrate", "rollback", "--wiki", str(self.root),
                                    "--receipt-id", receipt["receipt_id"]])
        self.assertEqual(code, 0)
        self.assertEqual(rollback["status"], "rolled_back")
        self.assertEqual(self.index.read_bytes(), self.original_index)
        self.assertEqual(self.page.read_bytes(), self.original_page)
        self.assertEqual(self.source.read_bytes(), self.original_source)

    def test_dry_run_alias_never_writes(self):
        code, plan = self.call(["migrate", "dry-run", "--wiki", str(self.root)])

        self.assertEqual(code, 0)
        self.assertEqual(plan["kind"], "record_migration_plan")
        self.assertFalse((self.root / ".llm-wiki.toml").exists())
        self.assertEqual(self.index.read_bytes(), self.original_index)

    def test_rejects_other_destinations(self):
        with contextlib.redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as error:
            main(["migrate", "dry-run", "--wiki", str(self.root), "--to", "0.2"])
        self.assertEqual(error.exception.code, 2)
        self.assertIn("invalid choice", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
