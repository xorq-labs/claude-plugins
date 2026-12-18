---
name: ledger
description: Sets up, shares and maintains Xorq ledgers (catalogs) as git repositories. Creates a ledger as its own repo with a remote, as a submodule pinned inside a project repo, or as a personal named catalog; clones, pulls, pushes and batches changes; keeps entries current after their sources move (check-sources, rebase with renamed columns, swapped tables or refreshed files, moving aliases onto a new version); and pins or unpins caches. Teaches the conventions: what to commit, which ledger commit a project pins, release aliases, CI drift checks, no secrets. Use when the user wants a new ledger or catalog, to put a ledger in a git repo or share it, to clone a teammate's ledger, when a run fails or its numbers look off after a table or file changed, to publish a new version under an alias, or to freeze an entry's caches.
---

# Ledger: Set Up, Share and Maintain Ledgers

A **ledger** (the CLI says `catalog`) is a git repository. Every `add`, alias move, rebase or pin is a
commit, and an entry is a zip under `entries/` named by its content hash:

```
<ledger>/
  catalog.yaml          # the list of entries and aliases
  entries/<hash>.zip    # one build per entry (immutable)
  aliases/<alias>.zip   # an alias points at an entry
  metadata/<hash>.zip.metadata.yaml   # the sidecar: kind, schema, lineage, SQL
```

So everything git gives you applies: a remote to share, `git log` as the audit trail, and a commit
hash that pins the exact state a report or project was built against. Which ledger a command
targets is resolved as in the essentials; this skill decides **where a ledger lives and how it's
shared**.

## 1. Choose a layout

| Situation | Layout | Create it |
|---|---|---|
| A team or domain ledger many projects read | **its own repo** with a remote | `xorq catalog -p ./<name>-ledger init --remote-url <git-url>` |
| A project whose code depends on specific entries | **a submodule** of the project repo, pinned to a ledger commit | `xorq catalog -u <ledger-url> -r . info` (section 3) |
| One person's scratch work | a **named catalog** under `~/.local/share/xorq/catalogs/` | `xorq catalog -n <name> init` |

Recommend one and ask (interactive); non-interactively, a named catalog (the essentials): a
submodule needs a ledger remote URL that only the user can give. Don't create a plain `-p ./ledger` **inside** another git repo: it
becomes a nested repo the project's git can't track. Use `-r` (a submodule) or keep it outside.

One ledger per team or domain, not per project or per question: projects share entries by alias,
and a second ledger for the same data splits the history in two.

## 2. Its own repo, with a remote

```bash
xorq catalog -p ./payments-ledger init --remote-url git@github.com:acme/payments-ledger.git
xorq catalog -p ./payments-ledger add "$(cat bp.txt)" -a payments     # commits, then pushes
```

Every mutating command (`add`, `compose`, `join`, `union`, `add-alias`, `remove-alias`, `rebase`,
`pin`) pulls, commits and pushes by default. Add `--no-sync` to batch several changes into one
explicit push. A push publishes to everyone on the remote, so confirm before the first one in a
session (interactive) or leave it to the user:

```bash
xorq catalog -p ./payments-ledger add-alias <entry-hash> payments-prod --no-sync
xorq catalog -p ./payments-ledger push        # also: pull, sync (pull then push)
```

`add-alias` takes the **entry hash** as its first argument, not another alias. An existing ledger
without a remote gets one with `xorq catalog -p <path> set-remote <git-url>` (`--force` replaces
one). Teammates get their own copy with `xorq catalog clone <git-url> -p <path>` (or `-n <name>`).

## 3. A submodule inside a project repo

Attach the ledger's **remote** to the project with `-u <ledger-url> -r <project-root>`. Xorq clones it
to `<project>/.xorq/catalogs/<repo-name>`, records it as a submodule with that URL, and commits it in
the project: a commit in the user's code repo, so say so before running it. A ledger that doesn't exist yet is created and pushed first (`-u` can't attach an empty
remote):

```bash
xorq catalog -p /tmp/payments-ledger init --remote-url git@github.com:acme/payments-ledger.git
xorq catalog -p /tmp/payments-ledger push          # the remote now has the ledger
cd <project-root>                                   # an existing git repo
xorq catalog -u git@github.com:acme/payments-ledger.git -r . info
```

