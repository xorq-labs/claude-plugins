**xorq essentials (shared, session-injected).** xorq writes engine-agnostic lazy expressions and versions
them as content-addressed artifacts in a git-backed **catalog**. Every skill assumes the vocabulary
below; the plugin's SessionStart hook injects it once per session, so skills don't restate it.
A **ledger** is the same thing as a catalog: the docs and Xorq Desktop say ledger, the CLI says
`catalog`. An **entry** is one build in it, named by its content hash; an **alias** is a movable name
for an entry.

**Which skill:** a task that needs more than one entry (plan it first: units, layers, caches, alias
names) → `conventions`; raw data into a first entry → `ingest`; new entry from catalogued ones (filter,
transform, join, union) → `composer`; look without changing anything (list, schema, lineage, drift
check) → `catalog-explore`; a source changed or a definition needs a new version (`check-sources`,
`rebase`, moving aliases, `pin`), or setting up / sharing a ledger → `ledger`; models → `ml`; fitted-pipeline and custom builder entries →
`builder`; failed / slow / stale runs and run-time caching → `diagnose`.

## Contents

- Environment (check first)
- Catalog resolution (do this FIRST, before any catalog op)
- Primitives
- Shared pitfalls

## Environment (check first)

If `xorq` isn't on PATH (`command -v xorq`), or `xorq --version` is below 0.5.3 (the skills describe
0.5.3): interactively, ask before creating a venv;
non-interactively, create one. Python 3.10–3.13; install the extras for everything the skills
cover in one go — not just the one the task seems to need:

```bash
uv venv --python 3.13 && uv pip install 'xorq[examples]>=0.5.3' 'scikit-learn>=1.9.0'
```

then call `./.venv/bin/xorq`. Add backend extras (`xorq[duckdb]` / `[sqlite]` / `[postgres]`) as needed.

**Entries run in their own environment.** A build records its Python minor, its wheel and its
`requirements.txt`; `catalog run` / `run-cached` / `compose` re-run themselves through `uv tool run`
in that environment. Your venv only needs `xorq` and the extras for whatever runs in-process (see
`--use-this-venv` under pitfalls).

## Catalog resolution (do this FIRST, before any catalog op)

Resolve **which catalog** you operate on, then use the least-verbose correct form:

1. **A default is set → bare commands.** If `xorq catalog default` (read-only) reports a name the
   *user* set (their `XORQ_DEFAULT_CATALOG` / profile), just run `xorq catalog list` — no flags. This
   is the ideal. `(source: built-in)` is not one the user set: go on to case 2 or 3.
2. **No default, but a catalog already exists → adopt it; don't create another.** A just-cloned remote
   (`xorq catalog -u <url>`), a discovered repo-local `catalog.yaml`, or an existing named catalog all
   count. **Surface it and confirm** rather than using it silently: interactively, ask *"Use catalog
   `<name>` as the default for this session?"* (`AskUserQuestion`). If it's path-only / unnamed, ask for
   a name in the same step, or fall back to a sensible default (the repo name). Either way you then
   carry it for the session by **prefixing every command** `XORQ_DEFAULT_CATALOG=<name>` (or `-p <path>`
   for a path-only catalog) — session-only, never `xorq catalog default --set` (machine-global) and you
   can't `export` across Bash calls. Non-interactively, adopt the discovered catalog without asking.
   State `Using catalog: <name | path>` once; don't re-ask.
3. **No default and no catalog exists → create one; prefer a named global catalog — but never mint
   one unilaterally.** Interactively, **ask BEFORE creating** (`AskUserQuestion`): *"Create a named
   catalog `<repo-name>` for your data?"* (recommended; name editable). On yes,
   `xorq catalog -n <name> init` it once, then prefix every command `XORQ_DEFAULT_CATALOG=<name>`
   (or `-n <name>`). If the user declines a named catalog, put it **with the project**: inside a git
   repo, as a submodule attached from a ledger remote they give you (`xorq catalog -u <ledger-url> -r . info`,
   then `-p .xorq/catalogs/<repo-name>`; the `ledger` skill), or with no remote yet in a sibling
   directory (`xorq catalog -p ../<name> init`), never nested inside the repo; outside a git repo,
   `xorq catalog -p ./<name> init`. Non-interactively, create the named catalog (repo name) without
   asking; never a submodule, which needs a remote URL only the user can give.
4. **A second / non-default catalog in the same shell → target it explicitly**, before the subcommand:
   `-n <name>` (named) or `-p <path>` (path) — e.g. `xorq catalog -p ./other list`.

