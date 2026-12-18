"""Contract tests for the `composer` skill's documented recipes (xorq/skills/composer/SKILL.md).

Drift alarm, NOT a re-test of xorq: it runs only the CLI surface the SKILL.md tells the agent
to run, so a version bump that changes these behaviors fails here and the skill must be updated.

Pins:
  - §A inline code   -> `compose <src> -c "…"` mints a `composed` entry; `show` reports
                        "Composed from"
  - §B transforms    -> an expression over `xo.table(...)` catalogs as `unbound_expr` and
                        applies via `compose <src> <transform>`
  - transform rule   -> a `source` entry passed as a transform is refused (*has no
                        UnboundTable*); the base repeated as its own transform is a no-op
  - schema rule      -> a transform whose `schema_in` isn't covered by the source fails,
                        naming the offending column
  - `--dry-run`      -> previews without cataloguing (claim: compose otherwise ALWAYS catalogs)

Source data is tests/data/customers.csv. `catalog add` builds a wheel of this project, so tests
run from the repo root in a wheel-buildable env; row checks use `--use-this-venv` (offline).
Verified against xorq 0.5.3.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
CSV = REPO / "tests" / "data" / "customers.csv"


def _run(xorq_bin: str, *args: object, timeout: int = 300, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = {**os.environ, **(env or {})}
    return subprocess.run(
        [xorq_bin, *map(str, args)], capture_output=True, text=True, timeout=timeout, env=full_env
    )


def _build_add(xorq_bin: str, tmp: Path, cat: Path, name: str, script: str, alias: str) -> None:
    (tmp / f"{name}.py").write_text(script)
    bp = tmp / f"bp_{name}.txt"
    r = _run(xorq_bin, "build", tmp / f"{name}.py",
             "--builds-dir", tmp / f"builds_{name}", "--emit-build-path-to", bp)
    assert r.returncode == 0, r.stderr
    # Essentials pitfall: compose merges the entries' bundles, so wheels of this project must be
    # byte-identical across `add`s — pin SOURCE_DATE_EPOCH for reproducible wheels, else
    # compose fails with "wheel collision".
    r = _run(xorq_bin, "catalog", "-p", cat, "add", bp.read_text().strip(), "-a", alias,
             env={"SOURCE_DATE_EPOCH": "0"})
    assert r.returncode == 0, r.stdout + r.stderr


def _kinds(xorq_bin: str, cat: Path) -> str:
    return _run(xorq_bin, "catalog", "-p", cat, "list", "--kind").stdout


@pytest.fixture(scope="module")
def compose_cat(xorq_bin: str, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A catalog with a `customers` source entry and a reusable `adults` transform.

    The transform is an expression over an UNBOUND table (schema only) whose columns are a
    subset of customers.csv — exactly the SKILL.md §B recipe.
    """
    if not CSV.exists():
        pytest.skip("missing tests/data/customers.csv")
    tmp = tmp_path_factory.mktemp("composer")
    cat = tmp / "cat"
    _run(xorq_bin, "catalog", "-p", cat, "init")
    _build_add(
        xorq_bin, tmp, cat, "source",
        f"import xorq.api as xo\nexpr = xo.deferred_read_csv({str(CSV)!r})\n",
        "customers",
    )
    _build_add(
        xorq_bin, tmp, cat, "transform",
        'import xorq.api as xo\n'
        't = xo.table({"age": "int64", "state": "string"}, name="t")\n'
        'expr = t.filter(t.age >= 18)\n',
        "adults",
    )
    return cat


def test_unbound_transform_catalogs_as_unbound_expr(xorq_bin: str, compose_cat: Path) -> None:
    """§B: an expression over `xo.table(...)` (schema only, no data) is kind `unbound_expr`."""
    assert "unbound_expr" in _kinds(xorq_bin, compose_cat)


