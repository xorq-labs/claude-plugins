---
name: conventions
description: Decides how a data task breaks into Xorq catalog units before anything is built. Covers which piece is a source entry, a compose over one alias, an unbound transform or a build script; how entries layer (source, conformed, metric, answer); one concept per entry; where caches and params go; how aliases are named and when an existing one is reused; and how to verify a stated figure. Use when a question needs more than one query, before writing a second build script, when choosing between compose, join and a script, when deciding where a cache belongs, when naming an alias, or when a pipeline is turning into one monolithic script.
---

# Conventions: decomposing work into catalog entries

The unit of work is a **catalog entry with an alias**. A question is answered by a short chain of
them, each re-runnable by name, each one concept. This skill decides **what the units are**; the
mechanics live in `composer`, `ingest`, `ml`, `builder`, `diagnose`,
`catalog-explore` and `ledger`.

**Required step for a task of more than one entry (a model task counts: source, model, metrics):
before the first compose, script or build, write the decomposition table** in your reply or plan,
one row per entry:

`# | Layer | Alias | Unit | Reads | Command | Cache / params`

The template and column rules are in
[reference/decomposition-table.md](reference/decomposition-table.md). Check the table against the
rules below and the checklist at the end, then build the rows, sources first.

## Rules

1. **One concept per entry**, nameable in one clause (a source, a conformed join, a metric at a
   grain, a ranking, a gap).
2. **Reuse before you derive.** `xorq catalog list-aliases`, then read a candidate's recipe
   (`xorq catalog show <alias>`, and its compose code with `--raw`, which holds only the entry's own
   last step: walk `Composed from` upward for the rest). One whose filters, joins and
   measure match this question is reused by name.
3. **Compose before you script.** One base alias plus an expression is `xorq catalog compose`; a
   script only when compose cannot say it (below).
4. **Keep results explicitly.** `xorq catalog run … -o - -f csv` catalogs nothing; a figure you
   state lives in an entry you composed and named. Remove scratch aliases you made this session
   (`remove-alias`) before calling it done; entries stay (the `ledger` skill).
5. **Cache after the expensive work; a `xo.param` only on a terminal entry** nothing composes over.
6. **A metric stays raw**: counts, sums, unrounded rates. Rounding, ×100 and `*_pct` columns belong
   to the answer or the prose.

## The four units

| Unit | What it is | `kind` | Made with | Its own entry when… |
| --- | --- | --- | --- | --- |
| **Source entry** | a bare read of one dataset (file, URL, warehouse table); no filter, no cache | `source` | `ingest`: script → `xorq uv build` → `xorq catalog add -a source-<dataset>` | the dataset is not yet an alias (check first) |
| **Derived expression** | one alias, one expression over it: filter, aggregate, window, metric | `composed` | `xorq catalog compose <alias> -c "source…" -a <alias>` | a second question reads it, or a figure is stated from it |
| **Unbound transform** | a template over `xo.table(schema)`: one shape applied to several sources | `unbound_expr` | script → build → add; then `xorq catalog compose <source> <transform> -a …` | the same logic runs over two or more sources, or is served |
| **Build-script entry** | joins two or more aliases with real logic, or needs a dependency, a UDF, a model or a builder | `expr` / `expr_builder` | PEP 723 script → `xorq uv build` → `xorq catalog add` | compose cannot express it (below) |

A **look** (`xorq catalog run <alias> -c '<expr over source>' -o - -f csv --limit N`) is not a unit:
it prints rows and catalogs nothing. Keep a result only by composing it. What each verb produces and
how compose binds: [reference/unit-kinds.md](reference/unit-kinds.md).

## Layers: source → conformed → metric → answer

Each entry sits in one layer and reads only the layer beneath it.

| Layer | May | Must not | Cache | Example |
| --- | --- | --- | --- | --- |
| **Source** | one read, as published | filter, rename, cache, join | none | `source-farmers-markets` |
| **Conformed** | normalize the join key on both sides, prove the join, cast, rename to one vocabulary | aggregate, rank, pick an answer | the local crossing; an expensive join read again | `markets-population-by-state` |
| **Metric** | the measure at a stated grain, raw: counts, sums, unrounded rate, share, density | filter to the question's subjects; round, ×100, add `*_pct` | `run-cached` once when several readers share it | `markets-per-100k-by-state` |
| **Answer** | rank, filter to the subjects, difference, top-N; round or scale for display; the window as a literal named in the alias | re-derive the metric, join a new source, carry a `xo.param` | rarely | `rank-gap-maryland-california-per-100k` |

