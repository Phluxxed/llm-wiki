import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

from llm_wiki_core.okf import read_fields
from llm_wiki_core.schema import schemas
from llm_wiki_core.stamp import parts, stamp
from llm_wiki_core.wiki_scripts.lint import inspect, check_okf_conformance
from tests.wiki_fixture import write_md, REPO_ROOT


class RecordTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "_templates").mkdir()
        (self.root / "index.md").write_text('---\nokf_version: "0.3"\n---\n## Notes\n* [A](./notes/a.md) - A\n')
        self.schema = self.root / "_templates/note.schema.yaml"
        self.schema.write_text("type: note\ndirectory: notes\nstale_after_days: 7\nfields:\n  - {index: 1, name: stage, type: enum, values: [one, two]}\n")
        (self.root / "_templates/note.md").write_text("## Body\n")
        self.page = self.root / "notes/a.md"
        self.record = {"type": "note", "title": "A", "description": "A", "tags": [], "status": "stable",
                       "x-llmwiki-owner": "team:test", "x-llmwiki-category": "Notes",
                       "generated": {"by": "custom:agent", "at": "2026-01-02"},
                       "verified": [{"by": "human:vik", "at": "2026-01-01"}]}
        write_md(self.page, self.record, "## Body\nHello")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def commit(self):
        self.git("init")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "fixture")

    def test_stamp_and_growth(self):
        self.assertFalse(stamp(self.root, "team:test")["ran"])
        self.commit()
        self.page.write_text(self.page.read_text() + "World\n")
        os.utime(self.page, (1704067200, 1704067200))
        result = stamp(self.root, "custom:writer")
        record, body = parts(self.page.read_text())
        self.assertEqual(len(result["stamped"]), 1)
        from datetime import datetime
        self.assertEqual(datetime.fromisoformat(record["generated"]["at"]).timestamp(), 1704067200)
        self.assertEqual(datetime.fromisoformat(record["stale_after"]).timestamp(), 1704067200 + 7*86400)
        self.assertEqual(record["verified"], self.record["verified"])
        self.assertTrue(body.endswith("World\n"))
        self.schema.write_text("type: note\nfields: []\n")
        self.assertIn("schema_field_removed", [i["check"] for i in schemas(self.root)[1]])

    def test_schema_and_time(self):
        del self.record["x-llmwiki-owner"]
        self.record.update(extra=1, stage="three", stale_after="2026-01-01T12:00:00")
        write_md(self.page, self.record, "## Body")
        checks = {i["check"] for i in inspect(self.root)[1]}
        self.assertTrue({"schema_unknown_field", "schema_missing_field", "schema_enum", "okf_datetime"} <= checks)
        self.schema.rename(self.schema.with_name("wrong.schema.yaml"))
        self.assertIn("schema_invalid", {i["check"] for i in schemas(self.root)[1]})

    def test_trust_and_deadline(self):
        now = "2026-02-01T00:00:00Z"
        self.assertEqual(read_fields(self.record, now)["trust"], "unverified")
        self.assertFalse(read_fields(self.record, now)["stale"])
        self.record["verified"][0]["at"] = "2026-01-03"
        self.assertEqual(read_fields(self.record, now)["trust"], "human-reviewed")
        self.record["verified"][0]["by"] = "process:check"
        self.record["stale_after"] = "2026-02-01"
        self.assertEqual(read_fields(self.record, now)["trust"], "machine-confirmed")
        self.assertTrue(read_fields(self.record, now)["stale"])

    def test_upstream_bundle_control_files(self):
        roots = [p.parent for p in (REPO_ROOT / "tests/fixtures/okf-0.3").glob("*/index.md")]
        self.assertEqual(len(roots), 4)
        for root in roots:
            with self.subTest(bundle=root.name):
                self.assertEqual(check_okf_conformance(root), [])

    def test_prefix_apply_and_rollback(self):
        from llm_wiki_core.migration import apply_migration, rollback_migration
        from llm_wiki_core.record_migration import plan_records
        self.schema.write_text("type: note\ndirectory: notes\nfields: []\n")
        original = self.page.read_bytes().replace(b"x-llmwiki-owner:", b"owner:").replace(b"x-llmwiki-category:", b"category:")
        self.page.write_bytes(original)
        self.commit()
        plan = plan_records(self.root, "x-prefix")
        self.assertEqual(plan.blockers, ())
        receipt = apply_migration(self.root, plan_hash=plan.plan_hash, target_kind="x-prefix")
        self.assertEqual(receipt["verification"], "passed")
        self.assertIn(b"x-llmwiki-owner:", self.page.read_bytes())
        rollback_migration(self.root, receipt_id=receipt["receipt_id"])
        self.assertEqual(self.page.read_bytes(), original)
        self.page.write_bytes(original.replace(b"owner:", b"x-llmwiki-owner: human:test\nowner:"))
        self.assertTrue(plan_records(self.root, "x-prefix").blockers)
