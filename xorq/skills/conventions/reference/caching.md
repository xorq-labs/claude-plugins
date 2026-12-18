# Caching: where the boundary goes and which class

The plugin's one home for deciding **where** a cache goes and **which** class to use. Run logs,
confirming a hit or miss, and invalidating a parquet are the diagnose skill; `pin` (freezing an
entry's caches into a self-contained entry) is the ledger skill.

A cache in Xorq is a **node in the expression**, not a runtime flag. `.cache(c)` wraps the relation
beneath it; the key is the content hash of that relation; on a miss the rows are written to
`<XORQ_CACHE_DIR>/parquet/<key>.parquet`, and on a hit they are read back. Three things follow:

1. **Declare, build and read are separate.** `.cache(...)` declares. Nothing is written until the
   expression executes. A later run reads the file only when its key matches.
2. **The key is the relation's content, not its name.** Move the `.cache()` one op up or down and it
   is a different cache, and a different catalog entry.
3. **Some reads are already cached for you.** Add a cache node only on a boundary that is not.

## Contents

- What is already cached
- Where the boundary goes
- Where a cache does not go
- Which class
- What a modification-time key watches
- A changed source is three cases
- The warehouse cost model
- Checklist before cataloging anything with a cache

## What is already cached

| You want to… | Use | What it costs |
| --- | --- | --- |
| look at an entry: columns, a few rows | `xorq catalog schema <alias>`, then `xorq catalog run <alias> -o - -f csv --limit N` | a fused warehouse plan pushes the limit down; nothing is written |
| a relation several answers, charts or looks will reuse | `xorq catalog run-cached <alias> --cache-type snapshot -o /dev/null` once | one full run; the parquet lands in the cache dir |
| refresh a snapshot | remove its parquet (the diagnose skill), then `run-cached` again | one full run |

- `run-cached <alias>` wraps the **whole** entry in a cache. A later `run-cached <alias> --limit N`
  reads the same parquet. `run-cached <alias> -c '<expr>'` keys the post-`-c` expression, so it
  writes a parquet of its own and does not reuse the bare one.
- `xorq catalog run` adds no outer cache but still executes cache nodes already inside the entry
  (a conformed script's crossing caches, for example).
- The CLI's default `--cache-type` is `modification-time`; pass `snapshot` for a result that should
  not re-key when the source changes. The two key differently, so pick one per alias and use it
  everywhere.
- `--fuse` (the default) and `--no-fuse` also key differently: one run is shared only by reads in
  the same mode.

So: **one `run-cached` of an alias is what every later bare `run-cached` of it hits.** An alias needs
a cache node of its own only when one of the boundaries below applies.

## Where the boundary goes

Put `.cache(...)`:

- **After the expensive work, before the cheap reshaping.** Joins, filters and wide aggregations
  above; selects, renames and small pivots below.
- **Beneath a builder tag, never on it.** A cache at the root makes the entry a `source`, so a cached
  fitted pipeline or custom builder stops being an `expr_builder` (the `builder` skill).
- **Right after `into_backend(...)` when that relation is read more than once** (a melt, a union, a
  self-join, `pivot_wider`), so the seam runs once:
  `remote.into_backend(local).cache(ParquetSnapshotCache.from_kwargs(source=local))`.
- **On a local-reader source, as the crossing into the local engine.** A `deferred_read_*` source
  loaded in a script crosses with the cache instead of a bare seam; one `con`, one cache for every
  local alias:

  ```python
  con = xo.connect()
  cache = ParquetSnapshotCache.from_kwargs(source=con)
  t = cat.load("<local alias>").cache(cache)
  ```

  Xorq inserts the `into_backend` itself (the cache's `source` differs from the reader's backend), and
  two local aliases on the same `con` and cache join. A warehouse alias keeps
  `cat.load(alias, con=con)` ([build-scripts.md](build-scripts.md)).
- **On a fitted model**, through the `ml` skill's `cache=` so recovery does not refit.

## Where a cache does not go

- **On a raw warehouse table.** The rollup reads it once; a cache there pulls and keys the whole
  table. (A local-reader crossing, above, is the exception: the reader reads the whole file anyway.)
- **In a source entry's own script.** The source entry stays a bare read.
- **On a chart, table or report builder.** Keep the data cache beneath the builder so lineage still
  reaches the sources.
- **On a tagged builder expression, or on an answer entry** (its first `run-cached` is its cache).
- **Bare, with no class.** `.cache()` with no argument is a `SourceCache` that stores into the
  expression's own backend: an in-process table for a local read, but a `xorq_cache-*` table
  written **into the user's database** for a SQLite or warehouse source. Always pass a cache object.
- **Mid-pipeline on a warehouse-bound expression whose cache `source` is local.** The local cache
  table name leaks into the warehouse SQL (`Object 'xorq_cache-…' does not exist`). Cache the local
  relation after the seam, or cache in the warehouse with `SourceCache` only when the role may
  `CREATE TABLE`.
- **As a way to merge two warehouse connections.** A cache does not merge backends; two entries
  loaded on separate connections still fail `Multiple backends found`. Put the graph on one
  connection first ([build-scripts.md](build-scripts.md)).

Changing a cache boundary changes the entry hash. Create the alias with the boundary you want and say
so; never silently rewrite an existing source alias to add one.

## Which class

```python
from xorq.caching import ParquetSnapshotCache, ParquetCache, ParquetTTLSnapshotCache, SourceCache
cached = expr.cache(ParquetSnapshotCache.from_kwargs(source=con))
```

| Class | Key | Storage | Use when |
| --- | --- | --- | --- |
| `ParquetSnapshotCache` | the expression only; never moves when data changes | parquet under the cache dir | the default for a result you control the refresh of; refresh by removing the parquet |
| `ParquetCache` | modification time: folds each source's change signal into the key | parquet | a changed source must re-key by itself (`run-cached`'s CLI default) |
| `ParquetTTLSnapshotCache` | snapshot, expiring after `ttl=timedelta(...)` | parquet | bounded staleness on a source with no change signal |
| `SourceCache` / `SourceSnapshotCache` | as above | a table in the `source` backend | warehouse-side materialization; needs `CREATE TABLE` |
| `GCSCache` | modification time | parquet in a GCS bucket | a shared remote cache |

Easy to get wrong:

- **The constructor is `from_kwargs(source=, relative_path=, base_path=)`** (plus `ttl=` for TTL).
  `cache_dir=` is not a parameter (`TypeError: … unexpected keyword argument 'cache_dir'`).
- **Let `base_path` default.** It resolves to `XORQ_CACHE_DIR`, which `run-cached` uses too. A
  hand-picked directory splits the cache and every other reader misses. Xorq reads the variable
  once at import, so set it on the command line, not mid-process.
- **`source=` is the backend the parquet is written and read through.** When it differs from the
  expression's backend, Xorq inserts the seam itself: right into a local `xo.connect()`, wrong when it
  points at a warehouse.

## What a modification-time key watches

| Source | Change signal | Re-keys on data change? |
| --- | --- | --- |
| Snowflake, BigQuery | the table's last-altered / last-modified time | yes |
| local file (`deferred_read_*`) | file stat (mtime, size, inode) | yes; a fresh checkout of the same file also misses |
| URL (`http`, `s3`, `gs`) | response headers (`Last-Modified`, `Content-Length`, `ETag`) | when the server sends a validator |
| Postgres | row-count statistics | on row-count change; fails on Redshift |
| duckdb native table | the table definition only | **no**: an `INSERT` is invisible |
| Trino | name, schema, namespace only | **no** |
| memtable / pandas | a hash of every record batch | yes, by reading all the data |

Where the source has no usable signal, a hit serves stale rows: use `xorq catalog run` (uncached) or
refresh the snapshot when freshness matters. Keys are computed per process, so test invalidation
across processes, never by editing a file inside a long-lived REPL.

## A changed source is three cases

A composed entry embeds a copy of its base's expression as of compose time, so:

1. **A `source-*` alias re-pointed to a new entry:** no dependent follows it. Re-compose them
   top-down (conformed → metric → answer), or use `xorq catalog rebase` (the `ledger` skill).
2. **The same source with a changed schema:** `xorq catalog check-sources <entries…>` reports the
   drift and `xorq catalog rebase <entry>` re-derives a new entry (the `ledger` skill).
3. **The same source with new rows:** the expression is unchanged and should be. A modification-time
   key re-keys by itself; a snapshot is refreshed by removing its parquet and running `run-cached`
   again.

## The warehouse cost model

On a warehouse-bound alias the cache is the budget:

- **A miss is one full query of the alias.** Every reader without a warm parquet pays the whole
  expression. `N` charts over `M` measures with no shared cache is up to `N × M` queries; one cached
  rollup makes it one.
- **Make the first execution deliberate:** one timed `run-cached` of the rollup, then every bare
  `run-cached` of it reuses that parquet. A bounded look is `catalog run --limit`.
- **A snapshot never moves.** Refreshing it is a decision: remove the parquet and `run-cached` again,
  or a new alias with a new window.
- **A seam that points at the warehouse writes into it.** `SourceCache` with a warehouse `source=` is
  a `CREATE TABLE`; `into_backend(<warehouse con>)` from a local relation uploads the local table.
  Seams run warehouse → local, once.

## Checklist before cataloging anything with a cache

- The cache sits after the expensive work and beneath any builder or model tag.
- It is a `ParquetSnapshotCache.from_kwargs(...)` with `base_path` left to default, or a deliberately
  chosen class with the reason written in the decomposition table.
- Its `source` is the expression's own backend or a local `xo.connect()`.
- Every relation read more than once after an `into_backend` is cached first.
- The graph has one connection (`expr.ls.backends`), or one warehouse plus the local engine.
- `expr.ls.cache_exists()` went from `False` to `True` on the first run (`expr.ls.get_cache_path()`
  names the parquet), and the second run was a hit (the diagnose skill).
