from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import tempfile
import unittest

from llm_wiki_core.contracts import ContractError, WorkspaceIdentity
from llm_wiki_core.stamp import parts
from llm_wiki_core.writes import remote_name, write, WriteScope


def shared_write(root, title):
    return write(root, "create", caller=WorkspaceIdentity("fixture"), type="note", title=title, description="About " + title,
                 body="## Body\nUseful text.\n", log_note="add page", model="example")


def setup_wiki(root):
    (root / "_templates").mkdir()
    (root / "index.md").write_text('---\nokf_version: "0.3"\n---\n## Notes\n')
    (root / "log.md").write_text("")
    (root / "_templates/note.md").write_text('---\ntype: note\nx-llmwiki-owner: team:wiki\nx-llmwiki-category: Notes\n---\n## Body\n')
    (root / "_templates/note.schema.yaml").write_text('type: note\ndirectory: notes\nfields: []\nstale_after_days: 3\n')
    (root / ".llm-wiki.toml").write_text('schema_version="1"\nruntime_contract="3"\n[writes]\nenabled=true\n')


class WriteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        setup_wiki(self.root)
        self.caller = WorkspaceIdentity("fixture")

    def call(self, action, page="notes/a.md", **inputs):
        return write(self.root, action, page=page, caller=self.caller, log_note="checked", model="example", **inputs)

    def test_concurrent_create_and_confirm(self):
        with ProcessPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(shared_write, self.root, n) for n in ("A", "B")]
            self.assertTrue(all(j.result()["rendered"] for j in jobs))
        for name in ("a", "b"):
            self.assertIn("notes/" + name, (self.root / "index.md").read_text())
            self.assertIn("notes/" + name, (self.root / "log.md").read_text())
        page = self.root / "notes/a.md"
        before, body = parts(page.read_text())
        self.call("confirm")
        after, after_body = parts(page.read_text())
        self.assertEqual((before["generated"], body), (after["generated"], after_body))
        self.assertEqual(after["verified"][0]["by"], "agent/example")
        self.call("append", section="Body", text="Another paragraph")
        final = parts(page.read_text())[0]
        self.assertEqual(final["verified"], after["verified"])
        self.assertNotEqual(final["generated"], after["generated"])

    def test_rollback_and_forbidden(self):
        shared_write(self.root, "A")
        pages = [self.root / p for p in ("notes/a.md", "index.md", "log.md", "wiki.html")]
        before = [p.read_bytes() for p in pages]
        for args, code in [({"old_text": "## Body", "new_text":"## Missing"}, "LINT_REGRESSION"),
                           ({"old_text":"type: note","new_text":"type: project"}, "OWNERSHIP_FIELD_CHANGED")]:
            with self.assertRaises(ContractError) as error:
                self.call("edit", **args)
            self.assertEqual(error.exception.code, code)
            self.assertEqual(before, [p.read_bytes() for p in pages])
        for path in ("index.md", "log.md", "sources/test.md", "../outside.md"):
            with self.assertRaises(ContractError) as error:
                self.call("confirm", page=path)
            self.assertEqual(error.exception.code, "WRITE_FORBIDDEN")

    def test_opt_in_and_remote_normalisation(self):
        (self.root / ".llm-wiki.toml").unlink()
        self.assertFalse(WriteScope(self.root, self.caller).describe()["writes_enabled"])
        with self.assertRaises(ContractError) as error:
            self.call("confirm")
        self.assertEqual(error.exception.code, "WRITES_DISABLED")
        for url in ("git@Host:Grp/Repo.git", "https://user@host/grp/repo.git", "ssh://git@host:2222/grp/repo"):
            self.assertEqual(remote_name(url), "host/grp/repo")
