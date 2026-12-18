# Unit kinds: what Xorq 0.5.3 makes of each piece

What the catalog records for each unit in the `conventions` skill, read off `xorq==0.5.3`. An entry
keeps running the Xorq it was built with, so an entry built on an older release can behave
differently; this page describes 0.5.3.

## Contents

- How an entry is classified
- What each verb produces
- How compose binds
- Provenance: what records composed_from
- Params
- Unbound transforms

## How an entry is classified

`ExprKind` has five values: `source`, `expr`, `unbound_expr`, `composed`, `expr_builder`. Detection,
in order:

1. any `UnboundTable` in the graph → `unbound_expr` (exactly one is allowed; a second raises
   `Expected at most one UnboundTable`);
2. else the outermost tag: a catalog tag (`catalog-source`, `catalog-transform`, `catalog-code`) →
   `composed`; a registered builder tag (a fitted pipeline, a custom builder) → `expr_builder`;
3. else a root that is a table, a read, an in-memory table or a cache node → `source`;
4. else `expr`.

Consequences for decomposition:

- A **cache at the root** makes the catalog call the entry a `source`: a script ending in
  `expr = expr.cache(cache)` over two loaded aliases catalogs as `source`.
- A `.cache()` on a tagged builder expression collapses it from `expr_builder` to `source`: cache
  beneath the builder instead.
- A bare `deferred_read_*` with a `.filter()` on top is already an `expr`, which is why a source
  entry carries no filter.

Read the kind with `xorq catalog list --kind` (`<entry-hash>  <kind>`) or
`xorq catalog show <alias> --json` (`expr_metadata.kind`, `composed_from`, `params`, `cache_keys`).

## What each verb produces

| Verb | Input | Output | Kind of the entry |
| --- | --- | --- | --- |
| `xorq uv build --pep723 script.py [-e name]` | a script imported as `__main__`; its `expr` (or `-e`) attribute | a build directory | whatever the expression is |
| `xorq catalog add <build> -a <alias>` | a build directory | an entry named by the build hash, the alias, one commit | unchanged |
| `xorq catalog add-alias <entry> <alias>` | an entry | a second name; re-pointing an existing alias overwrites it | none |
| `xorq catalog compose <src> [<transform>…] [-c CODE] -a <alias>` | first entry = base; later entries = `unbound_expr` transforms; `CODE` runs on `source` after the transforms | builds and catalogs in one step | `composed` |
| `xorq catalog run <src> [<transform>…] [-c CODE] [-p k=v] [--limit N] -o - -f csv` | the same shape | rows on stdout, no entry | none |
| `xorq catalog run-cached … [--cache-type snapshot]` | the same shape | the whole result in a parquet under the cache dir | none |
| `xorq catalog join L R --on k -a <alias>` | two entries | a joined entry with both upstreams embedded | `expr` |
| `xorq catalog union A B … -a <alias>` | two or more entries | a unioned entry | `expr` |

## How compose binds

- The base entry is loaded, wrapped as a remote table on its own backend and tagged
  `catalog-source` with its entry name and alias. `Catalog.load(alias)` returns the same thing in a
  script; `cat.load(alias, con=con)` puts the seam on that connection instead.
- Each later entry must be `unbound_expr`, else
  `transforms[i] (...) has no UnboundTable (kind: source)`. Its input schema must be a subset of the
  current schema with **exact dtype equality** (`int64` vs `float64` is a `Schema mismatch`). Its
  output schema becomes the next step's input.
- Inline `-c` code is one expression over `source`, `xo` and `ibis` (the sandbox in the essentials).
  Compose stamps it as a `catalog-code` tag, so a composed alias reads as a recipe:
  `xorq catalog show <alias> --raw` prints the entry's own `code:` (its last step only; `show` each
  `Composed from` alias for the steps beneath) and `xorq catalog lineage <alias>` shows the tag
  chain.
- A compose naming **more than one entry** (base plus transforms) refuses unless every entry's
  `requirements.txt` is identical. The same `xorq` pin is necessary, not sufficient: a script that
  adds a dependency will not compose with a transform built without it.
- A remote table serializes its whole upstream, so a composed build **embeds a copy** of every
  upstream expression; the catalog reference survives only as metadata. Re-pointing an upstream
  alias changes no entry already composed from it. Re-deriving over changed sources is
  `xorq catalog rebase` (the `ledger` skill).
- `--rename-params entry,old,new` renames a clashing param on one entry of a multi-entry compose.

## Provenance: what records composed_from

`expr_metadata.composed_from` (and "Composed from: N" in `xorq catalog show`) lists the catalog
entries an entry was built from. Measured on 0.5.3:

| Made by | `composed_from` |
| --- | --- |
| `xorq catalog compose` | the base entry, by hash and alias |
| a script that loads each input with `cat.load(alias)` (`Catalog.load`) | every loaded alias |
| a script that loads with `cat.get_catalog_entry(alias, maybe_alias=True).expr` (or `load_expr`) | not the loaded alias: null for a source entry, and for a composed entry the entry *it* was composed from, because its chain is inlined |
| `xorq catalog join` / `xorq catalog union` | not its own inputs: null over sources, and only what a composed input already carried |

When it is null, `xorq catalog lineage <alias>` still shows the reads, but not which aliases they
came from. Prefer `cat.load` in scripts so the entry names its inputs.

## Params

- `xo.param(name, dtype, default=…)`; without a default it is required at run time.
- Bound with `-p name=value` on `catalog run` / `run-cached` (an unknown name fails with
  `Unknown parameter 'x'. Available: …`). `show --json` lists them under `expr_metadata.params`.
- Inline in a compose, `source.filter(source.per_100k >= xo.param('min_per_100k', 'float64',
  default=3.0))` builds, and `catalog run <alias> -p min_per_100k=7` binds it.
- A compose **over** a param'd entry builds and runs on 0.5.3, and `-p` on the downstream entry
  still binds the upstream param. That is the reason to keep params terminal: every reader of the
  base silently depends on its default.
- A cache below a param binds the value first, so it keys one parquet per value.

## Unbound transforms

- `xo.table(schema={...}, name=...)` makes the `UnboundTable`; `expr.unbind()` turns a bound
  expression's tables into unbound ones. An unbound expression cannot execute on its own; it is
  composed with a source (authoring: the `composer` skill).
- `xorq catalog compose <source> <transform> --dry-run` previews the plan and schema without
  cataloging; `xorq catalog run <source> <transform>` executes without cataloging.
- Serve one over Arrow Flight with `xorq catalog serve-unbound <entry>`.
