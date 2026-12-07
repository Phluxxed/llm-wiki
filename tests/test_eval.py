import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.wiki_fixture import base_fm, create_wiki_root, write_md, REPO_ROOT


class StructuralEvalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = create_wiki_root(Path(tmp.name) / "wiki", with_scripts=False)
        shutil.copytree(REPO_ROOT / "_templates/adapters", self.root / "scripts")
        self.page = self.root / "notes/a.md"
        write_md(self.page, base_fm(type="meta"), "A.")

    def invoke(self, *flags):
        return subprocess.run([sys.executable, self.root / "scripts/eval.py", *flags],
                              cwd=self.root.parent, capture_output=True, text=True)

    def test_removed_options_are_usage_errors(self):
        for flag in ("--judge", "--runs", "--metric", "--max-judge-calls", "--plan-judge-calls", "--changed-since"):
            with self.subTest(flag=flag):
                self.assertEqual(self.invoke(flag, "x").returncode, 2)

    def test_gate_threshold_and_history(self):
        def score(code):
            result = self.invoke("--json", "--gate")
            self.assertEqual(result.returncode, code, result.stderr)
            return json.loads(result.stdout)["metrics"][0]["score"]
        self.assertEqual(score(0), 1)
        self.page.write_text(self.page.read_text() + "[missing](oops.md)\n")
        self.assertEqual(score(1), 0.5)
        (self.root / ".eval/thresholds.json").write_text('{"structural_validity": 0.5}')
        self.assertEqual(score(0), 0.5)
        self.assertEqual(len(list((self.root / ".eval/runs").glob("*.json"))), 3)
        self.assertEqual(len(json.loads((self.root / ".eval/history.json").read_text())), 3)
