# The decomposition table

The one artifact the `conventions` skill requires before the first compose, script or build. Write
it in the reply or the plan, never only in a markdown file in the repo, and keep it current as
aliases land. The SKILL.md columns are the minimum; the template below splits Cache and Params and
adds Consumers.

## Contents

- The template
- How to fill each column
- Before building, check

## The template

| # | Layer | Alias | Unit | Reads | Command | Cache | Params | Consumers |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | source | `source-<dataset>` | source entry | the file / URL / table | `uv build` → `catalog add` | none | none | 3 |
| 2 | source | `source-<dataset-2>` | source entry | … | same | none | none | 3 |
| 3 | conformed | `<a>-<b>-by-<grain>` | build-script entry (or `catalog join` when keys already match) | 1, 2 | `uv build` → `catalog add` | crossing cache per local load | none | 4, chart |
| 4 | metric | `<measure>-by-<grain>` | compose | 3 | `catalog compose` | `run-cached` once | none | 5, chart |
| 5 | answer | `<measure>-<subjects>-<basis>` | compose | 4 | `catalog compose` | none | none (window as a literal, in the alias) | the reply |

## How to fill each column

- **Layer**: source / conformed / metric / answer. An entry that fits two layers is two rows. A
  metric row carries raw measures; rounding, ×100 and `*_pct` go on the answer row or in the prose.
- **Alias**: measure + subjects + basis. Write the final name here; if you cannot name the row, it is
  not one concept yet.
- **Unit**: source entry / compose / unbound transform / build-script entry. "Compose" unless a
  script is needed; "unbound" only when it earns it.
- **Reads**: the row numbers of its inputs. A row that reads a higher layer than its own is
  misplaced. A row that reads nothing but is not a source is a hand-typed value: forbidden.
- **Command**: the exact chain. A compose row is one `xorq catalog compose`; a script row is
  `xorq uv build --pep723` → `xorq catalog add` (→ `add-alias` when the entry already exists).
- **Cache**: `none`, `crossing cache` (local load in a script), `run-cached once` (a shared
  rollup), or a stated reason ([caching.md](caching.md)). Never on a source row.
- **Params**: `xo.param` names, each with a default, only on a terminal `report` row nothing
  composes over. Never on a source, conformed, metric or answer row.
- **Consumers**: later rows, a chart, the reply, the next task. A conformed or metric row with one
  consumer is a candidate to fold; a row with none is scratch.

## Before building, check

1. Every dataset is a `source-*` row or an existing alias whose recipe you read (`xorq catalog show
   <alias> --raw`); on a repeat run most rows already exist.
2. Rows are built top to bottom; each one is run (`xorq catalog run <alias> -o - -f csv --limit 5`,
   or `run-cached` where the Cache column says so) before the row that reads it is built.
3. Decisions the data cannot settle (the population basis, the year, the tie rule) are asked before
   the metric row is built.
4. The figures the reply states are cells of answer rows, each named by alias and entry hash and
   re-run with `xorq catalog run <alias> -o - -f csv`.