A metric is derived once and every answer reads it: two answers that each recompute `per_100k`
disagree the day one changes. A join between two sources is a conformed entry, never an answer. Place an expression by asking "what
reads this next?" Nothing: answer layer. An answer and a chart: metric.

A compose **embeds a copy** of its base's expression as of compose time, so re-pointing an upstream
alias changes nothing downstream: re-compose the chain top-down (cheap when every layer is one
compose string). A source whose schema drifted, or that must be swapped, is the `ledger` skill
(`xorq catalog check-sources`, `xorq catalog rebase`); a live source (a database table or URL) with new rows is a cache to refresh
([reference/caching.md](reference/caching.md)).

## Granularity: one concept per entry

Split when a second reader would want the intermediate; merge when nothing would ever read the seam.

- **Two readers.** An intermediate earns an alias when two things read it: two answers, an answer
  and a chart, this task and the next. One reader → fold it into the consumer's compose.
- **One clause.** If naming it needs "and" ("joined to population and ranked and filtered to MD/CA"),
  it is three entries.
- **Hard to get right.** A conformed key, a cardinality-proven join, an ordered window or a
  multi-step derivation stays its own entry even with one reader: re-deriving it is where the next
  error comes from.
- **Chain length.** Three to five entries per answer. Ten for one figure is scratch that should have
  been looks; one script for everything is the monolith.
- **Grain changes are boundaries.** Row level → entity level → ranking: at most one entry per grain
  change.
- **A loop of copies.** A loop that builds one computation per column or per fold and unions the
  parts is one long-format expression (columns) or one entry per repeat (folds); prep two scripts
  repeat is an entry both load ([reference/heavy-entries.md](reference/heavy-entries.md)).
- **Never fork a source.** A filtered copy of `source-x` is a derived expression named for its
  filter, not a second source.

### Heavy expressions

An entry is heavy when it carries more than one concept's worth of expression: the entry
runs to megabytes, `catalog lineage` runs to hundreds of nodes, or one change forces a rebuild of work that
didn't change. Break it up, cheapest fix first:

1. **Load catalog inputs with `cat.load(alias)`, never `get_catalog_entry(...).expr`.** `cat.load`
   stops the entry at the input's alias; `.expr` inlines the input's whole chain (measured: 2.75 MB
   and 3,761 lineage nodes vs 0.049 MB and 70 for the same entry).
2. **A long chain splits at its layer boundaries.** A script that reads, joins, aggregates and ranks
   is a source, a conformed join, a metric and an answer: one entry each, every later one a compose
   over the previous alias. Each piece then rebuilds, caches and drifts on its own.
3. **Repeated work becomes one entry it's loaded from**, and a loop of copies becomes one long-format
   expression or one entry per repeat (above).

Then check that the split returns the same rows as the monolith. Measurements and recipes:
[reference/heavy-entries.md](reference/heavy-entries.md).

## Compose, join, union or a script

Compose is the default. `xorq catalog compose` takes **one** base entry (optionally followed by
unbound transform entries) and one expression over `source`, and builds and catalogs it in one step.
Chain composes (metric over conformed, answer over metric) rather than one long expression. The
`-c` sandbox rules are in the essentials; Python conditionals are not allowed either, and inside an
`aggregate` after a `filter` refer to the filtered table as `xo._`, not `source`.

| Need | Use |
| --- | --- |
| filter, mutate, aggregate, window over one alias | `xorq catalog compose <alias> -c "…" -a <alias>` |
| a plain equi-join of two entries whose keys already match | `xorq catalog join LEFT RIGHT --on <cols>` (or `--left-on` / `--right-on`, `--how`) `-a <alias>` |
| stack entries with the same schema | `xorq catalog union A B … -a <alias>` (`--distinct` to dedupe) |
| a key to normalize, a join to prove, two sources whose lineage must name both aliases | a build script loading both with `cat.load` ([reference/build-scripts.md](reference/build-scripts.md)) |
| a dependency, a UDF, a model, a builder | a PEP 723 script (`ml`, `builder`) |
| one shape over several sources | an unbound transform (`composer`) |