- **After attaching, target it with `-p`:** `xorq catalog -p .xorq/catalogs/payments-ledger …` (the name
  is the remote's repo name). Repeating `-u … -r .` or `-n … -r .` tries to add the submodule again
  and fails.
- **No ledger remote yet?** Keep the ledger outside the project (`-p ../<name>-ledger init`) or as a
  named catalog until it has one, then attach it.
- **Not `-n <name> -r . init`.** In 0.5.3 that records the submodule URL as
  `./.xorq/catalogs/<name>`, which a teammate's `git clone --recurse-submodules` resolves against the
  *project's* remote and fails on. If a project already has one, give the ledger a remote and push it
  (`xorq catalog -p .xorq/catalogs/<name> set-remote <ledger-url>`, then `push`), then
  `git submodule set-url .xorq/catalogs/<name> <ledger-url>` and commit.
- **The project pins a ledger commit.** Each ledger change shows in the project as a moved
  submodule (`git status`: `M .xorq/catalogs/payments-ledger`). Commit it when the project's code
  starts depending on the new entries: that commit says which ledger state the code was written
  against.
- **Teammates clone the project with its ledger** using `git clone --recurse-submodules
  <project-url>` (or `git submodule update --init` in an existing clone). Reading works at once.
- **Before writing from such a clone, check out a branch.** git leaves a recursively cloned submodule
  on a detached HEAD. A mutating command refuses with *requires a checked-out branch; HEAD is
  detached*, but with `--no-sync` it commits onto the detached HEAD, on no branch. Switch first: `git -C .xorq/catalogs/payments-ledger switch main`. (The checkout `-u … -r .` made is
  already on `main`.)

## 4. Conventions

- **Commit builds to the ledger, not the project.** `builds*/`, `bp.txt` and `__pycache__/` go in the
  project's `.gitignore`; the PEP 723 build scripts (essentials BUILD-ADD) are worth committing
  beside the code, so an entry can be rebuilt.
- **Aliases are the interface.** Code and reports read aliases; moving an alias (`add -a`,
  `rebase --move-aliases`) is how a new version ships. A stable alias for consumers
  (`payments-prod`) beside the working one keeps a release step: move the prod alias only after
  checking the new entry. Alias naming: the `conventions` skill.
- **Never edit the repo by hand.** No `git rm`, rebase or force-push on a ledger: history is the audit
  trail and `catalog.yaml` must match the files. `xorq catalog check` validates it (`OK`).
- **One writer at a time per checkout**, as the essentials say. Two people writing to their own
  clones is fine; the default sync pulls first.
- **No secrets.** Connection secrets are `${VAR}` references in profiles (the `ingest` skill), so a
  ledger is safe to push. Annex credentials stay in an env file you don't commit.
- **Check drift in CI.** `check-sources` exits 3 on drift, so a job after any warehouse or dbt load
  can gate on it; repair is a rebase (section 8):

```bash
xorq catalog clone <git-url> -p ./ledger
xorq catalog -p ./ledger check-sources $(xorq catalog -p ./ledger list-aliases)
```

- **Never `xorq catalog default --set` for a project.** It is machine-global; use `-p` per command
  (or `XORQ_DEFAULT_CATALOG=<name>` per command for a named catalog).

## 5. Large content

By default entry zips live in git. For large or many entries, `init` can store content outside git
with git-annex (`--env-file .env.catalog.s3`, `--env-prefix XORQ_CATALOG_S3_`, `--gcs`) or as a
pointer catalog (`--content-store s3|directory|presigned`); `xorq catalog embed-readonly` lets
consumers fetch annexed content without credentials of their own. A cloned annex ledger can show
`Content local: no` until an entry is read (the `catalog-explore` skill). Read
`xorq catalog init --help` for the variables each store needs before choosing one.

## Keeping entries current

Entries are immutable. When a source changes, you never edit an entry: you check what moved, derive a
**new** entry over the live sources, and move the alias onto it. The old entry stays in the catalog,
and `git log` in the catalog shows each new entry and alias move as its own commit.

The loop:

```bash
xorq catalog check-sources <alias> [<alias> …]          # what moved? (exit code is the verdict)
xorq catalog rebase <alias> --dry-run                    # what would the new version be?
xorq catalog rebase <alias> --move-aliases               # make it, point the alias at it
xorq catalog run <alias> -o - -f csv --limit 5           # rows again
```

`rebase` and `pin` sync like every other write (section 2).

## 6. Which sources can drift

`check-sources` probes **live** sources: tables on a database connection (Postgres, SQLite, and other
remote backends) and remote files read by URL (`Read https://…: equal`). Two kinds of read travel inside the build instead, so their contents are frozen at
build time and `check-sources` reports them as `no external sources (N reads)` /
`(N database_tables)`, exit 0, whatever happened to the original:

- **local files** read with `deferred_read_csv` / `deferred_read_parquet` (bundled under `reads/`);
- **DuckDB tables** (materialized under `database_tables/`).

To pick up a refreshed local file, swap the bundled read onto the new file (section 8). For a
bundled DuckDB table, rebuild the source with the `ingest` skill and rebuild what reads it.

## 7. Check for drift

```bash
xorq catalog check-sources online-disputes
```

```text
online-disputes
  DatabaseTable analytics.disputes: changed
    recorded: id int32, channel string, status string
    live:     id int32, channel string, status string, currency string

1 entries, 1 drifted, 0 missing
```

| Exit | Meaning |
|---|---|
| 0 | every probed source equal (or nothing to probe) |
| 3 | a source changed, or its table is missing |
| 2 | a source is unreachable or unreadable |
| 1 | a name did not resolve |

It reports and never repairs, and never infers a rename: it prints both schemas and lets you decide.
Drift does not reliably fail a run. On a live SQLite table `catalog run` applies the recorded column
names by position: after a rename or a reorder it exits 0, and after a reorder each value comes back
under another column's name. An added column fails, but with *N columns passed, passed data had M
columns*, and a rename under `-c` with *no such column*; neither says drift. So a run that works
proves nothing, and an error like those is a cue for `check-sources`.
`--json` gives a machine-readable verdict (`state`, `exit_code`, per-entry `leaves`), which suits CI
after `dbt build` or any load job. Run it before trusting an entry you did not build.

## 8. Rebase onto the live sources

`rebase` rebuilds the entry's recorded expression over the schemas the sources have now and catalogs
the result as a new entry. It prints the new entry name on stdout and the detail on stderr, including
an `Output:` line (`Output: unchanged`, `Output: currency string added`). **Read the `Output:` line
before moving aliases**: a rebase can change the output schema even when it succeeds.

```bash
xorq catalog rebase <alias> --dry-run          # prints the would-be hash and alias moves; exits 3
xorq catalog rebase <alias> --move-aliases     # new entry; every alias of the old one moves
xorq catalog rebase <alias> --only-alias prod  # move just this alias
xorq catalog rebase <alias> -a <new-alias>     # register another alias on the new entry
xorq catalog rebase <alias> --no-add --builds-dir <dir>   # write the build, don't catalog it; exits 3
```

No alias moves unless you ask. With no drift nothing is written: it prints the entry's own name and
exits 0. Rebase one entry at a time; a composed entry and the source under it are separate rebases.

**Run it on the entry's Python.** In 0.5.3 `rebase` runs in the current environment and refuses
(exit 1) an entry built on another Python minor: *<hash> was built on Python 3.13, this is 3.12*.
Rerun it with a Xorq on that Python, plus the source's backend extra, from any directory:

```bash
uv run --no-project --python 3.13 --with 'xorq[sqlite]>=0.5.3' xorq catalog -p <ledger> rebase <alias> …
```

Prefer that to `--ignore-venv-mismatch`. **Repair drift with `rebase`, not by rebuilding the entry by
hand:** only a rebase records the ancestor (`Rebased from:`) and keeps the recorded expression.
Rebuild only where rebase cannot: an exit-4 conflict `--rename` doesn't resolve, or a bundled DuckDB
table (section 6). **Never `remove` entries to tidy up**; an unused entry costs nothing, and the
history is the audit trail. Scratch aliases you made this session go with `remove-alias`.

| Exit | Meaning | Next step |
|---|---|---|
| 0 | rebased, no drift, or drift not ruled out (stderr says which) | run the alias |
| 3 | `--dry-run` / `--no-add` finished | rerun without the flag |
| 4 | conflict: an op reads a column the source lost | `--rename` (below) or rebuild by hand |
| 1 | refused (e.g. the entry was built on another Python minor) | rerun on the entry's Python (above) |
| 2 | a source unreachable, or invalid options | fix the connection / flags |
| 5 | the push to the remote failed | `xorq catalog sync` |

### A renamed column (`--rename`)

A renamed column looks like a removed one, so the rebase conflicts with exit 4 and lists what each
source lost and gained:

```text
orders: recorded columns gone: amt; live columns new: amount
if a gone column was renamed to a new one, --rename <source> <old> <new> maps it
```

Tell it which live column the old one became. `<source>` is the name `check-sources` prints:

```bash
xorq catalog rebase <alias> --move-aliases --rename orders amt amount
```

Every op still sees `amt`, so the entry's output schema is unchanged; later rebases of the result keep
following the rename. Rebase never guesses one.

### A replaced table or a refreshed file (`--swap`)

`--swap OLD NEW` points a source somewhere else, and always makes a new entry:

- a table: `--swap orders orders_v2` reads `orders_v2` on the same connection (add
  `--profile <name>` to move it onto another connection's profile);
- a bundled local file: OLD is its archive path, NEW the file to read now. The new entry carries
  NEW's bytes:

```bash
xorq catalog show <alias> --raw | grep read_path   # e.g. read_path: reads/bd9d3cf94fcc67c25c8a00c13524e18a.csv
xorq catalog rebase <alias> --swap reads/bd9d3cf94fcc67c25c8a00c13524e18a.csv /abs/new/data.csv \
  --move-aliases
```

A swap is refused beside another source that changed: rebase without `--swap` first, so each new entry
carries one kind of change. `--help` has the full rules.

## 9. Publish a new version under the same alias

When the *definition* changes (not the source), build the new version and move the alias onto it.
`catalog add -a` on an alias that already exists moves it to the new entry; the old entry keeps its
hash, so anyone who pinned the hash still gets the old answer:

```bash
xorq uv build --pep723 <script.py> --builds-dir builds_<x> --emit-build-path-to bp.txt
xorq catalog add "$(cat bp.txt)" -a <alias>
xorq catalog log                              # the add and the alias move
```

For a composed entry, rerun `xorq catalog compose … -a <alias>` with the new expression.

## 10. Pin and unpin caches

`pin` freezes an entry's caches (the `.cache()` points in its expression) into direct reads of the
cached files, as a new entry that serves the same rows whatever the sources do later; `unpin` is the
inverse. An entry with no `.cache()` has nothing to pin (you get the same entry back).

**From any directory: a PEP 723 script** (the BUILD-ADD primitive). `.ls.pin(ensure_materialized=True)`
runs the entry once if its caches are empty; `.ls.unpin()` reverses it:

```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["xorq[sqlite]>=0.5.3"]     # the extras the entry's backends need
# ///
from xorq.catalog.catalog import Catalog
cat = Catalog.from_repo_path("/abs/path/to/catalog")   # or Catalog.from_name("<name>")
expr = cat.get_catalog_entry("<alias>", maybe_alias=True).expr.ls.pin(ensure_materialized=True)
```

```bash
xorq uv build --pep723 pin_it.py --builds-dir builds_pin --emit-build-path-to bp.txt
xorq catalog add "$(cat bp.txt)" -a <alias>-pinned      # or -a <alias> to move the alias onto it
```

This yields the same entry hash as the CLI command below. If that entry is already catalogued, `add`
refuses with *already exists*; attach the alias with `xorq catalog add-alias <hash> <alias>` instead
(it moves an alias that points elsewhere).

**The CLI command** does the same in one step, but in 0.5.3 it builds a wheel from the **current
directory's project**, so it only works inside a project with `pyproject.toml` + `uv.lock` (elsewhere:
*cannot locate a pyproject.toml*):

```bash
xorq catalog pin <alias> -e -a <alias>-pinned     # -e: fill empty caches first, else refused
xorq catalog pin <alias> -e --move-aliases         # move the aliases (e.g. prod) onto it instead
xorq catalog unpin <alias>-pinned -a <alias>-live
```

Local reads are bundled by default (`--relocate-reads`), so a pinned entry runs from anywhere. Where
and how to place a cache in the first place is the `conventions` skill.

## Verify

```bash
xorq catalog -p <ledger> info                  # path, commit, remotes, entry and alias counts
xorq catalog -p <ledger> check                 # expect OK
xorq catalog -p <ledger> log                   # the add / alias / remove history
git -C <ledger> log --oneline origin/main -1   # the remote has your last change
xorq catalog -p <ledger> show <alias>          # after a rebase: "Rebased from: <old hash>"
xorq catalog -p <ledger> check-sources <alias> # expect exit 0
```

## Pitfalls (ledger-specific; shared ones are in the essentials)

- **Attach with `-u <ledger-url> -r .`, not `-n <name> -r . init`**: the latter writes a submodule URL
  teammates can't clone (section 3).
- **`-r` a second time** re-adds the submodule and fails; use `-p .xorq/catalogs/<name>`.
- **Detached HEAD** in a submodule refuses writes; `git -C <ledger> switch main`.
- **`check-sources` needs names**; pass `$(xorq catalog -p <ledger> list-aliases)` for all of them.
- **Local `file://` remotes and submodules**: git refuses to clone a file-transport submodule unless
  `-c protocol.file.allow=always`; use a real git URL for anything shared.
- **Moving aliases is opt-in.** A rebase without `--move-aliases` / `--only-alias` / `-a` leaves every
  alias on the old entry (stderr names them). Running the alias then still gives old results.
- **A rebase can change the output.** An added source column can flow through a `select *`-style
  expression into the output; read `Output:` before moving a production alias.
- **Composed entries and their source rebase separately.** Rebasing a downstream entry does not touch
  the source entry under it; run `check-sources` on both.
- **Runs in the current environment (0.5.3).** `rebase` refuses an entry built on another Python
  minor (rerun with `uv run --no-project --python <minor> --with 'xorq[<extra>]'`) and needs the
  source's backend extra (`xorq[postgres]`, …) where `xorq` runs.

## Arguments

`$ARGUMENTS`: where the ledger should live (project repo, team repo, personal) and its git remote, or
the entries and aliases to check, rebase, move or pin.
