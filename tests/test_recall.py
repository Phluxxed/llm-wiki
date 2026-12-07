import json
import tempfile
import unittest
from pathlib import Path

from llm_wiki_core.contracts import ContractError
from llm_wiki_core.recall import evaluate
from tests.wiki_fixture import create_wiki_root, write_md, base_fm


class RecallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = create_wiki_root(Path(tmp.name) / "wiki")
        self.questions = Path(tmp.name) / "questions.jsonl"
        for name in ("ant", "bee"):
            write_md(self.root / f"insects/{name}.md", base_fm(title=name), name)
        labels = [("a", ["insects/ant.md"]), ("b", ["insects/bee.md"]), ("c", ["lost.md"]), ("d", [])]
        rows = [dict(id=key, pages=pages, prompt="Where is the bee?", split="test" if key == "d" else "dev") for key, pages in labels]
        self.questions.write_text("\n".join(map(json.dumps, rows)))

    def test_scores_labels_disagreements_and_splits(self):
        result = evaluate(self.root, self.questions, ["oracle", "alphabetical"], "dev", 1)
        self.assertEqual(result["rankers"]["oracle"]["mrr"], 1)
        alpha = result["rankers"]["alphabetical"]
        self.assertEqual((alpha["answerable"], alpha["topk_rate"], alpha["mrr"]), (2, 0.5, 0.5))
        self.assertEqual(result["disagreements"], ["b"])
        self.assertEqual(result["label_errors"], [{"id": "c", "pages": ["lost.md"]}])
        self.assertEqual(evaluate(self.root, self.questions, ["alphabetical"], "test")["rankers"]["alphabetical"]["no_page_any_result"], 1)

    def test_compile_and_invalid_inputs(self):
        result = evaluate(self.root, self.questions, ["compile"])
        self.assertEqual(result["rankers"]["compile"]["answerable"], 2)
        with self.assertRaisesRegex(ContractError, "at least one"):
            evaluate(self.root, self.questions, ["oracle"], k=0)
        with self.questions.open("a") as out:
            out.write('\n{"id": "a", "prompt": "duplicate", "pages": []}')
        with self.assertRaises(ContractError) as error:
            evaluate(self.root, self.questions, ["oracle"])
        self.assertEqual(error.exception.details["line"], 5)
