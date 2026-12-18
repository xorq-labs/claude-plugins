---
name: ingest
description: Originates new Source entries in a Xorq catalog from raw data, such as local or remote CSV and Parquet files, or tables in DuckDB, SQLite or Postgres, by building a PEP 723 script and adding it. Use when data isn't catalogued anywhere yet, when the user points at a file, URL or database table to bring into a catalog, or when a project needs its first entries; for data already in a catalog use composer.
---

# Ingest — Originate a Source from Raw Data (build)

Mint versioned **`Source`** catalog entries from raw data — a local file (`.csv`, `.parquet`) or a
table in a backend (DuckDB, SQLite, Postgres). Each entry is a content-addressed build artifact: a
reproducible pointer downstream work can compose, run, and build on. (If the data is already catalogued
elsewhere, *acquire* that entry instead of rebuilding — that's xorq's own catalog machinery, not this
skill.)

The flow is **BUILD-ADD** with a one-line ingest expression bound to `expr`; only that expression
and the script's `dependencies` change per source. Use `--builds-dir builds_source` so ingest builds
can't collide; the entry's kind is `source`. **Name the source after the dataset** (`source-<dataset>`
or the dataset's own name) and list aliases first: if it's already there, reuse it.
(Heavier expression construction: the lightest-tool ladder in [reference.md](../_shared/reference.md).)


## Source templates — bind `expr`, then BUILD-ADD

```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["xorq"]      # "xorq[duckdb]" / "xorq[sqlite]" / "xorq[postgres]" for a database
# ///
import xorq.api as xo
expr = xo.deferred_read_csv("/abs/data.csv")
```

**What travels with the entry:** a local file is **copied into the build** (`reads/`) and a DuckDB
table is **materialized** (`database_tables/`), so the entry runs anywhere and later edits to the
original don't reach it (refresh with the `ledger` skill's `rebase --swap`). SQLite and Postgres tables stay
**live**: each run reads the table as it is, and `check-sources` can detect drift. Use absolute
paths anyway; a relative one resolves against wherever the build runs. The backend extra must be in the script's `dependencies`
(and installed wherever you run `xorq` against it), else `xo.duckdb` / `xo.sqlite` / `xo.postgres`
raise `ModuleNotFoundError`.

| Source | `expr = …` (in a build script) | Note |
|---|---|---|
| CSV / Parquet | `xo.deferred_read_csv("/abs/data.csv")` / `xo.deferred_read_parquet("/abs/data.parquet")` | bundled into the build (`reads/`) |
| SQLite | `xo.sqlite.connect("/abs/app.db").table("<t>")` | live; connection embedded as a profile |
| DuckDB | `xo.duckdb.connect("/abs/wh.duckdb").table("<t>")` | materialized to `database_tables/*.parquet` |
| Postgres | a `Profile` with `${VAR}` refs (below) | refs recorded, not secrets — safe to commit |

**Postgres** — build the connection from a `Profile` whose secrets are **`${VAR}` references**, never
literals. The build records the references; values resolve from the environment at build and at every
`run`:

```python
import xorq.api as xo
from xorq.vendor.ibis.backends.profiles import Profile
profile = Profile(con_name="postgres", kwargs_tuple=(
    ("host", "${POSTGRES_HOST}"), ("port", 5432), ("database", "${POSTGRES_DB}"),
    ("user", "${POSTGRES_USER}"), ("password", "${POSTGRES_PASSWORD}"),
))
expr = profile.get_con().table("<table_name>")   # ${...} resolved here, from the environment
```

> **Never** pass a literal password to a `Profile` / `connect(...)` for an entry you catalog — it would
> be written into the build's `profiles.yaml`. Set the referenced vars before building/running.

## Verify

Run **VERIFY** (essentials). Expect kind **`source`**. Two ways to preview rows:

```bash
xorq catalog run <alias> -o - -f csv --limit 5                   # in the entry's own environment
xorq catalog run <alias> --use-this-venv -o - -f csv --limit 5   # faster, in the current env
xorq run "$(cat bp.txt)" -o - -f csv --limit 5                   # the build dir, current env
```

Expect rows, not just a header: an unreadable input can come back as an empty result with exit 0.

## Several sources

One `source` entry per file/table — run BUILD-ADD once per source, **one `catalog add` at a time**.

## Pitfalls (ingest-specific; shared ones are in the essentials)

- **Missing driver** → install the `xorq[<backend>]` extra (above).
- **Plain `xorq build` + `catalog add` outside a project** → *neither requirements.txt nor uv.lock
  found*; use `xorq uv build --pep723` (essentials).
- **Relative paths** resolve against the build's working directory; use absolute paths. The hash
  follows a local file's content, not its path: the same bytes from another path are the same entry
  (`catalog add` says *already exists*; move the alias with `add-alias`, the `ledger` skill).
- **A remote CSV (https URL)** reads with `deferred_read_csv("<url>")`, stays remote (not bundled) and is probed by
  `check-sources`.
- **Postgres secrets** → `${VAR}` references in the `Profile`, never literal passwords.

## Arguments

`$ARGUMENTS`: the data path(s) or DB table(s) to ingest, and/or the target catalog (`-p` / `-n`).
