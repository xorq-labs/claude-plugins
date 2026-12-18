"""Contract tests for the `ml` skill's documented recipes (xorq/skills/ml/SKILL.md).

Drift alarm, NOT a re-test of xorq's ML internals: it runs only the CLI + script surface the
SKILL.md tells the agent to run, so a version bump that changes these behaviors fails here and
the skill must be updated.

Pins:
  - §A fit + BUILD-ADD -> a PEP 723 script built with `xorq uv build --pep723`; the split is a
                          column, the fit is on split == 0 and cached, and
                          `expr = fitted.predict(...)` is already builder-tagged; the entry
                          is kind `expr_builder` and `show` reports a fitted_pipeline builder
  - §B RECOVER         -> `run -c 'source.ls.builder.predict(xo.deferred_read_csv(...))'`
                          recovers the live FittedPipeline and predicts on new data -> rows

Source data is tests/data/customers.csv (numeric `age` feature, categorical `tier` target —
fit over a resolvable absolute-path deferred read, seeded estimator, exactly as the skill
prescribes). The PEP 723 header lets `xorq uv build --pep723` resolve the build's own
dependencies, so `catalog add` needs no surrounding project. The header pins scikit-learn to
this env's version because the round-trip uses `--use-this-venv`: estimator params are captured
per sklearn version, and a newer build-time sklearn (1.10's LogisticRegression `alpha`) fails to
reconstruct under an older local one.
Verified against xorq 0.5.3.+ scikit-learn 1.9.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

sklearn = pytest.importorskip("sklearn")

REPO = Path(__file__).resolve().parent.parent
CSV = REPO / "tests" / "data" / "customers.csv"

# SKILL.md §A: wrap an sklearn pipeline, fit over a deferred read, bind the predict expr.
FIT_SCRIPT = """# /// script
# requires-python = ">=3.11"
# dependencies = ["xorq>=0.5.3", "scikit-learn=={sklearn_version}"]
# ///
import xorq.api as xo
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline as SklearnPipeline
from sklearn.preprocessing import StandardScaler
from xorq.caching import ParquetCache
from xorq.expr.ml import Pipeline

source = xo.deferred_read_csv({csv!r})
tagged = source.mutate(
    split=xo.calc_split_column(source, unique_key="customer_id", test_sizes=(0.8, 0.2), random_seed=42)
)
sk = SklearnPipeline([("scaler", StandardScaler()),
                      ("clf", LogisticRegression(random_state=0))])
fitted = Pipeline.from_instance(sk).fit(
    tagged.filter(xo._.split == 0), features=("age",), target="tier",
    cache=ParquetCache.from_kwargs(),
)
expr = fitted.predict(tagged, name="predicted")   # already builder-tagged -> kind: expr_builder
"""


def _run(xorq_bin: str, *args: object, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        [xorq_bin, *map(str, args)], capture_output=True, text=True, timeout=timeout
    )


@pytest.fixture(scope="module")
def fitted_entry(xorq_bin: str, tmp_path_factory: pytest.TempPathFactory) -> tuple:
    """Build the §A fit script and add it once; return (catalog, alias)."""
    if not CSV.exists():
        pytest.skip("missing tests/data/customers.csv")
    tmp = tmp_path_factory.mktemp("ml")
    (tmp / "fit_pipeline.py").write_text(FIT_SCRIPT.format(csv=str(CSV), sklearn_version=sklearn.__version__))
    bp = tmp / "bp.txt"
    r = _run(xorq_bin, "uv", "build", "--pep723", tmp / "fit_pipeline.py",
             "--builds-dir", tmp / "builds_ml", "--emit-build-path-to", bp)
    assert r.returncode == 0, r.stderr
    cat = tmp / "cat"
    _run(xorq_bin, "catalog", "-p", cat, "init")
    r = _run(xorq_bin, "catalog", "-p", cat, "add", bp.read_text().strip(), "-a", "tier-model")
    assert r.returncode == 0, r.stdout + r.stderr
    return cat, "tier-model"


def test_fitted_predict_build_is_expr_builder(xorq_bin: str, fitted_entry: tuple) -> None:
    """§A: the predict expr is already tagged, so BUILD-ADD mints kind `expr_builder` and
    `show` reports a fitted_pipeline builder (the skill's Verify expectation)."""
    cat, alias = fitted_entry
    kinds = _run(xorq_bin, "catalog", "-p", cat, "list", "--kind").stdout
    assert "expr_builder" in kinds, kinds
    show = _run(xorq_bin, "catalog", "-p", cat, "show", alias).stdout
    assert "Expression Builder" in show, show
    assert "fitted_pipeline" in show, show


def test_recover_predicts_on_new_data(xorq_bin: str, fitted_entry: tuple) -> None:
    """§B (RECOVER): `run -c 'source.ls.builder.predict(...)'` recovers the live
    FittedPipeline and predicts on new data -> prediction rows."""
    cat, alias = fitted_entry
    r = _run(
        xorq_bin, "catalog", "-p", cat, "run", alias, "--use-this-venv",
        "-c", f"source.ls.builder.predict(xo.deferred_read_csv({str(CSV)!r}))",
        "-o", "-", "-f", "json", "--limit", "5",
    )
    assert r.returncode == 0, r.stdout + r.stderr
    rows = [json.loads(l) for l in r.stdout.splitlines() if l.strip().startswith("{")]
    assert rows, r.stdout + r.stderr
    # the prediction column carries tier labels from the training data
    assert all(isinstance(row.get("predict"), str) for row in rows), rows
