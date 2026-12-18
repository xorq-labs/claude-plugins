# Anti-patterns, with what each costs

Each row of the `conventions` anti-pattern table in full: what was seen, why it fails, and the
decomposition that fixes it. Mechanics of each fix live in the skill named.

## Contents

- Monolith: one script does everything
- A presentation column in a metric
- Re-deriving what an alias already emits
- Scratch kept as entries
- Generic names
- An unordered window function
- A xo.param where something composes over it
- Compose with two source entries
- A join on an unnormalized key
- A second value typed in
- Cache in the wrong place
- Two connections in one script
- A metric looped over every column
- K folds fitted in one entry
- Unbound for a one-reader transform
- Building before listing

## Monolith: one script does everything

**Seen:** repeat runs of the farmers-market question each wrote one script that read both files,
joined, computed the density, ranked and filtered to the two states. The next question (a different
pair of states, a chart, a national total) rebuilt the whole thing, and every bug (an inverted rank,
a dropped "District Of Columbia" row) was rediscovered inside a new script.

**Fix:** source → conformed → metric → answer ([worked-example.md](worked-example.md)). The conformed
and metric entries are built once; a new question is one compose over the metric.

## A presentation column in a metric

**Seen:** a reusable metric `monthly-delinquency-rate-by-product` composed with `delinquency_rate`
and, beside it, `delinquency_rate_pct=(xo._.delinquency_rate * 100).round(2)`.

**Why it fails:** the metric now holds two copies of one measure, one rounded. Every later answer
and chart inherits a display choice made for one reply, and a rank or difference taken off the
rounded copy is not the rank or difference of the measure.

**Fix:** a metric carries raw measures only: counts, sums, unrounded rates and shares. Rounding, ×100,
`*_pct` columns and display formatting belong in the answer compose or the prose.

## Re-deriving what an alias already emits

**Seen:** a `per_100k` recomputed in an answer compose from the raw counts while
`markets-per-100k-by-state` already emitted it.

**Why it fails:** two definitions of one number drift the day one changes, and nobody can say which
is "the" figure.

**Fix:** `xorq catalog list-aliases`, read the candidate's recipe (`xorq catalog show <alias> --raw`),
reuse by name.

## Scratch kept as entries

**Seen:** every exploratory read committed as an entry, so the catalog filled with look-alikes, and a
later task answered Maryland vs California from an earlier task's `gap` entry whose filter picked
California and Vermont.

**Fix:** `xorq catalog run <alias> -c '…' -o - -f csv --limit N` for looks; it catalogs nothing.
Compose only what the reply cites, under a descriptive name. Remove scratch aliases you made
(`xorq catalog remove-alias`) before reporting done; entries stay (the `ledger` skill).

## Generic names

**Seen:** `result`, `final`, `output`, `<dataset>-v2`, `gap`, `total`, `rank`. None says what it
answers, and a later task reads the wrong one (above).

**Fix:** measure + subjects + basis: `rank-gap-maryland-california-per-100k`,
`markets-per-100k-by-state`, `open-accounts-2026-06`. A name a chart title could use.

## An unordered window function

**Seen:** `mutate(place=xo.row_number() + 1)`. Older Xorq releases built and ran such an entry once,
then failed every reload with `Unable to infer datatype of value bind(_) … Deferred`, an error that
reads like an `xo._` misuse and gets misdiagnosed. An entry built on such a release keeps running
it and keeps failing.

**Fix:** always give the window its order:
`xo.row_number().over(order_by=xo.desc("per_100k")) + 1`. A ranking without a stated order is not a
ranking anyway.

## A xo.param where something composes over it

**Seen:** a param on a metric entry that answers were composed over. On older releases the compose
failed (`No translation rule for NamedScalarParameter`); on 0.5.3 it builds, runs, and every
downstream entry silently uses the default unless a caller passes `-p`.

**Fix:** no `xo.param` on a metric or answer entry. The window is a literal in the compose, named in
the alias (`open-accounts-2026-06`). A defaulted param only on a terminal report entry run with `-p`
that nothing composes over.

## Compose with two source entries

**Seen:** `xorq catalog compose source-a source-b -c …` to join them: `transforms[0] ('source-b') has
no UnboundTable (kind: source)`. The first entry is the base; every later entry must be an
`unbound_expr` transform.

**Fix:** `xorq catalog join a b --on key -a <alias>` for a plain equi-join, or a PEP 723 script
loading both aliases on one connection ([build-scripts.md](build-scripts.md)).

## A join on an unnormalized key

**Seen:** `xorq catalog join source-farmers-markets source-census-pop --left-on state_name --right-on
NAME` returned 4 rows of 6 with no error: the census file spelled `MARYLAND ` and `california`.

**Fix:** a conformed script that normalizes the key on both sides, then a row-count proof (rows
before equal rows after). `catalog join` is for keys that already match.

## A second value typed in

**Seen:** `mutate(pop=xo.literal(341784857))` for a per-capita. The figure checks out against the
entry, and the entry's lineage shows one source, so the provenance reads as legitimate when it is not.

**Fix:** join the second dataset in from its alias.

## Cache in the wrong place

**Seen:** `.cache()` on a raw warehouse table (pulled the whole table local); `.cache()` on a tagged
builder expression (the cache at the root catalogs the entry as kind `source`, not `expr_builder`); a bare `.cache()`
with no class (an in-process table nothing reuses, or on a database source a `xorq_cache-*` table
written into that database).

**Fix:** cache beneath a builder, never on it; always pass a cache object such
as `ParquetSnapshotCache.from_kwargs(...)`; a local source crosses with `source=con` right after the
load ([caching.md](caching.md)).

## Two connections in one script

**Seen:** two `cat.load` inputs joined with no shared crossing cache, or each load opening its own
warehouse connection: the entry builds and adds, then fails at run with `Multiple backends found
for this expression`, and a graph that builds but cannot be
rebuilt after reload.

**Fix:** one `con`, one shared crossing cache for every local alias, one shared connection cache for
warehouse aliases ([build-scripts.md](build-scripts.md)).

## A metric looped over every column

**Seen:** single-feature AUC built per column in a Python loop and unioned in a balanced tree: 34
cached parts, 2,685 lineage nodes, a 1.02 MB metadata sidecar.

**Fix:** `pivot_longer` to `(feature, value)` and one expression grouped by the feature, every window
partitioned by it: 284 nodes, 0.10 MB, the same AUCs ([heavy-entries.md](heavy-entries.md)).

## K folds fitted in one entry

**Seen:** a 5-fold out-of-fold model as one entry: 21 SQL queries, and any change re-fit all five.

**Fix:** one entry per fold and a union entry that loads them with `cat.load`
([heavy-entries.md](heavy-entries.md)).

## Unbound for a one-reader transform

**Seen:** a `transform-*` entry with an inlined 40-column schema, built, added, then composed exactly
once over the one source it was written for.

**Why it fails:** the schema contract breaks on the next column rename; two catalog writes and a
build for logic one compose string holds.

**Fix:** a plain compose over the alias. Unbound only when the shape runs over several sources or
is served.

## Building before listing

**Seen:** a run re-ingested two datasets the catalog already held under other names and minted
synonym aliases.

**Fix:** `xorq catalog list-aliases` first; an existing entry gets `xorq catalog add-alias <entry>
<alias>`, never a second source.
