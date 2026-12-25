from copy import deepcopy
from pathlib import Path
import contextlib
import io
import json
import sqlite3
import tempfile
import unittest

from tabular_contract_diff import ContractError, compare, load_contract, snapshot_sqlite
from tabular_contract_diff.cli import main
from tabular_contract_diff.core import validate_contract


def column(declared="TEXT", nullable=True, default=None, generated="none"):
    return {"type": declared, "nullable": nullable, "default": default, "generated": generated}


def baseline():
    return {"format_version": 1, "tables": {
        "orders": {"columns": {"id": column("INTEGER", False), "status": column()},
                   "primary_key": ["id"]}}}


class ContractTests(unittest.TestCase):
    def test_deterministic_and_does_not_mutate(self):
        before = baseline()
        after = deepcopy(before)
        after["tables"]["orders"]["columns"]["status"]["type"] = " text  "
        self.assertEqual(compare(before, after), [])
        self.assertEqual(after["tables"]["orders"]["columns"]["status"]["type"], " text  ")

    def test_removed_column_breaking(self):
        before = baseline()
        after = deepcopy(before)
        del after["tables"]["orders"]["columns"]["status"]
        self.assertEqual([(c.code, c.severity) for c in compare(before, after)],
                         [("column_removed", "breaking")])

    def test_nullable_column_additive(self):
        before = baseline()
        after = deepcopy(before)
        after["tables"]["orders"]["columns"]["note"] = column()
        self.assertEqual(compare(before, after)[0].severity, "additive")

    def test_required_column_breaking(self):
        before = baseline()
        after = deepcopy(before)
        after["tables"]["orders"]["columns"]["note"] = column(nullable=False)
        self.assertEqual(compare(before, after)[0].code, "required_column_added")

    def test_required_with_default_requires_review(self):
        before = baseline()
        after = deepcopy(before)
        after["tables"]["orders"]["columns"]["note"] = column(nullable=False, default="'new'")
        self.assertEqual(compare(before, after)[0].severity, "review")

    def test_tightened_nullability(self):
        before = baseline()
        after = deepcopy(before)
        after["tables"]["orders"]["columns"]["status"]["nullable"] = False
        self.assertEqual(compare(before, after)[0].code, "nullability_tightened")

    def test_relaxed_nullability_requires_review(self):
        before = baseline()
        after = deepcopy(before)
        after["tables"]["orders"]["columns"]["id"]["nullable"] = True
        self.assertEqual(compare(before, after)[0].severity, "review")

    def test_type_change_breaking(self):
        before = baseline()
        after = deepcopy(before)
        after["tables"]["orders"]["columns"]["id"]["type"] = "TEXT"
        self.assertEqual(compare(before, after)[0].code, "column_type_changed")

    def test_default_removal_breaking_for_required_column(self):
        before = baseline()
        before["tables"]["orders"]["columns"]["id"]["default"] = "0"
        after = deepcopy(before)
        after["tables"]["orders"]["columns"]["id"]["default"] = None
        self.assertEqual(compare(before, after)[0].severity, "breaking")

    def test_pk_order_changes_are_breaking(self):
        before = baseline()
        before["tables"]["orders"]["primary_key"] = ["id", "status"]
        after = deepcopy(before)
        after["tables"]["orders"]["primary_key"].reverse()
        self.assertEqual(compare(before, after)[0].code, "primary_key_changed")

    def test_table_removal_and_addition(self):
        before = baseline()
        after = {"format_version": 1, "tables": {"new": deepcopy(before["tables"]["orders"])}}
        self.assertEqual([c.severity for c in compare(before, after)], ["breaking", "additive"])

    def test_generated_change(self):
        before = baseline()
        after = deepcopy(before)
        after["tables"]["orders"]["columns"]["status"]["generated"] = "virtual"
        self.assertEqual(compare(before, after)[0].code, "generation_changed")

    def test_invalid_pk_reference(self):
        contract = baseline()
        contract["tables"]["orders"]["primary_key"] = ["no_such_column"]
        with self.assertRaises(ContractError):
            validate_contract(contract)

    def test_wrong_version(self):
        contract = baseline()
        contract["format_version"] = True
        with self.assertRaises(ContractError):
            validate_contract(contract)

    def test_wrong_nullable_type(self):
        contract = baseline()
        contract["tables"]["orders"]["columns"]["status"]["nullable"] = "false"
        with self.assertRaises(ContractError):
            validate_contract(contract)

    def test_unknown_fields_rejected(self):
        contract = baseline()
        contract["tables"]["orders"]["typo"] = True
        with self.assertRaises(ContractError):
            validate_contract(contract)

    def test_duplicate_json_keys(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.json"
            p.write_text('{"format_version":1,"format_version":1,"tables":{}}')
            with self.assertRaises(ContractError):
                load_contract(p)

    def test_bad_json(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.json"
            p.write_text("{")
            with self.assertRaises(ContractError):
                load_contract(p)


@unittest.skipIf(sqlite3.sqlite_version_info < (3, 37, 0), "SQLite 3.37+ required")
class SnapshotTests(unittest.TestCase):
    def test_snapshot_quoted_name_generated_columns_and_composite_key(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "quoted # ? database.sqlite"
            with sqlite3.connect(p) as c:
                c.execute('CREATE TABLE "weird"" name" (b TEXT NOT NULL, a INTEGER NOT NULL, '
                          'derived INTEGER GENERATED ALWAYS AS (a+1) STORED, '
                          'PRIMARY KEY(a,b)) WITHOUT ROWID')
                c.execute('CREATE VIEW hidden_view AS SELECT * FROM "weird"" name"')
                c.execute('INSERT INTO "weird"" name" (a,b) VALUES (1, "private row value")')
            original = p.read_bytes()
            contract = snapshot_sqlite(p)
            self.assertEqual(set(contract["tables"]), {'weird" name'})
            t = contract["tables"]['weird" name']
            self.assertEqual(t["primary_key"], ["a", "b"])
            self.assertEqual(t["columns"]["derived"]["generated"], "stored")
            self.assertFalse(t["columns"]["b"]["nullable"])
            self.assertNotIn("private row value", json.dumps(contract))
            self.assertEqual(p.read_bytes(), original)

    def test_missing_file_not_created(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "missing.db"
            with self.assertRaises(ContractError):
                snapshot_sqlite(p)
            self.assertFalse(p.exists())

    def test_invalid_file_fails(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "not-a-db"
            p.write_text("not sqlite")
            with self.assertRaises(ContractError):
                snapshot_sqlite(p)

    def test_cli_protects_database_and_hardlink(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "db.sqlite"
            q = Path(d) / "db-hardlink.sqlite"
            with sqlite3.connect(p) as c:
                c.execute("CREATE TABLE orders (id INTEGER)")
            q.hardlink_to(p)
            original = p.read_bytes()
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["snapshot", str(p), "-o", str(p)]), 2)
                self.assertEqual(main(["snapshot", str(p), "-o", str(q)]), 2)
            self.assertEqual(p.read_bytes(), original)


class CLITests(unittest.TestCase):
    def test_json_exit_code_and_none_override(self):
        before = baseline()
        after = deepcopy(before)
        del after["tables"]["orders"]["columns"]["status"]
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "old.json", Path(d) / "new.json"
            a.write_text(json.dumps(before))
            b.write_text(json.dumps(after))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(["diff", str(a), str(b), "--format", "json"]), 1)
            self.assertEqual(json.loads(output.getvalue())["summary"]["breaking"], 1)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(["diff", str(a), str(b), "--fail-on", "none"]), 0)

    def test_review_threshold(self):
        before = baseline()
        after = deepcopy(before)
        after["tables"]["orders"]["columns"]["status"]["default"] = "'open'"
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "old.json", Path(d) / "new.json"
            a.write_text(json.dumps(before))
            b.write_text(json.dumps(after))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(["diff", str(a), str(b)]), 0)
                self.assertEqual(main(["diff", str(a), str(b), "--fail-on", "review"]), 1)

    def test_malformed_manifest_exit_two(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "malformed"
            p.write_text("oops")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["validate", str(p)]), 2)


if __name__ == "__main__":
    unittest.main()
