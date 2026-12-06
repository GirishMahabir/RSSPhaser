# Contributing to RSSPhaser

Thank you for helping. Please read the [Code of Conduct](CODE_OF_CONDUCT.md) first.
Security problems go through private reporting, see [SECURITY.md](SECURITY.md).

The v2 (Django) design is [docs/V2_DESIGN.md](docs/V2_DESIGN.md); decisions are recorded
in [docs/adr/](docs/adr/). v1 (Flask) code in `app/` is in maintenance until v2.0.0.

## Development setup (v2)

Python 3.12 or newer. In a virtual environment:

```bash
pip install --require-hashes -r requirements/dev.txt
DEBUG=1 DB_ENGINE=sqlite python manage.py migrate
DEBUG=1 DB_ENGINE=sqlite python manage.py runserver
```

`DEBUG=1` enables development defaults; SQLite avoids needing a database server.
`migrate` is the only database step; it also creates the cache table used by sign-in rate
limits. The
container stack is `compose.v2.yml` (see the README).

## Tests and lint

```bash
pytest                                   # unit and integration tests
RUN_BROWSER_TESTS=1 pytest -m browser    # browser tests (Playwright)
ruff check .
ruff format --check .
```

Write the test first. CI runs lint, tests on MariaDB and PostgreSQL, browser tests, an
audit and a container smoke test.

## Updating locked dependencies

Dependencies live in `requirements/*.in` and are locked with hashes in the matching
`.txt` files (see [ADR 0006](docs/adr/0006-lock-with-uv-install-with-pip.md)). Edit the
`.in` file, then regenerate with uv:

```bash
uv pip compile --universal --python-version 3.12 --generate-hashes requirements/base.in -o requirements/base.txt
uv pip compile --universal --python-version 3.12 --generate-hashes -c requirements/base.txt requirements/dev.in -o requirements/dev.txt
```

Commit the `.in` and `.txt` files together.

## Definition of done

From [docs/V2_DESIGN.md](docs/V2_DESIGN.md) section 9, every milestone (and a good bar
for every change): tests and CI green; documentation and CHANGELOG updated; security
review of the change; accessibility check for interface changes.

## Finding something to work on

Issues labelled **good first issue** are suitable for newcomers. Ask in the issue
before starting larger work. Use the issue and pull request templates.