`catalog join` and `catalog union` embed both upstreams but record no `composed_from` of their own
(only what a composed input already carried); a script
that uses `cat.load` records both aliases there. A `xo.param` is not a reason for a script: compose
code may declare one inline. A script costs minutes, so it should produce a reusable conformed or
metric entry, never a one-off answer, and it loads aliases instead of re-implementing them.

**An unbound transform** earns its own entry only when the same logic applies to two or more
sources sharing the columns, when it is served (`xorq catalog serve-unbound`), or when it is the
reviewable definition of a metric whose sources will be re-pointed. Otherwise write the compose:
the unbound form costs a full inlined schema, a contract that breaks on a column rename, and two
catalog writes. No `.cache()` inside a transform.

## Cache boundaries and params

Both change the entry's identity: moving a `.cache()` one op or adding a param gives a new hash.
Choose them when the alias is created and say so; never rewrite a source alias to add one.

- **Source: no cache.** A cache there snapshots the dataset into the entry.
- **Conformed: the crossing.** In a script, a local file-backed alias crosses into the local engine
  right after the load with one shared `ParquetSnapshotCache.from_kwargs(source=con)`; a warehouse
  alias keeps `cat.load(alias, con=con)` and is cached at the rollup, never raw.
- **Metric: one shared parquet** when several answers or charts read it: one
  `xorq catalog run-cached <alias>`.
- **Answer: rarely.**

Where, which class and what is already cached: [reference/caching.md](reference/caching.md).

**Params** (`xo.param(name, dtype, default=…)`, bound with `-p name=value` on `catalog run` /
`run-cached`) belong only on a **terminal** entry: a reusable report shape that nothing composes over.
It is a fifth row type above the answers, layer `report` in the table, and most tasks have none.
On Xorq 0.5.3 a compose over a param'd entry builds and the param still binds downstream, but every
reader then depends on a value nobody named. So: no param on a metric or answer entry; the window is
a literal in the compose, named in the alias (`open-accounts-2026-06`); two windows are two aliases.
Never a param in a source. A cache below a param keys one parquet per bound value.

## Naming

An alias says what the entry answers, measure + subjects + basis, lowercase with dashes, never what
it was made from or when.

- `rank-gap-maryland-california-per-100k`, `markets-per-100k-by-state`, `open-accounts-2026-06`:
  names a chart title could use as is.
- **Prefixes carry the layer:** `source-<dataset>` for a bare read; `explore-<subject>-<cut>` for
  exploration you mean to keep.
- **Forbidden:** `result`, `final`, `output`, `tmp`, `test`, `v2`, a dataset-named derived entry
  (`penguins-v2` for predictions). Kind matches name: no `source-*` alias on a `composed` or `expr`
  entry.
- **Entry vs alias.** The entry name is the build hash, immutable; the alias is movable.
  `xorq catalog add-alias <entry> <alias>` attaches a second name. Re-adding a build under a name
  another entry holds re-points it: say so, or pick a new name.
- **Before reusing a name you did not make this turn,** read its recipe (`xorq catalog show <alias>
  --raw`, whose `code:` line is only its own last step; `show` each `Composed from` alias in turn
  for the steps beneath): filters, joins and measure must match this question.
- **The definition travels with the entry**: the alias plus the expression itself (named columns,
  filters, literal window). Entries take no description; never keep a definition only in a markdown
  file.

## Verifying a stated figure

Every number you state comes from a cell of a named entry. Reading a row off an entry's own output
(which state is highest in a metric that holds every state) counts; a number computed anywhere else
does not. In the reply, name the alias **and** the
entry hash it resolved to (`xorq catalog list-aliases`, `xorq catalog show <alias>`), then re-run
that entry and read the figure off its output:

```bash
xorq catalog show rank-gap-maryland-california-per-100k          # Name: <entry hash>
xorq catalog run rank-gap-maryland-california-per-100k -o - -f csv
```

If the printed cell differs from the figure you wrote, the reply is wrong, not the entry. A figure
that needs a second number typed in by hand (a population, a total) is not verified: join the
dataset that holds it.

## Anti-patterns

