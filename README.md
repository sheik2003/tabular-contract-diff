# Tabular Contract Diff

A small, dependency-free Python CLI that catches potentially incompatible tabular schema changes before they reach downstream applications, analytics jobs, or ingestion pipelines.

Store a versioned JSON contract alongside your code. Compare a proposed contract against the baseline in tests or CI. This tool reports differences; it does not execute migrations or modify databases.

**Status:** experimental v0.1.0; initial implementation was prepared with AI assistance and needs independent review and real-world validation; not yet published to a package registry. It only models a limited subset of schema metadata. It is not a replacement for migration testing.

## Quick start

Python 3.10+ is required. SQLite snapshots also require SQLite 3.37+ (check with `python -c 'import sqlite3; print(sqlite3.sqlite_version)'`).

```sh
python -m pip install .
tabular-contract validate examples/baseline.json
tabular-contract diff examples/baseline.json examples/proposed.json
```

Example output (exit code 1):

```text
BREAKING 'orders'.'status': Column now declares NOT NULL.
ADDITIVE 'orders'.'notes': New nullable column.
1 breaking, 0 review, 1 additive.
```

Use `--format json` for machine-readable output or `--fail-on review` to fail on changes requiring review as well as breaking changes. `--fail-on none` reports without failing on schema differences.

## Snapshot a SQLite database

```sh
tabular-contract snapshot old.sqlite -o baseline.json
tabular-contract snapshot proposed.sqlite -o candidate.json
tabular-contract diff baseline.json candidate.json --format json
```

Snapshots open an existing SQLite file in read-only mode and query schema metadata, not table rows. Ordinary tables and generated-column modes are included; views, virtual tables, shadow tables, and internal SQLite tables are excluded. The output includes declared default expressions, which may contain sensitive literals. Inspect files before sharing or committing them publicly.

## Contract format (v1)

A contract is a JSON object containing `format_version: 1` and `tables`. Each table has `columns` (a map keyed by column name) and an ordered `primary_key` array. Each column has exactly four properties:

| Field | Type | Meaning |
| --- | --- | --- |
| type | string | Declared type, normalized to uppercase and single whitespace; an empty declaration is permitted |
| nullable | boolean | Whether an explicit NOT NULL declaration is absent |
| default | string or null | Declared default SQL expression, not evaluated |
| generated | "none", "virtual", or "stored" | Generated-column storage mode |

Names are case-sensitive as contract identities. Duplicate keys, unknown fields, invalid primary keys and malformed manifests are rejected. Schema snapshots are deterministic; a contract may also be exported from another system if it conforms to this format.

## Compatibility policy

- **Breaking:** table/column removal, type declaration change, primary key changes, generation mode changes, tightened nullability, a required new field without a default, or removal of the default from an otherwise required non-generated field.
- **Review:** new generated fields, required fields with a default, relaxed nullability, and other default changes.
- **Additive:** new tables and new nullable, non-generated fields.

This is a conservative, rule-based policy for reviewing declared interfaces, not proof of compatibility. Even additive changes can break a consumer using positional columns or `SELECT *`. Renames appear as additions plus removals.

Exit codes: 0 = valid/no changes above the chosen threshold; 1 = differences at or above threshold; 2 = invalid arguments, input, snapshot, or I/O.

## Limits

The tool does not compare actual values, evaluate defaults or generated expressions, compute type coercion rules, infer renamed fields, compare foreign keys/indexes/triggers/checks/collations, or detect all SQLite semantic changes. The nullable field reflects SQLite's reported NOT NULL flag: primary keys can have additional database-specific behavior, so examine primary key metadata separately. No data migration or automatic remediation is performed. A passing check means only that no modeled change exceeded the supplied threshold.

## Development

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
PYTHONPATH=src python -m tabular_contract_diff diff examples/baseline.json examples/proposed.json
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for instructions on reporting reproducible issues and proposing improvements. This project welcomes genuine feedback from people working on data contracts, schema migrations, or pipeline reliability.

MIT licensed; see [LICENSE](LICENSE).
