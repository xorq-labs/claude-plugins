"""Contract tests for the `builder` skill's documented recipes (xorq/skills/builder/SKILL.md).

Drift check, NOT a re-test of xorq: it pins what the SKILL.md tells the agent about builder
entries. (xorq's own builder internals are exercised by xorq's own test_builders.py.)

Uses tests/data/slice_builder.py as the builder fixture: a custom TagHandler registered on import
(in-process, no entry point), over tests/data/products.csv.

Pins:
  - §B/§C  -> a tagged expression catalogued while its handler is registered is kind
              `expr_builder`, and `show` reports the sidecar metadata (captured at add time)
  - §A     -> in-process, `entry.expr.ls.builder` recovers the live object, whose own API builds
              a new expression
  - pitfall -> without an entry point, a separate `catalog run -c 'source.ls.builder…'` process
              can't find the handler: "No builder tags found"

Verified against xorq 0.5.3.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

import pytest
import xorq.api as xo
from xorq.catalog.catalog import Catalog

REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "tests" / "data"
CSV = DATA / "products.csv"

# the fixture registers its TagHandler on import, in this process only (no entry point)
sys.path.insert(0, str(DATA))
sb = importlib.import_module("slice_builder")


def _run(xorq_bin: str, *args: object, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        [xorq_bin, *map(str, args)], capture_output=True, text=True, timeout=timeout, cwd=REPO
    )


@pytest.fixture(scope="module")
def builder_entry(tmp_path_factory: pytest.TempPathFactory) -> tuple:
    """Build a first-3 TextSlice, catalog it in-process; return (catalog, alias, entry)."""
    if not CSV.exists():
        pytest.skip("missing tests/data/products.csv")
    tmp = tmp_path_factory.mktemp("builder")
    cat = Catalog.from_repo_path(tmp / "cat", init=True)
    first3 = sb.TextSlice(xo.deferred_read_csv(str(CSV)), "product_id", which="first", n=3).build()
    cat.add(first3, aliases=("pid-first3",))
    return tmp / "cat", "pid-first3", cat.get_catalog_entry("pid-first3", maybe_alias=True)


def test_tagged_build_is_expr_builder_with_sidecar(xorq_bin: str, builder_entry: tuple) -> None:
    cat, alias, _ = builder_entry
    kinds = _run(xorq_bin, "catalog", "-p", cat, "list", "--kind").stdout
    assert "expr_builder" in kinds, kinds
    show = _run(xorq_bin, "catalog", "-p", cat, "show", alias).stdout
    assert "Expression Builder" in show and "text_slice" in show, show


def test_in_process_recover_builds_new_expr(builder_entry: tuple) -> None:
    _, _, entry = builder_entry
    builder = entry.expr.ls.builder
    assert type(builder).__name__ == "TextSlice" and builder.which == "first"
    df = builder.with_which("last").build().execute()
    assert (df["slice"] == df["product_id"].str[-3:]).all(), df.head()


def test_cli_recover_needs_an_entry_point(xorq_bin: str, builder_entry: tuple) -> None:
    cat, alias, _ = builder_entry
    r = _run(xorq_bin, "catalog", "-p", cat, "run", alias, "--use-this-venv",
             "-c", "source.ls.builder", "-o", "-", "-f", "csv", "--limit", "2")
    assert r.returncode != 0
    assert "No builder tags found" in r.stdout + r.stderr, r.stdout + r.stderr