| Tempting | Why it fails | Instead |
| --- | --- | --- |
| One script: read both files, join, rank, pick the subjects | nothing reusable; the next question rebuilds it all | source → conformed → metric → answer |
| `rate_pct=(rate * 100).round(2)` in a metric | a second, rounded copy every reader inherits | raw rate in the metric; display in the answer |
| Re-deriving a metric an alias already emits | two definitions drift | reuse by name after reading its recipe |
| Keeping every exploratory read as an entry | look-alikes; a later task answers from a stale one | `catalog run` for looks; compose only what is cited |
| `result`, `final`, `<dataset>-v2` | says nothing; collides with the next `result` | measure + subjects + basis |
| `xo.row_number()` with no `order_by` | no stated order is not a ranking | `xo.row_number().over(order_by=xo.desc(…)) + 1` |
| A param on an entry others compose over | readers silently depend on its default | a literal named in the alias |
| `compose` with two source entries | the second entry is not a transform | `catalog join`, or a script |
| A second value typed in (`xo.literal(341784857)`) | provenance is false | join the second source |
| `.cache()` on a raw warehouse table, or bare | pulls the table local, or writes a table into the database | cache the rollup, with a class |
| A metric looped over columns, parts unioned | thousands of nodes; one change rebuilds all | `pivot_longer`, one expression |
| K folds fitted in one entry | no fold re-runs alone | one entry per fold, a union entry |
| Two `cat.load` inputs joined with no shared crossing cache | builds, then `Multiple backends found` at run | one `con`, one shared cache |
| An unbound transform for a one-source question | a schema contract for one reader | a plain compose |
| Building before listing aliases | re-ingests a dataset under a synonym | list first; `add-alias` when the entry exists |

Evidence and fixes in full: [reference/anti-patterns.md](reference/anti-patterns.md).

## Worked example: markets per 100k, Maryland vs California

"Which state has the most farmers markets per resident, and how far apart are Maryland and
California?" is two sources, one conformed table, one metric, one answer.

| # | Layer | Alias | Unit | Reads | Command | Cache / params |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | source | `source-farmers-markets` | source entry | the file | `uv build` → `catalog add` | none |
| 2 | source | `source-census-pop` | source entry | the file | same | none |
| 3 | conformed | `markets-population-by-state` | script: both aliases on one `con`, key normalized both sides, join proven | 1, 2 | `uv build` → `catalog add` | crossing cache per load |
| 4 | metric | `markets-per-100k-by-state` | compose: `per_100k` | 3 | `catalog compose` | `run-cached` once |
| 5 | answer | `rank-gap-maryland-california-per-100k` | compose: ordered rank, filter, gap | 4 | `catalog compose` | none |

Row 3 is the hard-to-get-right step (the key) that a density, a share and a chart all read; row 4 is
the metric every later question reuses; row 5 is this question's only one-reader entry. Scripts,
commands and output: [reference/worked-example.md](reference/worked-example.md).

## Decomposition checklist

- [ ] Aliases listed; every dataset is an existing alias (its recipe read) or a `source-*` row.
- [ ] Every row is one concept, in one layer, reading only lower layers.
- [ ] Every metric appears once, raw; answers read it, never recompute it.
- [ ] No row loops copies of one computation; script inputs are `cat.load`, so `composed_from`
      names them.
- [ ] Each row names its command: compose unless a script is needed; unbound only when it earns it.
- [ ] Cache boundaries and params placed as above and stated in the row.
- [ ] Every alias would make sense as a chart title.
- [ ] What the data cannot settle (population basis, year, tie rule) is asked before the metric row.
- [ ] Every figure the reply states is a cell of an answer row, named by alias and entry hash.

## Reference

- [reference/decomposition-table.md](reference/decomposition-table.md): the template and how to fill it.
- [reference/unit-kinds.md](reference/unit-kinds.md): kinds, what each verb produces, how compose binds, params.
- [reference/worked-example.md](reference/worked-example.md): the example end to end.
- [reference/anti-patterns.md](reference/anti-patterns.md): each anti-pattern with its fix.
- [reference/heavy-entries.md](reference/heavy-entries.md): splitting by shared prep, column and fold.
- [reference/build-scripts.md](reference/build-scripts.md): what a build runs and which loader each alias takes.
- [reference/caching.md](reference/caching.md): where a cache goes and which class.
- Shared CLI depth: [reference.md](../_shared/reference.md).
