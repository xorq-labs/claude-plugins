---
name: diagnose
description: Diagnoses Xorq runs and caching. Reads the always-on run logs (status, error, per-phase timings, output size), confirms cache hits and misses without any collector, and adds, chooses or invalidates caches. Use when a run failed, a re-run is unexpectedly slow or serves stale data, the user wants to cache a pipeline or avoid recomputing an expensive step, or asks whether/why the cache is (not) working; for composing or running entries use composer / catalog-explore, for freezing caches into an entry (pin) use ledger.
---

# Diagnose — Run Logs, Cache Hits, and Telemetry

xorq has two zero-infrastructure observability layers. **Run logs** are always on — plain JSON files
answering *did it succeed, why did it fail, which phase was slow, how big was the output*. **Cache
hit/miss** is emitted only as OTel span events, but a built-in console fallback makes it greppable
with one env var — no collector, no OTLP setup.

## Run logs (always on — read these first)

Every `xorq run`, `xorq run-cached`, and `xorq catalog run` / `compose` records itself under
`~/.local/share/xorq/runs/` (override: `XORQ_RUNS_LOGS_DIR`):

```
~/.local/share/xorq/runs/<name>/<run_id>/
  run.jsonl    # append-only events, one JSON object per line
  meta.json    # summary, written on completion
```

`<name>` is what you passed: the build-directory hash for `xorq run <build>`, the alias (or hash)
for `xorq catalog run <alias>`. `<run_id>` is a UUID per invocation. A `catalog run` writes two
runs: an outer one (`start`, `done`; its time includes setting up the entry's environment) and an
inner one with the per-phase events, under the name you ran or under the entry hash. Latest run:

```bash
ls -t ~/.local/share/xorq/runs/<name> | head -1
```

- **`meta.json`** — `status` (`ok` / `error`), `error` (message, on failure), all run params
  (`expr_path`, `output_format`, `limit`, …), `started_at` / `completed_at`, `xorq_version`,
  `otel_trace_id`.
- **`run.jsonl`** — `<verb>.start` → `<verb>.expr_loaded` → `<verb>.done` → `<verb>.output_written`
  (only for a file output, not `-o -`), where `<verb>` is `run` / `run_cached` / `catalog_run` /
  `catalog_run_cached`. `expr_loaded` and `done` carry `elapsed_s`
  (load vs execute time — tells you *which* phase is slow); `output_written` carries `bytes` (+ `rows`
  for parquet output).

A run that errors before `done` shows the failure point by which events are missing; `meta.json.error`
has the message (for a `catalog run`, the inner run's; the outer one only names the failed
`uv tool run`).

## Verify cache hit / miss

Hit/miss never appears in `run.jsonl` — it's an OTel span event (`cache.hit` / `cache.miss` on span
`cache.set_default`). With no collector configured, spans are dropped **unless** you set the console
fallback, which prints them as JSON lines to stdout:

```bash
OTEL_EXPORTER_CONSOLE_FALLBACK=1 xorq run-cached <build_path> -o /tmp/out.parquet \
  | grep -coE '"name": "cache\.hit"'
```

First run prints `0` (miss → cache populated); an identical second run prints `1` (hit). From Python,
introspect directly: `expr.ls.get_key()`, `expr.ls.exists()`, `expr.ls.get_cache_path()`.

## Caching a whole build at run time

Where a `.cache()` belongs in an expression, and which cache class to use, is decided in the
`conventions` skill ([caching reference](../conventions/reference/caching.md)). To cache a whole
build at run time, no script change is needed:

```bash
xorq run-cached <build_path> --cache-type <modification-time|snapshot> [--ttl <seconds>] [--cache-dir <path>]
```

`modification-time` (the default) recomputes when a source file or the expression changes;
`snapshot` only when the expression changes; `--ttl N` refreshes a snapshot every N seconds.

## Inspecting and invalidating

Cache files live at `<XORQ_CACHE_DIR>/parquet/xorq_cache-*.parquet` (default `~/.cache/xorq`;
snapshot keys contain `snapshot-`; older Xorq versions wrote `letsql_cache-*`).
There is **no `xorq cache` subcommand**: to force a refresh, delete the parquet file, or the whole
`parquet/` dir to start clean. The `Cache key:` that `catalog show` prints is the bare entry's key,
not the file `run-cached` writes; find that one by running it with `OTEL_EXPORTER_CONSOLE_FALLBACK=1`
(above) and grepping `xorq_cache-` in the output. To freeze a cache so it never refreshes, `pin` it into a new entry
(the `ledger` skill).

## Full OTel (rarely needed)

Spans export over OTLP only when `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` points at a remote host or a
localhost collector that is *actually listening* — otherwise xorq falls back to console (silenced
unless `OTEL_EXPORTER_CONSOLE_FALLBACK=1`). Collector/dashboard setup is infrastructure work, out of
scope here; `meta.json.otel_trace_id` links a run to its trace if one exists.

## Pitfalls

- **Console fallback writes spans to stdout** — never combine with `-o -`; send data output to a
  file so stdout carries only spans.
- **One miss emits two `cache.miss` events** (parent span + `cache.put` child) — count `cache.hit`,
  don't count misses.
- **`--ttl` always implies the snapshot strategy** — it silently overrides
  `--cache-type modification-time`.
- **Env vars are read at first import** (`XORQ_RUNS_LOGS_DIR`, `XORQ_CACHE_DIR`) — set them on the
  command line, not mid-process.
- **Run logs are keyed by the name you ran**: an alias run is under the alias, a hash run under the
  hash, so look under both when you don't know how it was run.
- **A missing run dir doesn't mean the run didn't happen** — if the store can't be created
  (permissions), xorq degrades to a no-op logger and runs anyway.

## Arguments

`$ARGUMENTS`: a build path, entry alias, or expr hash to diagnose, and/or what's being investigated
(failure, slowness, staleness, cache verification).

Docs: full CLI + Python API index at <https://xorq.dev/opensource/llms.txt>.
