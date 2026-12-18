# Build scripts: what a build runs, and what it costs

A build serializes an expression; it does not execute it. Almost all of a slow build is therefore
**your script's import**, repeated once per expression you build from it. Fix the import and the
builds are fast. The BUILD-ADD commands themselves are in the essentials.

## Contents

- What `xorq build` does, in order
- Where the minutes go
- Which loader for which alias
- Rules
- Checklist before `xorq uv build`

## What `xorq build` does, in order

1. **Imports your script as `__main__`.** Every module-level statement runs, and so does anything
   under `if __name__ == "__main__":`. A guarded `.execute()` runs during the build; the main guard
   protects nothing here.
2. **Takes the named attribute** (`expr`, or `-e <name>`). It must be an expression. Everything else
   the import produced is discarded, but it was still paid for.
3. **Serializes.** It compiles SQL text for the metadata, computes cache keys, hashes every node and
   writes the build directory. In-memory tables (pandas, duckdb, datafusion) are written out; the
   expression's own query is never run.

The only warehouse traffic a build generates is a login per connection object your import created
and a describe per `con.table(...)` it called. `xorq uv build --pep723` adds one fixed cost: it
packages the script as a wheel and resolves an isolated uv environment for its PEP 723 dependencies
before running the build inside it.

A script may import a sibling module once it has put its own directory on `sys.path`; the sibling's
module-level work then becomes part of every build's import.

## Where the minutes go

Measured on Snowflake-backed catalog entries:

| step | time |
| --- | --- |
| importing a module with 14 catalog loads | 25 to 44 s |
| serializing one model | 0.9 to 2.9 s |
| 15 source builds from one script | 188 s, about 12.5 s each |
| 5 model builds from one script | 195 s, about 39 s each |
| one build that hung, then the unchanged script | 958 s, then 40 s |

Two facts explain every row. Each catalog load of a warehouse alias opens its **own** connection, so
fourteen loads are fourteen logins. And each `xorq uv build … -e <name>` imports the script again,
so five names from one script is five imports.

The 958 s outlier was not work: the same script built in 40 s eleven minutes later with no edit in
between. It was a hung connection during the logins.

## Which loader for which alias

| Alias | Load | Why |
| --- | --- | --- |
| a local reader (`deferred_read_*`: CSV, Parquet, local file, URL) | `cat.load(alias).cache(ParquetSnapshotCache.from_kwargs(source=con))`, one `con` and one cache for every local alias | crosses into the local engine once; two such aliases then join |
| a warehouse alias, read alone or crossing into a local engine | `cat.load(alias, con=con)` | a remote-table seam; never cache the raw table |
| several same-profile warehouse aliases joined in the warehouse | `get_catalog_entry(...).load_expr(con_cache=SHARED)`, below | one connection, the join pushes down |
| a builder entry you need as a live object (a fitted pipeline, a custom builder) | `cat.get_catalog_entry(alias, maybe_alias=True).expr`, then `.ls.builder` | the `builder` skill |

`cat` is `xo.catalog.Catalog.from_repo_path("<catalog path>", check_consistency=False)`. `cat.load`
keeps the `catalog-source` tag naming the alias, so the new entry's `composed_from` lists it;
`get_catalog_entry(...).expr` and `load_expr` inline the upstream without it.

**Share one warehouse connection across catalog loads** with a dict that lives for the whole process:

```python
cat = xo.catalog.Catalog.from_repo_path("<catalog path>", check_consistency=False)
SHARED = {}   # one connection per profile for this process

def entry(alias):
    return cat.get_catalog_entry(alias, maybe_alias=True).load_expr(con_cache=SHARED)

offers = entry("source-offers")
rewards = entry("source-reward-details")
joined = rewards.join(offers, rewards.OFFER_ID == offers.ID)   # one backend, pushes down
```

Separate `load_expr()` calls give one connection object each, and joining them fails with
`Multiple backends found for this expression`. A graph that holds two same-content connections can
also build but fail to rebuild after reload.

## Rules

**A script earns its minutes by producing a conformed or metric entry** (a join of two aliases, a
rollup at a stated grain, a model, a builder), never a one-off answer, which is one
`xorq catalog compose` over the alias it reads.

**Connect once, construct only what the expressions need.** A `sources.py` that calls `con.table(...)`
sixteen times at module level describes sixteen tables in every one of its sixteen builds.

**Smoke-runs live in a separate script.** `.execute()`, `to_pyarrow()`, `to_pandas()`,
`pivot_wider` (it executes eagerly to learn its columns) and printed frames belong in a
`*_check.py` you run with Python, never the build script or a main guard. To look at a built entry,
use `xorq catalog run <alias> -o - -f csv --limit 5`.

**Build only what you need, from scripts whose import is cheap.** Time the import first:

```bash
python -c "import time,sys; sys.path.insert(0,'<dir>'); t=time.time(); import <module>; print(round(time.time()-t,1),'s')"
```

Seconds is right. Tens of seconds means loads are opening connections; fix that before splitting
scripts. Expect N builds from one script to cost N times (environment plus import); the uv
environment is cached after the first, the import is not.

**Read a hung build correctly.** If the script built quickly before, or builds quickly when retried
unchanged, the hang was a connection. Retry once; do not narrow the expression or add limits in
between. Only when the import itself measures long is there something to change.

## Checklist before `xorq uv build`

- Module level opens one connection; warehouse aliases share it through one `con_cache`.
- Local aliases cross with one shared `ParquetSnapshotCache.from_kwargs(source=con)`.
- No `.execute()`, `to_pyarrow()`, `to_pandas()` or `pivot_wider` anywhere in the file, including
  under `if __name__ == "__main__":`.
- The import was timed and takes seconds.
- After `catalog add`, `xorq catalog show <alias> --json` lists the loaded aliases in
  `composed_from`.
