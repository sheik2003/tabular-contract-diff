"""Contract validation, read-only SQLite snapshots, and deterministic diffs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import sqlite3
from typing import Any, Literal

Severity = Literal["breaking", "review", "additive"]
SEVERITIES = {"breaking": 0, "review": 1, "additive": 2}


class ContractError(ValueError):
    """A contract or snapshot could not be safely interpreted."""


@dataclass(frozen=True)
class Change:
    severity: Severity
    code: str
    table: str
    column: str | None
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(k, str) and k for k in value):
        raise ContractError(f"{path}: expected an object with nonempty string keys")
    return value


def _require_fields(obj: dict, required: set[str], path: str) -> None:
    missing = required - obj.keys()
    extra = obj.keys() - required
    if missing:
        raise ContractError(f"{path}: missing fields: {', '.join(sorted(missing))}")
    if extra:
        raise ContractError(f"{path}: unknown fields: {', '.join(sorted(extra))}")


def _normalize_type(declared: str) -> str:
    return " ".join(declared.upper().split())


def validate_contract(data: Any) -> dict[str, Any]:
    """Validate v1 and return a normalized copy (input is not mutated)."""
    root = _object(data, "contract")
    _require_fields(root, {"format_version", "tables"}, "contract")
    if type(root["format_version"]) is not int or root["format_version"] != 1:
        raise ContractError("contract.format_version: expected integer 1")
    tables = _object(root["tables"], "tables")
    normalized = {}
    for tname, tab_data in sorted(tables.items()):
        path = f"tables[{tname!r}]"
        tab = _object(tab_data, path)
        _require_fields(tab, {"columns", "primary_key"}, path)
        columns = _object(tab["columns"], f"{path}.columns")
        if not columns:
            raise ContractError(f"{path}.columns: at least one column is required")
        ncolumns = {}
        for cname, col_data in sorted(columns.items()):
            cpath = f"{path}.columns[{cname!r}]"
            col = _object(col_data, cpath)
            _require_fields(col, {"type", "nullable", "default", "generated"}, cpath)
            if not isinstance(col["type"], str):
                raise ContractError(f"{cpath}.type: expected string")
            if type(col["nullable"]) is not bool:
                raise ContractError(f"{cpath}.nullable: expected boolean")
            if col["default"] is not None and not isinstance(col["default"], str):
                raise ContractError(f"{cpath}.default: expected string or null")
            if col["generated"] not in ("none", "virtual", "stored"):
                raise ContractError(f"{cpath}.generated: expected none, virtual, or stored")
            ncolumns[cname] = {
                "type": _normalize_type(col["type"]),
                "nullable": col["nullable"],
                "default": col["default"],
                "generated": col["generated"],
            }
        pk = tab["primary_key"]
        if not isinstance(pk, list) or not all(isinstance(x, str) for x in pk):
            raise ContractError(f"{path}.primary_key: expected an array of column names")
        if len(pk) != len(set(pk)) or any(c not in ncolumns for c in pk):
            raise ContractError(f"{path}.primary_key: names must be unique existing columns")
        normalized[tname] = {"columns": ncolumns, "primary_key": list(pk)}
    return {"format_version": 1, "tables": normalized}


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ContractError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def load_contract(path: Path | str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream, object_pairs_hook=_reject_duplicates)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ContractError(f"{path}: {exc}") from exc
    return validate_contract(data)


def snapshot_sqlite(path: Path | str) -> dict[str, Any]:
    """Read schema metadata only from ordinary SQLite tables; never read rows."""
    file = Path(path)
    if not file.is_file():
        raise ContractError(f"not an existing SQLite file: {file}")
    if sqlite3.sqlite_version_info < (3, 37, 0):
        raise ContractError("SQLite 3.37 or newer is required for snapshots")
    uri = file.resolve().as_uri() + "?mode=ro"
    conn = None
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN")
        names = [row[1] for row in conn.execute("PRAGMA main.table_list")
                 if row[0] == "main" and row[2] == "table"
                 and not row[1].startswith("sqlite_")]
        tables: dict[str, Any] = {}
        for name in sorted(names):
            # Parameterized table-valued PRAGMA handles quotes and punctuation.
            rows = conn.execute(
                'SELECT name, type, "notnull", dflt_value, pk, hidden '
                'FROM pragma_table_xinfo(?, ?) ORDER BY cid', (name, "main")
            ).fetchall()
            columns = {}
            pk: list[tuple[int, str]] = []
            for cname, declared, notnull, default, pk_pos, hidden in rows:
                if hidden == 1:
                    continue
                if pk_pos:
                    pk.append((pk_pos, cname))
                columns[cname] = {
                    "type": declared or "",
                    "nullable": not bool(notnull),
                    "default": default,
                    "generated": {2: "virtual", 3: "stored"}.get(hidden, "none"),
                }
            tables[name] = {"columns": columns,
                            "primary_key": [c for _, c in sorted(pk)]}
        return validate_contract({"format_version": 1, "tables": tables})
    except sqlite3.Error as exc:
        raise ContractError(f"cannot snapshot {file}: {exc}") from exc
    finally:
        if conn is not None:
            conn.close()


def compare(before: dict[str, Any], after: dict[str, Any]) -> list[Change]:
    """Classify differences conservatively; no destructive action is performed."""
    old = validate_contract(before)["tables"]
    new = validate_contract(after)["tables"]
    changes: list[Change] = []

    def add(severity: Severity, code: str, table: str,
            column: str | None, detail: str) -> None:
        changes.append(Change(severity, code, table, column, detail))

    for table in old.keys() - new.keys():
        add("breaking", "table_removed", table, None, "Previously present table removed.")
    for table in new.keys() - old.keys():
        add("additive", "table_added", table, None, "New table.")
    for table in old.keys() & new.keys():
        a, b = old[table], new[table]
        if a["primary_key"] != b["primary_key"]:
            add("breaking", "primary_key_changed", table, None,
                f"Primary key changed from {a['primary_key']!r} to {b['primary_key']!r}.")
        first, second = a["columns"], b["columns"]
        for column in first.keys() - second.keys():
            add("breaking", "column_removed", table, column, "Previously present column removed.")
        for column in second.keys() - first.keys():
            c = second[column]
            if c["generated"] != "none":
                add("review", "generated_column_added", table, column, "New generated column.")
            elif c["nullable"]:
                add("additive", "nullable_column_added", table, column, "New nullable column.")
            elif c["default"] is not None:
                add("review", "required_column_with_default_added", table, column,
                    "New required column has a declared default; verify inserts and backfill.")
            else:
                add("breaking", "required_column_added", table, column,
                    "New required column has no declared default; existing writers may fail.")
        for column in first.keys() & second.keys():
            prev, cur = first[column], second[column]
            if prev["type"] != cur["type"]:
                add("breaking", "column_type_changed", table, column,
                    f"Type declaration changed from {prev['type']!r} to {cur['type']!r}.")
            if prev["nullable"] and not cur["nullable"]:
                add("breaking", "nullability_tightened", table, column, "Column now declares NOT NULL.")
            if not prev["nullable"] and cur["nullable"]:
                add("review", "nullability_relaxed", table, column,
                    "NULL is now allowed by the declaration; downstream readers may assume otherwise.")
            if prev["default"] != cur["default"]:
                severity: Severity = ("breaking" if prev["default"] is not None
                                      and cur["default"] is None
                                      and not cur["nullable"] and cur["generated"] == "none"
                                      else "review")
                add(severity, "default_changed", table, column,
                    "Default expression changed; verify writer behavior.")
            if prev["generated"] != cur["generated"]:
                add("breaking", "generation_changed", table, column,
                    f"Generation changed from {prev['generated']} to {cur['generated']}.")
    return sorted(changes, key=lambda c: (SEVERITIES[c.severity], c.table,
                                         c.column or "", c.code))
