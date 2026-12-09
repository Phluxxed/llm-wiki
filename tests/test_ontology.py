from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from llm_wiki_core.contracts import ContractError
from llm_wiki_core.ontology import Ontology, vocabulary
from llm_wiki_core.stamp import set_fields
from llm_wiki_core.writes import write
from tests.test_target_writes import setup_wiki, shared_write
from tests.wiki_fixture import REPO_ROOT


class OntologyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        setup_wiki(self.root)
        for title in ("A", "B"):
            shared_write(self.root, title)
        self.file = self.root / "_templates/ontology.yaml"
        shutil.copyfile(REPO_ROOT / "_templates/ontology.yaml", self.file)

    def relate(self, page="A", **kwargs):
        return write(self.root, "relate", page=page, model="test", log_note="relate", **kwargs)

    def test_inverse_resolve_duplicate_rollback(self):
        self.relate(add=[dict(predicate="replaced_by", target="B", note="real evidence")], aliases=["A tool"])
        m = Ontology(self.root)
        self.assertEqual(m.resolve("a-tool")["matches"][0]["page"], "notes/a.md")
        inverse = m.relations("B")["relations"][0]
        self.assertEqual((inverse["predicate"],inverse["direction"]), ("replaces","incoming"))
        for pred, code in [("replaces", "ALREADY_STATED"), ("owned_by", "LINT_REGRESSION")]:
            orig = (self.root / "notes/b.md").read_bytes()
            with self.assertRaises(ContractError) as exc:
                self.relate("B", add=[dict(predicate=pred, target="A")])
            self.assertEqual(exc.exception.code, code)
            self.assertEqual(orig, (self.root / "notes/b.md").read_bytes())
        from llm_wiki_core.legacy import LegacyRuntime
        self.assertTrue(any(e.type=="relation:replaced_by" and e.weight==3 for e in LegacyRuntime(self.root).edges))

    def test_cardinality_reports_each_statement_page(self):
        shared_write(self.root, "C")
        self.file.write_text(self.file.read_text().replace(
            "inverse: replaced_by, domain:", "inverse: replaced_by, cardinality: one, domain:"
        ))
        for name in ("b", "c"):
            page = self.root / "notes" / f"{name}.md"
            page.write_text(set_fields(page.read_text(), {
                "x-llmwiki-relations": [{"predicate": "replaced_by", "target": "/notes/a.md"}],
            }))
        issues = Ontology(self.root).issues
        filenames = {issue["file"] for issue in issues if issue["check"] == "relation_cardinality"}
        self.assertEqual(filenames, {"notes/b.md", "notes/c.md"})

    def test_opt_in_growth_and_invalid(self):
        subprocess.run(["git","init","-q"],cwd=self.root,check=True)
        subprocess.run(["git","add","."],cwd=self.root,check=True)
        subprocess.run(["git","-c","user.name=T","-c","user.email=t@example.test","commit","-qm","before"],cwd=self.root,check=True)
        original = self.file.read_text()
        self.file.write_text(original.replace("inverse: has_part", "inverse: contains"))
        self.assertIn("ontology_term_redefined", [i["check"] for i in Ontology(self.root,growth=True).issues])
        self.file.unlink()
        self.assertFalse(Ontology(self.root).show()["enabled"])
        self.assertIn("ontology_term_removed", [i["check"] for i in Ontology(self.root,growth=True).issues])
        for bad in [original.replace("parent: thing","parent: absent",1),original.replace("inverse: has_part,","",1),
                    original.replace("id: record","id: project"), original.replace("id: project, parent: thing","id: project, parent: project"),
                    original.replace("types: [entity]","types: [project]")]:
            with self.assertRaises(ValueError):
                vocabulary(bad)
