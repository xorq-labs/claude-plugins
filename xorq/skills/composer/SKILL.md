---
name: composer
description: Composes new Xorq catalog entries from entries already in the catalog. Applies an inline expression and/or reusable unbound transform entries to a source entry (kind composed), and joins or unions entries (kind expr), building and cataloguing the result in one command. Use when the inputs already live in a catalog and the user wants a filtered, aggregated, transformed, joined or stacked version of them; for raw files or tables use ingest, for models use ml, for refreshing an entry after its source changed use ledger.
---

# Composer — Compose a New Entry from Catalogued Expressions

Take a **source** entry and shape it — with an inline expression, reusable **transform** entries, or
both — into a new content-addressed **`composed`** entry. One command **builds and catalogs** (no
separate `catalog add`):

```bash
xorq catalog compose <source> [<transform> …] [-c "<inline expr>"] -a <alias>
```

- **First entry = the source** — the base (any data-yielding kind: `source` / `composed` / `expr`).
- **Remaining entries = transforms**, applied in order; each must be an **`unbound_expr`** entry (B).
- **`-c` / `--code`** = an inline xorq expression over the variable `source`. Transforms and `--code`
  combine; **code runs last**. The result is always a new `composed` entry; `-a` adds an alias.


## A. Inline code — ad-hoc, most general

```bash
xorq catalog compose <source> \
  -c "source.filter(source.<col> > <n>).select('<col>', '<other_col>')" -a <alias>
```

Reference columns as `source.<col>` or `source['<col>']`; chain xorq ops freely. The `-c` namespace is
sandboxed (see essentials) — for anything heavier than an expression chain, make a transform (B).

## B. Reusable transform entries — versioned, schema-checked

A transform is an expression over an **unbound** table (schema only, no data), so it reapplies to any
compatible source. Built over `xo.table(...)`, it catalogs as **`unbound_expr`** (input = `schema_in`,
output = `schema_out`):

```python
# transform.py — data-agnostic; binds to a source at compose time
import xorq.api as xo
t = xo.table({"value": "float64", "label": "string"}, name="t")   # unbound: schema only
expr = t.filter(t.value > 0).group_by("label").agg(total=t.value.sum())
```

BUILD-ADD it (`-a <name>` → kind `unbound_expr`), then apply it (chain several by listing more entries):

```bash
xorq catalog compose <source> <transform> -a <alias>
```

**Schema rule:** the source's columns must be a **superset** of the transform's `schema_in` (matched by
name + type); chained transforms validate left-to-right and a mismatch lists the offending columns.

## C. Join or union entries

`compose` is single-input (its `-c` sees only `source`). Two entries combine with their own commands,
which build and catalog in one step (kind **`expr`**), composing the entries' wheels:

```bash
xorq catalog join <left> <right> --on <col> [--how left] -a <alias>      # same-named key
xorq catalog join <left> <right> --left-on a --right-on b -a <alias>    # different names
xorq catalog union <entry> <entry> [<entry> …] [--distinct] -a <alias>  # identical schemas
```

Both refuse entries whose `requirements.txt` differ (*requirements.txt differs across entries*), such
as a CSV ingested with `"xorq"` and a DuckDB table with `"xorq[duckdb]"`; the essentials' pitfall
says how to avoid it.

`--how` is `inner` (default), `left`, `right`, `outer`, `semi`, `anti` or `cross`; `--lname` /
`--rname` rename clashing non-key columns. Shape the result further with `compose <alias> -c …`.
Inputs on the same backend profile are rebound to one backend by default (`--no-rebind-backends`
turns it off); more than a join (a UDF, a third
input, a dependency) is a build script that loads each entry with `cat.load("<alias>")`
([conventions build scripts](../conventions/reference/build-scripts.md)).

## Verify

Run **VERIFY** (essentials). Expect kind **`composed`** (A, B), where `catalog show <alias>` reports
"Composed from: N", or **`expr`** (C). Join and union don't record their own inputs in "Composed
from" (only what a composed input already carried);
`catalog lineage <alias>` draws what they read.
`--dry-run` previews the plan + result schema without building; `compose` otherwise always catalogs
(to execute without an entry, use `xorq catalog run`).

## Pitfalls (composer-specific; shared ones are in the essentials)

- **Transforms must be `unbound_expr`** (built over `xo.table(schema=…)`, not real data). A
  `source` or `composed` entry passed as a transform is refused (*has no UnboundTable*). The one
  exception: the base entry repeated as its own transform is accepted and does nothing.
- **After `.cache()` or a `filter` in `-c`, use `xo._.<col>`**, not `source.<col>` (*belong to another
  relation*).
- **Always catalogs** — no build-only mode; use `--dry-run` to preview or `catalog run` to just execute.
- **`--rename-params entry,old,new`** resolves an unbound-parameter name clash on a specific entry
  (repeatable); only needed when chained transforms collide on a param name.

## Arguments

`$ARGUMENTS`: the source entry plus any transform entries / inline expression, and/or the target
catalog (`-p` / `-n`).
