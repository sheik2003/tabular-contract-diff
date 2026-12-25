"""Command-line entry point for tabular-contract."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import Sequence

from . import __version__
from .core import ContractError, compare, load_contract, snapshot_sqlite


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tabular-contract", description="Snapshot and compare tabular schema contracts.")
    parser.add_argument("--version", action="version", version=__version__)
    cmds = parser.add_subparsers(dest="command", required=True)
    snap = cmds.add_parser("snapshot", help="Read ordinary table metadata from an existing SQLite database")
    snap.add_argument("database", type=Path)
    snap.add_argument("-o", "--output", type=Path, help="Write JSON to a new or existing manifest file (default: stdout)")
    diff = cmds.add_parser("diff", help="Compare baseline and proposed v1 JSON contracts")
    diff.add_argument("baseline", type=Path)
    diff.add_argument("proposed", type=Path)
    diff.add_argument("--format", choices=("text", "json"), default="text")
    diff.add_argument("--fail-on", choices=("breaking", "review", "none"),
                      default="breaking", help="Exit 1 at this severity or higher (default: breaking)")
    validate = cmds.add_parser("validate", help="Check the structure of a v1 manifest")
    validate.add_argument("manifest", type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "snapshot":
            if args.output is not None and args.output.resolve() == args.database.resolve():
                raise ContractError("snapshot output must not overwrite the database")
            if (args.output is not None and args.output.exists()
                    and args.database.exists() and args.output.samefile(args.database)):
                raise ContractError("snapshot output must not overwrite the database")
            # Also protect a SQLite database's active journal-related files.
            if args.output is not None:
                db = args.database.resolve()
                protected = [Path(str(db) + suffix) for suffix in ("-wal", "-shm", "-journal")]
                out = args.output.resolve()
                if out in protected or (out.exists() and any(p.exists() and out.samefile(p) for p in protected)):
                    raise ContractError("snapshot output must not overwrite a database sidecar")
            contract = snapshot_sqlite(args.database)
            result = json.dumps(contract, indent=2, ensure_ascii=False) + "\n"
            if args.output:
                args.output.write_text(result, encoding="utf-8")
            else:
                print(result, end="")
            return 0
        if args.command == "validate":
            load_contract(args.manifest)
            print("Valid v1 contract.")
            return 0
        changes = compare(load_contract(args.baseline), load_contract(args.proposed))
        counts = Counter(c.severity for c in changes)
        summary = {k: counts[k] for k in ("breaking", "review", "additive")}
        if args.format == "json":
            print(json.dumps({"summary": summary, "changes": [c.to_dict() for c in changes]},
                             indent=2, ensure_ascii=False))
        else:
            for c in changes:
                location = repr(c.table) if c.column is None else f"{c.table!r}.{c.column!r}"
                print(f"{c.severity.upper():8} {location}: {c.detail}")
            print(", ".join(f"{value} {key}" for key, value in summary.items()) + ".")
        return int(args.fail_on != "none" and (
            counts["breaking"] > 0 or (args.fail_on == "review" and counts["review"] > 0)))
    except (ContractError, OSError, UnicodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
