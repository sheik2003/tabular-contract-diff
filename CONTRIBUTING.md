# Contributing

Thank you for helping make data contract changes easier to inspect.

## Before proposing a change

- Search existing issues and explain the real problem you encountered.
- Include a minimal, synthetic contract or SQLite schema; never submit proprietary data, production schema dumps, secrets, or personal information.
- Discuss changes that affect compatibility classifications or the contract format before implementing them.

## Development

Use Python 3.10+ (SQLite 3.37+ for snapshot tests).

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
```

A pull request should describe the behavior it fixes, include a regression test where appropriate, and document changes to output or policy. Keep changes focused, and disclose AI assistance when required by review policy; submitters should understand and verify their work. Avoid duplicate issues and low-value, automated submissions. No contribution quotas.

Ideas for discussion: composite contracts spanning multiple databases, richer constraint detection, and compatibility rules tailored to consumer patterns. These are proposals, not implemented capabilities.

By contributing, you agree that your contribution may be distributed under the project's MIT license.
