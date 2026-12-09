from __future__ import annotations

import shutil
from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parent.parent


def write_md(path: Path, frontmatter: dict, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fm = yaml.safe_dump(frontmatter, sort_keys=False).strip()
    path.write_text(f"---\n{fm}\n---\n{body}\n", encoding="utf-8")


def base_fm(**overrides):
    fm = {
        "title": "X",
        "x-llmwiki-category": "X",
        "status": "stable",
        "x-llmwiki-owner": "team:tests",
        "tags": [],
        "type": "article",
        "description": "A test page.",
        "generated": {"by": "agent/tests", "at": "2026-06-23T00:00:00Z"},
    }
    overrides = dict(overrides)
    for name in ("category", "owner", "mentioned_in", "knowledge_state", "temporal_claim_revisions", "identity"):
        if name in overrides:
            overrides["x-llmwiki-" + name] = overrides.pop(name)
    references = []
    for name in ("source", "evidence"):
        value = overrides.pop(name, None)
        references.extend([value] if isinstance(value, str) else value or [])
    if references and "sources" not in overrides:
        overrides["sources"] = [
            {"id": str(index), "resource": "/" + resource if resource.startswith("sources/") else resource}
            for index, resource in enumerate(dict.fromkeys(references), 1)
        ]
    fm.update(overrides)
    return fm


def declare_okf(path: Path, version: str = "0.3") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "index.md").write_text(f'---\nokf_version: "{version}"\n---\n', encoding="utf-8")
    return path


def create_wiki_root(path: Path, *, with_scripts: bool = True) -> Path:
    declare_okf(path)
    (path / "wiki-agent.md").write_text("# Wiki Agent\n", encoding="utf-8")
    (path / "log.md").write_text("## 2026-06-23\n\n* **Initialization**: Created wiki.\n", encoding="utf-8")

    if with_scripts:
        scripts = path / "scripts"
        scripts.mkdir()
        shutil.copyfile(REPO_ROOT / "scripts" / "wiki_graph.py", scripts / "wiki_graph.py")
        shutil.copyfile(REPO_ROOT / "scripts" / "query.py", scripts / "query.py")

    return path
