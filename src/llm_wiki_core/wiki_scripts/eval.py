"""Evaluate the deterministic structural contract of a wiki."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from .lint import inspect


def main(argv=None, wiki_root=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--gate", action="store_true")
    args = parser.parse_args(argv)
    root = Path(wiki_root or Path.cwd())
    pages, issues = inspect(root)
    structural = [issue for issue in issues if issue["check"].startswith(("schema_", "okf_"))
                  or issue["check"] in {"broken_body_link", "missing_section"}]
    count = len(structural)
    score = 1 - count / (count + len(pages)) if count else 1.0
    directory = root / ".eval"
    thresholds = directory / "thresholds.json"
    threshold = json.loads(thresholds.read_text()).get("structural_validity", 1.0) if thresholds.exists() else 1.0
    passed = score >= threshold
    rationale = f"{count} structural issues across {len(pages)} pages"
    metric = dict(name="structural_validity", score=score, threshold=threshold, passed=passed,
                  rationale=rationale, insights=structural)
    result = dict(overall_passed=passed, metrics=[metric])
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    runs = directory / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    (runs / f"{stamp}.json").write_text(json.dumps(result, indent=2) + "\n")
    history = directory / "history.json"
    previous = json.loads(history.read_text()) if history.exists() else []
    previous.append(dict(timestamp=stamp, **result))
    history.write_text(json.dumps(previous, indent=2) + "\n")
    report = f"# Structural evaluation\n\n{'PASS' if passed else 'FAIL'} · {rationale}. Score {score:g}, threshold {threshold:g}.\n"
    (directory / "report.md").write_text(report)
    print(json.dumps(result) if args.json else report)
    return int(args.gate and not passed)
