# Xorq plugin for Claude

A Claude plugin for [Xorq](https://github.com/xorq-labs/xorq): build, version, run and maintain composable data expressions in a catalog (a ledger) from Claude Code, using the `xorq` CLI.

## Prerequisites

Xorq 0.5.3 or later, and [uv](https://docs.astral.sh/uv/) (builds and entries run in their own uv-managed environments):

```bash
uv tool install 'xorq[examples]>=0.5.3'
```

The `xorq` command must be on your `PATH`. If it isn't, the skills offer to create a project venv.

## Installation

### From the marketplace

```
/plugin marketplace add xorq-labs/claude-plugins
/plugin install xorq@xorq-plugins
```

### Local development

```bash
claude --plugin-dir ./xorq
```

## Skills

| Skill | Use it to |
|-------|-----------|
| `/xorq:conventions` | Decide how a task breaks into entries (sources, conformed, metric, answer), where caches go, and how aliases are named |
| `/xorq:ingest` | Bring raw data (CSV / Parquet / URL / DuckDB / SQLite / Postgres) into a catalog as `source` entries |
| `/xorq:composer` | Derive new entries from catalogued ones: inline code, unbound transforms, `catalog join` / `union` |
| `/xorq:catalog-explore` | Look without changing anything: entries, aliases, schemas, lineage, drift checks, history |
| `/xorq:ledger` | Set up and share ledgers as git repos (own repo, project submodule, named), and keep entries current: `check-sources`, `rebase`, alias moves, `pin` |
| `/xorq:ml` | Fit, version and run scikit-learn pipelines on catalogued data (`FittedPipeline`) |
| `/xorq:builder` | Round-trip `ExprBuilder` entries (fitted pipelines, custom builders) and write custom `TagHandler`s |
| `/xorq:diagnose` | Read run logs, confirm cache hits, and fix failed, slow or stale runs |

The generated catalog of skill descriptions is [skills/README.md](skills/README.md); regenerate it with the skill-developer checker (`check_skills.py xorq/skills --write-catalog`).

## Architecture

The plugin provides skills that guide Claude to use the `xorq` CLI via Bash. No MCP server is required — Claude invokes CLI commands directly.

```
Claude --skills--> xorq CLI --subprocess--> xorq engine
```

### Shared essentials

The plugin ships **no `CLAUDE.md`** — a plugin's root `CLAUDE.md` is never loaded into Claude's context. Instead, a **`SessionStart` hook** (`hooks/hooks.json`) prints `skills/_shared/essentials.md` into context once per session: one source of truth for the shared vocabulary (environment, catalog resolution, and the build→add / recover / verify idioms), present before any skill runs. It's the supported way to ship ambient plugin context — it fires on the plugin install alone, including in headless `claude -p`, so the e2e tests exercise the real mechanism. Deeper background lives in `skills/_shared/reference.md`, linked from the skills and read on demand.