Discovery feeds case 2: glob for `catalog.yaml` (exclude `venv/ .venv/ node_modules/ .git/ __pycache__/
builds*/` and a catalog's own `entries/`/`aliases/`); one hit → that's the existing catalog, several → ask which.

**Commands below are written bare** (case 1). Otherwise prepend the targeting you resolved:
`XORQ_DEFAULT_CATALOG=<name>` / `-n <name>` for a named catalog, or `-p ./<name>` for a repo-local one.

## Primitives

**BUILD-ADD** — mint any entry. Write a [PEP 723](https://peps.python.org/pep-0723/) script that
declares its dependencies and binds the result to `expr`, then build it in its own environment and
add it:

```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["xorq"]          # plus what the script imports: "xorq[duckdb]", "scikit-learn", …
# ///
import xorq.api as xo
expr = ...
```

```bash
xorq uv build --pep723 <script.py> --builds-dir builds_<x> --emit-build-path-to bp.txt
xorq catalog add "$(cat bp.txt)" -a <alias>
```

`xorq uv build --pep723` resolves the header's dependencies into the build, so the entry runs
anywhere. `bp.txt` holds a path relative to where you built: run `catalog add` from that directory. (A plain `xorq build` needs a project with `pyproject.toml` and a lockfile: `catalog add` refuses
it with *cannot locate a pyproject.toml* outside one, *neither requirements.txt nor uv.lock found*
without a lockfile.) `-e <name>`
picks a variable other than `expr`. `--builds-dir` isolates the build hash; `--emit-build-path-to`
captures the path without parsing stdout; **add one entry at a time** (git/annex isn't
concurrency-safe).

**RECOVER** — re-parameterize a builder entry and run it, persisting nothing:

```bash
xorq catalog run <entry> -c 'source.ls.builder.<method>(<params>)' -o - -f json --limit 5
```

`source` is the entry's expression; `source.ls.builder` recovers the live builder object (polymorphic
over every builder kind); `<method>(<params>)` is that object's own API.

**VERIFY** — confirm a build landed (full read-only vocabulary: the `catalog-explore` skill):

```bash
xorq catalog list --kind            # expect: <hash>  <kind>
xorq catalog schema <alias> --json
xorq catalog run <alias> -o - -f json --limit 5     # expect rows, not just a header
```

## Shared pitfalls

- **`-o -` and a format** for `run` previews (`-o - -f csv` or `-f json`) — output defaults to
  `/dev/null`.
- **A missing local input is an empty result, not an error** (0.5.3): if a read's file and the
  build's bundled copy are both gone, `run` prints no rows and exits 0. Check the row count.
- **`VIRTUAL_ENV` mismatch** (`VIRTUAL_ENV=… does not match …`) → prefix commands with `uv run --active`.
- **`--use-this-venv`** runs `catalog run` / `run-cached` / `compose` in the current env (faster, no
  `uv tool run`) — correct only when it already has every dependency the entry needs, backend
  extras included.
- **`pin` / `unpin` / `rebase` run in the current env** (0.5.3): `rebase` refuses an entry built on
  another Python minor (run it with `uv run --no-project --python <that minor> --with 'xorq[<extras>]'
  xorq …`; the `ledger` skill); `pin` / `unpin` also
  need a project dir (`pyproject.toml`), so pin through a PEP 723 script instead (the `ledger` skill).
- **One catalog op at a time** — concurrent adds corrupt the catalog.
- **Identical `requirements.txt`** across entries combined together: a compose over several entries,
  `catalog join` and `catalog union` all refuse with *requirements.txt differs across entries*, so
  give every ingest script in a catalog the same `dependencies` (all the backend extras it uses)
  (`conventions/reference/unit-kinds.md`).
- **Inside `-c`, after `.cache()` or a `filter`, refer to columns as `xo._.<col>`**: `source.<col>`
  belongs to the relation before it (*belong to another relation*).
- **Writes to a ledger with a remote push to it** (the `ledger` skill): before the first write to a
  shared ledger in a session, say so and confirm (interactive), or use `--no-sync` and leave the push
  to the user.
- **`-c` is sandboxed** to `source` / `xo` / `ibis` (xorq's vendored ibis, `xorq.vendor.ibis`) — no
  imports, no builtins, no dunders.

Docs: full CLI + Python API index at <https://xorq.dev/opensource/llms.txt>.