def test_inline_code_mints_composed_entry(xorq_bin: str, compose_cat: Path) -> None:
    """§A: `compose <src> -c "source.<op>…"` builds AND catalogs a `composed` entry in one step;
    `show` reports its provenance ("Composed from")."""
    r = _run(
        xorq_bin, "catalog", "-p", compose_cat, "compose", "customers",
        "-c", "source.filter(source.age > 40).select('customer_id', 'age')",
        "-a", "older",
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "composed" in _kinds(xorq_bin, compose_cat)
    show = _run(xorq_bin, "catalog", "-p", compose_cat, "show", "older").stdout
    assert "Composed from" in show, show


def test_transform_entry_applies_to_compatible_source(xorq_bin: str, compose_cat: Path) -> None:
    """§B: `compose <src> <transform>` applies the unbound transform (the source's columns are
    a superset of the transform's schema_in) and the result runs."""
    r = _run(xorq_bin, "catalog", "-p", compose_cat, "compose", "customers", "adults",
             "-a", "adult-customers")
    assert r.returncode == 0, r.stdout + r.stderr
    r = _run(xorq_bin, "catalog", "-p", compose_cat, "run", "adult-customers",
             "--use-this-venv", "-o", "-", "-f", "json", "--limit", "3")
    assert r.returncode == 0, r.stderr
    rows = [json.loads(l) for l in r.stdout.splitlines() if l.strip().startswith("{")]
    assert rows and all(row["age"] >= 18 for row in rows), rows


def test_source_entry_as_transform_is_refused(xorq_bin: str, compose_cat: Path, tmp_path: Path) -> None:
    """Pitfall: transforms must be `unbound_expr`. A different `source` entry passed as a
    transform is refused with *has no UnboundTable* and catalogs nothing."""
    txn = REPO / "tests" / "data" / "transactions.csv"
    _build_add(xorq_bin, tmp_path, compose_cat, "txn",
               f"import xorq.api as xo\nexpr = xo.deferred_read_csv({str(txn)!r})\n", "transactions")
    r = _run(xorq_bin, "catalog", "-p", compose_cat, "compose", "customers", "transactions",
             "-a", "bad-transform")
    assert r.returncode != 0, r.stdout + r.stderr
    assert "has no UnboundTable" in r.stdout + r.stderr
    assert "bad-transform" not in _run(xorq_bin, "catalog", "-p", compose_cat, "list-aliases").stdout


def test_base_repeated_as_transform_is_a_noop(xorq_bin: str, compose_cat: Path) -> None:
    """The one exception the skill names: the base entry repeated as its own transform is
    accepted and the result is the source unchanged."""
    r = _run(xorq_bin, "catalog", "-p", compose_cat, "compose", "customers", "customers",
             "-a", "noop-transform")
    assert r.returncode == 0, r.stdout + r.stderr
    rows = _run(xorq_bin, "catalog", "-p", compose_cat, "run", "noop-transform",
                "--use-this-venv", "-o", "-", "-f", "json", "--limit", "2")
    got = [json.loads(l) for l in rows.stdout.splitlines() if l.strip().startswith("{")]
    assert got and set(got[0]) == {"customer_id", "name", "age", "state", "signup_date", "tier"}, got


def test_schema_mismatch_names_the_offending_column(xorq_bin: str, tmp_path_factory: pytest.TempPathFactory, compose_cat: Path) -> None:
    """§B schema rule: a transform whose `schema_in` has a column the source lacks fails,
    and the error lists the offending column."""
    tmp = tmp_path_factory.mktemp("mismatch")
    _build_add(
        xorq_bin, tmp, compose_cat, "mismatch",
        'import xorq.api as xo\n'
        't = xo.table({"no_such_column": "float64"}, name="t")\n'
        'expr = t.filter(t.no_such_column > 0)\n',
        "mismatched",
    )
    r = _run(xorq_bin, "catalog", "-p", compose_cat, "compose", "customers", "mismatched",
             "-a", "boom")
    assert r.returncode != 0, r.stdout
    assert "no_such_column" in (r.stdout + r.stderr), r.stdout + r.stderr


def test_dry_run_previews_without_cataloguing(xorq_bin: str, compose_cat: Path) -> None:
    """`--dry-run` previews the plan + result schema; no new entry lands (compose otherwise
    always catalogs)."""
    before = _kinds(xorq_bin, compose_cat)
    r = _run(
        xorq_bin, "catalog", "-p", compose_cat, "compose", "customers",
        "-c", "source.select('customer_id')", "-a", "never-lands", "--dry-run",
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert _kinds(xorq_bin, compose_cat) == before, "dry-run must not add an entry"


def test_join_and_union_catalog_expr_entries(xorq_bin: str, compose_cat: Path) -> None:
    """§C: `catalog join` / `catalog union` build and catalog an `expr` entry in one step (no
    build script). Their `composed_from` does not name their own inputs: it only carries what a
    composed input was itself composed from (here `customers`, via `by-state`), so the skills
    point at `lineage` for their provenance."""
    c = ("catalog", "-p", compose_cat)
    # reproducible wheels, as in _build_add: join composes the entries' bundles
    r = _run(xorq_bin, *c, "compose", "customers", "-c",
             "source.group_by('state').agg(n=source.customer_id.count())", "-a", "by-state",
             env={"SOURCE_DATE_EPOCH": "0"})
    assert r.returncode == 0, r.stdout + r.stderr
    r = _run(xorq_bin, *c, "join", "customers", "by-state", "--on", "state", "--how", "left",
             "-a", "customers-with-n", env={"SOURCE_DATE_EPOCH": "0"})
    assert r.returncode == 0, r.stdout + r.stderr
    rows = _run(xorq_bin, *c, "run", "customers-with-n", "--use-this-venv",
                "-o", "-", "-f", "json", "--limit", "3").stdout
    got = [json.loads(l) for l in rows.splitlines() if l.strip().startswith("{")]
    assert got and "n" in got[0] and "age" in got[0], got

    r = _run(xorq_bin, *c, "union", "customers", "customers", "-a", "doubled", env={"SOURCE_DATE_EPOCH": "0"})
    assert r.returncode == 0, r.stdout + r.stderr

    meta = lambda a: json.loads(_run(xorq_bin, *c, "show", a, "--json").stdout)["expr_metadata"]
    assert meta("customers-with-n")["kind"] == "expr" and meta("doubled")["kind"] == "expr"
    joined_from = {e["alias"] for e in meta("customers-with-n").get("composed_from") or []}
    assert "by-state" not in joined_from, joined_from
    assert meta("by-state")["composed_from"][0]["alias"] == "customers"


def test_cache_in_code_needs_deferred_columns(xorq_bin: str, compose_cat: Path) -> None:
    """Pitfall: after `.cache()` inside `-c`, `source.<col>` belongs to the uncached relation;
    `xo._.<col>` works."""
    c = ("catalog", "-p", compose_cat, "compose", "customers")
    bad = _run(xorq_bin, *c, "-c", "source.cache().group_by('state').agg(n=source.customer_id.count())",
               "-a", "bad-cache")
    assert bad.returncode != 0 and "another relation" in bad.stdout + bad.stderr
    good = _run(xorq_bin, *c, "-c", "source.cache().group_by('state').agg(n=xo._.customer_id.count())",
                "-a", "good-cache")
    assert good.returncode == 0, good.stdout + good.stderr
