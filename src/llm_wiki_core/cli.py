from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from .compiler import compile_context
from .contracts import CompileRequest, ContractError
from .doctor import inspect_runtime
from .kernel_projection import KernelProjectionError, compile_kernel_projection
from .migration import (
    MigrationError,
    apply_migration,
    dry_run_migration,
    inspect_migration,
    rollback_migration,
    verify_migration,
)
from .snapshot import SnapshotError, publish_snapshot, resolve_snapshot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="llm-wiki")
    commands = parser.add_subparsers(dest="command", required=True)
    compile_parser = commands.add_parser(
        "compile-context",
        help="Compile question-shaped evidence from a wiki",
    )
    compile_parser.add_argument("--wiki", required=True, help="Path to the wiki root")
    compile_parser.add_argument("--alias", required=True, help="Alias recorded in the response")
    compile_parser.add_argument("--question", required=True)
    compile_parser.add_argument("--seed", action="append", default=[], dest="seeds")
    compile_parser.add_argument("--state-view", default="current")
    compile_parser.add_argument("--target-bytes", type=int, default=48_000)
    compile_parser.add_argument("--max-bytes", type=int, default=192_000)
    compile_parser.add_argument("--max-content-bytes", type=int)
    compile_parser.add_argument("--target-items", type=int, default=24)
    compile_parser.add_argument("--max-items", type=int, default=96)
    compile_parser.add_argument("--max-estimated-tokens", type=int)
    compile_parser.add_argument("--max-delivery-bytes", type=int)
    compile_parser.add_argument(
        "--delivery-format",
        choices=("anvil_prompt_evidence_v1",),
    )
    compile_parser.add_argument("--contract-version", default="1")
    compile_parser.add_argument("--temporal-view", choices=("current", "historical", "transition", "lineage", "conflict"))
    compile_parser.add_argument("--request-time")
    compile_parser.add_argument("--world-at")
    compile_parser.add_argument("--known-at")
    compile_parser.add_argument("--transition-from")
    compile_parser.add_argument("--transition-to")
    compile_parser.add_argument("--workspace-directory-alias")
    compile_parser.add_argument(
        "--workspace-remote",
        action="append",
        default=[],
        dest="workspace_remotes",
    )

    ontology = commands.add_parser("ontology", help="Inspect typed relations")
    for_op = ontology.add_subparsers(dest="ontology_command", required=True)
    for name in ("show", "check", "coverage", "relations", "resolve"):
        op = for_op.add_parser(name)
        op.add_argument("--wiki", required=True)
        if name == "relations":
            op.add_argument("--page", required=True)
        if name == "resolve":
            op.add_argument("--name", required=True)
    ledger = commands.add_parser("ledger", help="Inspect or administer wiki write grants")
    operations = ledger.add_subparsers(dest="ledger_command", required=True)
    for name in ("list", "verify", "grant", "revoke"):
        op = operations.add_parser(name)
        op.add_argument("--wiki", required=True)
        if name in ("grant", "revoke"):
            op.add_argument("--target", required=True)
            op.add_argument("--writer", required=True)
            op.add_argument("--reason", required=name == "grant", default="")

    stamp = commands.add_parser("stamp", help="Stamp pages edited by hand")
    stamp.add_argument("--wiki", required=True)
    stamp.add_argument("--by", required=True)

    recall = commands.add_parser("recall-eval", help="Score retrieval against labelled page paths")
    recall.add_argument("--wiki", required=True)
    recall.add_argument("--questions", required=True)
    recall.add_argument("--ranker", action="append", required=True)
    recall.add_argument("--split", choices=("dev", "test", "all"), default="all")
    recall.add_argument("--k", type=int, default=5)
    recall.add_argument("--json", action="store_true")

    export_parser = commands.add_parser("export-okf", help="Export a conforming OKF 0.2 exchange bundle")
    export_parser.add_argument("--wiki", required=True)
    export_parser.add_argument("--output", required=True)

    doctor_parser = commands.add_parser("doctor", help="Inspect wiki runtime compatibility")
    doctor_parser.add_argument("--wiki", required=True, help="Path to the wiki root")

    snapshot_parser = commands.add_parser(
        "publish-snapshot",
        help="Publish an immutable, content-addressed wiki snapshot",
    )
    snapshot_parser.add_argument("--wiki", required=True, help="Path to the wiki root")
    snapshot_parser.add_argument("--alias", required=True, help="Stable local snapshot alias")
    snapshot_parser.add_argument("--output-root", required=True, help="Explicit local snapshot storage root")

    resolve_snapshot_parser = commands.add_parser(
        "resolve-snapshot",
        help="Resolve and verify the current or last-known-good wiki snapshot",
    )
    resolve_snapshot_parser.add_argument("--alias", required=True, help="Stable local snapshot alias")
    resolve_snapshot_parser.add_argument("--output-root", required=True, help="Explicit local snapshot storage root")

    kernel_parser = commands.add_parser(
        "compile-kernel",
        help="Project exact ordered collaboration-kernel sections from an immutable snapshot",
    )
    kernel_parser.add_argument("--alias", required=True, help="Stable local snapshot alias")
    kernel_parser.add_argument("--output-root", required=True, help="Explicit local snapshot storage root")
    kernel_parser.add_argument(
        "--source",
        action="append",
        required=True,
        help='Repeatable JSON object with exactly {"role","page","section"}',
    )

    migrate_parser = commands.add_parser("migrate", help="Inspect and operate an explicit wiki migration")
    migration_commands = migrate_parser.add_subparsers(dest="migration_command", required=True)
    for name in ("inspect", "dry-run", "verify"):
        command = migration_commands.add_parser(name)
        command.add_argument("--wiki", required=True, help="Path to the wiki root")
    apply_parser = migration_commands.add_parser("apply")
    apply_parser.add_argument("--wiki", required=True, help="Path to the wiki root")
    apply_parser.add_argument("--plan-hash", required=True, help="Exact hash returned by inspect/dry-run")
    rollback_parser = migration_commands.add_parser("rollback")
    rollback_parser.add_argument("--wiki", required=True, help="Path to the wiki root")
    rollback_parser.add_argument("--receipt-id", required=True)
    for command in migration_commands.choices.values():
        command.add_argument("--to", choices=("runtime", "x-prefix", "records"), default="runtime")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "compile-context":
            temporal = None
            if args.temporal_view is not None:
                temporal = {
                    "view": args.temporal_view,
                    "request_time": args.request_time,
                }
                if args.world_at is not None:
                    temporal["world_at"] = args.world_at
                if args.known_at is not None:
                    temporal["known_at"] = args.known_at
                if args.transition_from is not None or args.transition_to is not None:
                    temporal["transition"] = {
                        "from": args.transition_from,
                        "to": args.transition_to,
                    }
            budget = {
                "target_bytes": args.target_bytes,
                "max_bytes": args.max_bytes,
                "max_content_bytes": args.max_content_bytes,
                "target_items": args.target_items,
                "max_items": args.max_items,
                "max_estimated_tokens": args.max_estimated_tokens,
            }
            if args.max_delivery_bytes is not None or args.delivery_format is not None:
                budget.update(
                    {
                        "max_delivery_bytes": args.max_delivery_bytes,
                        "delivery_format": args.delivery_format,
                    }
                )
            request_data = {
                "contract_version": args.contract_version,
                "alias": args.alias,
                "question": args.question,
                "seeds": args.seeds,
                "state_view": args.state_view,
                "budget": budget,
            }
            if temporal is not None:
                request_data["temporal"] = temporal
            if args.workspace_directory_alias is not None or args.workspace_remotes:
                request_data["workspace_identity"] = {
                    "directory_alias": args.workspace_directory_alias,
                    "remotes": args.workspace_remotes,
                }
            request = CompileRequest.from_mapping(
                request_data
            )
            payload = compile_context(Path(args.wiki), request).to_dict()
            _print(payload)
            return 0
        if args.command == "ontology":
            from .ontology import Ontology
            model = Ontology(Path(args.wiki), growth=True)
            op = args.ontology_command
            if op == "check":
                _print({"issues":model.issues})
                return int(any(i["severity"] == "error" for i in model.issues))
            if op == "relations":
                payload = model.relations(args.page)
            elif op == "resolve":
                payload = model.resolve(args.name)
            else:
                payload = model.show()
                if op == "coverage":
                    payload = payload["coverage"]
            _print(payload)
            return 0
        if args.command == "ledger":
            from .ledger import cli
            return cli(args)
        if args.command == "stamp":
            from .stamp import stamp
            _print(stamp(args.wiki, args.by))
            return 0
        if args.command == "recall-eval":
            from .recall import evaluate, report
            result = evaluate(args.wiki, args.questions, args.ranker, args.split, args.k)
            if args.json:
                _print(result)
            else:
                report(result)
            return 0
        if args.command == "export-okf":
            from .export_okf import export_okf, ExportError
            try:
                _print(export_okf(Path(args.wiki), Path(args.output)))
                return 0
            except ExportError as exc:
                print(json.dumps({"error": exc.to_dict()}), file=sys.stderr)
                return 2
        if args.command == "doctor":
            _print(inspect_runtime(Path(args.wiki)))
            return 0
        if args.command == "publish-snapshot":
            _print(
                publish_snapshot(
                    Path(args.wiki),
                    alias=args.alias,
                    output_root=Path(args.output_root),
                )
            )
            return 0
        if args.command == "resolve-snapshot":
            _print(
                resolve_snapshot(
                    alias=args.alias,
                    output_root=Path(args.output_root),
                ).to_dict()
            )
            return 0
        if args.command == "compile-kernel":
            _print(
                compile_kernel_projection(
                    alias=args.alias,
                    output_root=Path(args.output_root),
                    sources=_kernel_sources(args.source),
                ).to_dict()
            )
            return 0
        if args.command == "migrate":
            if args.to != "runtime" and args.migration_command in {"inspect", "dry-run"}:
                from .record_migration import plan_records
                payload = plan_records(Path(args.wiki), args.to).to_dict()
            elif args.to != "runtime" and args.migration_command == "verify":
                from .record_migration import verify_records
                root = Path(args.wiki).resolve()
                latest = root / ".llm-wiki/migrations/latest.json"
                if not latest.is_file():
                    raise MigrationError("MIGRATION_RECEIPT_INVALID", "No migration receipt")
                receipt = json.loads(latest.read_text())
                if receipt.get("migration_target") != args.to:
                    raise MigrationError("MIGRATION_RECEIPT_MISMATCH", "Wrong migration target")
                payload = verify_records(root, receipt)
            elif args.migration_command == "inspect":
                payload = inspect_migration(Path(args.wiki)).to_dict()
            elif args.migration_command == "dry-run":
                payload = dry_run_migration(Path(args.wiki)).to_dict()
            elif args.migration_command == "apply":
                payload = apply_migration(Path(args.wiki), plan_hash=args.plan_hash, target_kind=args.to)
            elif args.migration_command == "verify":
                payload = verify_migration(Path(args.wiki))
            elif args.migration_command == "rollback":
                payload = rollback_migration(Path(args.wiki), receipt_id=args.receipt_id)
            else:  # pragma: no cover - argparse guarantees the command set
                raise AssertionError(f"Unhandled migration command: {args.migration_command}")
            _print(payload)
            return 0 if payload.get("status") != "failed" else 3
    except (ContractError, KernelProjectionError, MigrationError, SnapshotError) as exc:
        print(json.dumps({"error": exc.to_dict()}, ensure_ascii=False), file=sys.stderr)
        return 2
    except Exception as exc:
        error = {
            "code": "UNEXPECTED_ERROR",
            "message": "Unexpected llm-wiki CLI error",
            "details": {"type": type(exc).__name__},
        }
        print(json.dumps({"error": error}), file=sys.stderr)
        return 1
    raise AssertionError(f"Unhandled command: {args.command}")


def _kernel_sources(values: Sequence[str]) -> tuple[dict, ...]:
    sources: list[dict] = []
    for index, value in enumerate(values):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise KernelProjectionError(
                "KERNEL_SOURCE_JSON_INVALID",
                "Kernel --source must be valid JSON",
                {"source_index": index},
            ) from exc
        if not isinstance(parsed, dict):
            raise KernelProjectionError(
                "KERNEL_SOURCE_JSON_INVALID",
                "Kernel --source JSON must be an object",
                {"source_index": index},
            )
        sources.append(parsed)
    return tuple(sources)


def _print(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
