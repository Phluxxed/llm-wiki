"""Evaluate retrieval against labelled, wiki-relative pages."""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath

from .compiler import compile_context
from .config import inspect_wiki_config
from .contracts import CompileRequest, ContractError
from .documents import collect_pages


def _oracle(question, folder, root, k):
    return question["pages"][:k]


def _alphabetical(question, folder, root, k):
    config = inspect_wiki_config(root).config
    return sorted(collect_pages(root, content=config.content if config else None))[:k]


def _compile(question, folder, root, k):
    request = {"contract_version": "3", "alias": root.name, "question": question["prompt"]}
    if folder:
        request["workspace_identity"] = {"directory_alias": folder, "remotes": []}
    result = compile_context(root, CompileRequest.from_mapping(request))
    return list(dict.fromkeys(item.page for item in result.evidence if item.page))[:k]


RANKERS = {"oracle": _oracle, "alphabetical": _alphabetical, "compile": _compile}


def _questions(path):
    seen = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("expected an object")
            for key in ("id", "prompt"):
                if not isinstance(row.get(key), str) or not row[key].strip():
                    raise ValueError(f"{key} must be a non-empty string")
            if row["id"] in seen:
                raise ValueError("duplicate question id")
            if row.get("split", "dev") not in ("dev", "test"):
                raise ValueError("invalid split")
            for key in ("folder", "session", "ts"):
                if key in row and not isinstance(row[key], str):
                    raise ValueError(f"{key} must be a string")
            if not isinstance(row.get("pages"), list):
                raise ValueError("pages must be a list")
            for label in row["pages"]:
                if not isinstance(label, str) or not label or PurePosixPath(label).is_absolute() or ".." in PurePosixPath(label).parts:
                    raise ValueError("pages must contain wiki-relative paths")
        except ValueError as exc:
            raise ContractError("RECALL_EVAL_QUESTION_INVALID", str(exc), {"line": number}) from exc
        seen.add(row["id"])
        yield row


def evaluate(root, questions, rankers, split="all", k=5):
    root = Path(root).resolve()
    if k < 1:
        raise ContractError("RECALL_EVAL_K_INVALID", "k must be at least one")
    unknown = sorted(set(rankers) - RANKERS.keys())
    if unknown:
        raise ContractError("RECALL_EVAL_RANKER_INVALID", "Unknown ranker", {"names": unknown})
    errors = []
    valid = []
    for question in _questions(Path(questions)):
        if split != "all" and question.get("split") != split:
            continue
        missing = [p for p in question["pages"] if not (root / p).resolve().is_relative_to(root) or not (root / p).is_file()]
        if missing:
            errors.append({"id": question["id"], "pages": missing})
        else:
            valid.append(question)
    scores = {}
    hits = {q["id"]: [] for q in valid}
    for name in dict.fromkeys(rankers):
        items = []
        for q in valid:
            ranked = RANKERS[name](q, q.get("folder"), root, k)[:k]
            rank = next((i for i, page in enumerate(ranked, 1) if page in q["pages"]), None)
            items.append(dict(id=q["id"], split=q.get("split"), labels=q["pages"], ranked=ranked, rank=rank))
            hits[q["id"]].append(rank is not None)
        answerable = sum(bool(item["labels"]) for item in items)
        ranks = [item["rank"] for item in items if item["rank"]]
        top1 = ranks.count(1)
        scores[name] = dict(answerable=answerable, top1=top1, topk=len(ranks),
                            top1_rate=top1 / answerable if answerable else 0,
                            topk_rate=len(ranks) / answerable if answerable else 0,
                            mrr=sum(1 / r for r in ranks) / answerable if answerable else 0,
                            no_page=len(items) - answerable,
                            no_page_any_result=sum(bool(i["ranked"]) and not i["labels"] for i in items),
                            items=items)
    return dict(rankers=scores, label_errors=errors, disagreements=[key for key, values in hits.items() if any(values) and not all(values)])


def report(result):
    for name, score in result["rankers"].items():
        print(f"{name}: top1 {score['top1']}/{score['answerable']}, topk {score['topk']}/{score['answerable']}, MRR {score['mrr']:.3f}")
        for item in score["items"]:
            print(f"  {item['id']}  rank {item['rank'] or '-'}")
    for error in result["label_errors"]:
        print(f"Missing label: {error['id']}")
    print("Disagreements:", ", ".join(result["disagreements"]))
