# /// script
# requires-python = ">=3.11"
# dependencies = ["xorq>=0.5.3", "scikit-learn", "pandas", "pyarrow"]
# ///
"""Deferred cross-validation with deferred_cross_val_score.

deferred_cross_val_score takes the UNFITTED xorq Pipeline and fits once per fold.
Three cv forms:
  - int cv: hash-based folds (random_seed controls the hash), so per-fold scores
    differ from sklearn's index-based KFold while the mean lands close;
  - an sklearn splitter (StratifiedKFold): rows are put in a deterministic hash
    order first, then the splitter runs;
  - TimeSeriesSplit: needs order_by= naming the time column (expanding windows).
Nothing runs until .execute(); .fold_expr exposes the fold assignment as columns
fold_0..fold_k (0 = unused, 1 = train, 2 = test).

Run: uv run cross_validation.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pandas as pd
from sklearn.datasets import make_classification
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, TimeSeriesSplit
from sklearn.pipeline import Pipeline as SklearnPipeline
from sklearn.preprocessing import StandardScaler

import xorq.api as xo
from xorq.expr.ml import Pipeline, deferred_cross_val_score

SEED = 42
FEATURES = tuple(f"f{i}" for i in range(8))
TARGET = "target"


def write_data(path: Path) -> Path:
    X, y = make_classification(n_samples=600, n_features=len(FEATURES), n_informative=4, random_state=SEED)
    df = pd.DataFrame(X, columns=list(FEATURES)).assign(target=y, t=range(len(y)))
    df.to_parquet(path, index=False)
    return path


tmp = Path(tempfile.mkdtemp())
data = xo.deferred_read_parquet(write_data(tmp / "cv.parquet"))

pipeline = Pipeline.from_instance(SklearnPipeline([
    ("scale", StandardScaler()),
    ("clf", LogisticRegression(random_state=SEED, max_iter=1000)),
]))

cv_int = deferred_cross_val_score(pipeline, data, FEATURES, TARGET, cv=5, random_seed=SEED)
cv_stratified = deferred_cross_val_score(
    pipeline, data, FEATURES, TARGET,
    cv=StratifiedKFold(n_splits=5, shuffle=True, random_state=SEED),
    scoring="f1", random_seed=SEED,
)
cv_time = deferred_cross_val_score(
    pipeline, data, FEATURES, TARGET, cv=TimeSeriesSplit(n_splits=4), order_by="t",
)


def show(line: str) -> None:
    sys.stdout.write(f"{line}\n")


if __name__ == "__main__":
    for label, cv in (("int cv=5 (accuracy)", cv_int),
                      ("StratifiedKFold (f1)", cv_stratified),
                      ("TimeSeriesSplit (accuracy)", cv_time)):
        scores = cv.execute()
        show(f"{label:28s} mean={scores.mean():.4f} std={scores.std():.4f} folds={scores.round(3).tolist()}")
    folds = cv_time.fold_expr.execute()
    fold_cols = [c for c in folds.columns if c.startswith("fold_")]
    for col in fold_cols:
        counts = folds[col].value_counts().to_dict()
        show(f"  {col}: train={counts.get(1, 0)} test={counts.get(2, 0)} unused={counts.get(0, 0)}")
