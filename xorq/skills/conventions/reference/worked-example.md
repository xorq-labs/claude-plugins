# Worked decomposition: farmers markets per 100k, Maryland vs California

The question: *which state has the most farmers markets per resident, and how many places apart are
Maryland and California?* Five rows, with the script or command for each. Commands are written bare
(a default catalog); prepend `-p <dir>` or `-n <name>` as the essentials describe. Every command here
was run end to end on Xorq 0.5.3 against small local CSVs with the same shape as the public files
(`state_name, state_abbr, farmers_markets` and `NAME, POPESTIMATE2025`, the census names in mixed
case with a trailing space on one row).

## Contents

- The decision the data cannot settle
- Rows 1 and 2: sources
- Row 3: conformed
- Row 4: metric
- Row 5: answer
- Stating and verifying the figure
- What the next question costs

## The decision the data cannot settle

"Per resident" over **which population**: the 50 states only, or DC and the territories too? The
farmers-market file has rows for DC, PR and VI; the census file includes DC and PR, plus a nation
row. A raw join keeps DC, and DC ranks high by density, so every rank below it shifts by one. Ask
before row 3 is built. The rest of this page takes **the 50 states; DC, PR and VI excluded**, and
says so where it belongs: the conformed entry's filter and the reply.

## Rows 1 and 2: sources

Check first: `xorq catalog list-aliases`. On a repeat run both exist; skip to row 3. Otherwise one
`ingest` script per file, a bare read with no filter and no cache:

```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["xorq==0.5.3"]
# ///
import xorq.api as xo
expr = xo.deferred_read_csv("/abs/path/farmers_markets.csv")
```

```bash
xorq uv build --pep723 source_farmers_markets.py --builds-dir builds_fm --emit-build-path-to bp_fm.txt
xorq catalog add "$(cat bp_fm.txt)" -a source-farmers-markets
xorq uv build --pep723 source_census_pop.py --builds-dir builds_pop --emit-build-path-to bp_pop.txt
xorq catalog add "$(cat bp_pop.txt)" -a source-census-pop
```

The scope filter, the key normalization and the cast all belong to row 3.

## Row 3: conformed

Why not `xorq catalog join source-farmers-markets source-census-pop --left-on state_name --right-on
NAME`? It builds and runs, but on the test data it silently returned 4 rows of 6: `MARYLAND ` and
`california` matched nothing. A key that needs normalizing is a script. Read both schemas first
(`xorq catalog schema <alias>`).

```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["xorq==0.5.3"]
# ///
"""Farmers markets joined to census population: the 50 states, conformed key."""
import xorq.api as xo
from xorq.caching import ParquetSnapshotCache

cat = xo.catalog.Catalog.from_repo_path("/abs/path/to/catalog", check_consistency=False)
con = xo.connect()
cache = ParquetSnapshotCache.from_kwargs(source=con)   # one con, one cache for every local alias
fm = cat.load("source-farmers-markets").cache(cache)
pop = cat.load("source-census-pop").cache(cache)

# Decision: the 50 states. DC and the territories are out of the ranking.
fm = fm.filter(~fm.state_abbr.isin(["DC", "PR", "VI"]))

fm = fm.mutate(join_key=fm.state_name.lower().strip())
pop = pop.mutate(join_key=pop.NAME.lower().strip())

expr = fm.join(pop, "join_key").select(
    "state_name",
    "state_abbr",
    farmers_markets=fm.farmers_markets.cast("float64"),   # cast once, here
    population=pop.POPESTIMATE2025,
)
```

```bash
xorq uv build --pep723 conformed_markets_population.py --builds-dir builds_conf --emit-build-path-to bp_conf.txt
xorq catalog add "$(cat bp_conf.txt)" -a markets-population-by-state
```

Prove the key with looks, not entries. Rows before the join must equal rows after:

```bash
xorq catalog run source-farmers-markets \
  -c "source.filter(~source.state_abbr.isin(['DC', 'PR', 'VI'])).aggregate(n=xo._.count())" -o - -f csv
xorq catalog run markets-population-by-state -c "source.aggregate(n=xo._.count())" -o - -f csv
```

Both read the same `n`, so the inner join dropped nothing (the census nation row matches no state
and falls out by itself). `xorq catalog show markets-population-by-state` reports "Composed from: 2"
because both inputs were loaded with `cat.load`. Nothing in this row ranks or picks a state.

## Row 4: metric

One compose over row 3. The metric is defined here and nowhere else.

```bash
xorq catalog compose markets-population-by-state \
  -c "source.mutate(per_100k=source.farmers_markets / source.population * 100000)" \
  -a markets-per-100k-by-state
xorq catalog run-cached markets-per-100k-by-state --cache-type snapshot -o /dev/null
```

The `run-cached` is deliberate: the chart and every answer read this parquet
([caching.md](caching.md)).

## Row 5: answer

One compose over row 4: the rank with its order stated, the two subjects, the difference as a
column. `xo._` after the first `mutate`; no `xo.param`.

```bash
xorq catalog compose markets-per-100k-by-state \
  -c "source.mutate(rank=xo.row_number().over(order_by=xo.desc('per_100k')) + 1).filter(xo._.state_name.isin(['Maryland', 'California'])).aggregate(md_rank=xo._.rank.max(where=xo._.state_name == 'Maryland'), ca_rank=xo._.rank.max(where=xo._.state_name == 'California'), md_per_100k=xo._.per_100k.max(where=xo._.state_name == 'Maryland'), ca_per_100k=xo._.per_100k.max(where=xo._.state_name == 'California')).mutate(gap=xo._.ca_rank - xo._.md_rank)" \
  -a rank-gap-maryland-california-per-100k
```

The scope filter belongs in row 3, not here: every density question shares the scope, and only this
one asks about the gap. "Highest" is not answered here either: it is a look over row 4, which holds
every state:

```bash
xorq catalog run markets-per-100k-by-state -c "source.order_by(xo.desc('per_100k'))" -o - -f csv --limit 3
```

Why a new entry and not a look: the reply states `gap`, so it must be a cell of a named entry; and
the name says exactly what it holds, so the next task that reads it knows what it is.

## Stating and verifying the figure

Name the alias and its entry hash in the reply, and re-run it:

```bash
xorq catalog show rank-gap-maryland-california-per-100k    # Name: <entry hash>
xorq catalog run rank-gap-maryland-california-per-100k -o - -f csv
```

The printed `md_rank`, `ca_rank` and `gap` are the figures; round the densities in the prose, not in
the entry.

## What the next question costs

- "Top five states by density, as a chart": one compose over row 4.
- "Markets per 100k for the U.S.": one compose over row 3 (aggregate both columns to one row), or,
  if the user wants DC counted, a new conformed entry under a new alias with the other scope; never a
  silent edit of row 3.
- "The same for next year's population file": a new `source-census-pop-<year>`, a rebuilt row 3
  under a new alias, rows 4 and 5 re-composed unchanged. Or, when the file keeps its schema, swap
  the read with `xorq catalog rebase` (the `ledger` skill). Nothing is rewritten.
