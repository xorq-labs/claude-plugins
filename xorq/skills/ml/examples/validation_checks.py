# /// script
# requires-python = ">=3.11"
# dependencies = ["xorq>=0.5.3", "scikit-learn", "pandas", "pyarrow", "numpy"]
# ///
"""Validation checks as engine-emitted columns, never hand arithmetic.

Uses sklearn's bundled breast-cancer data (no network) plus one planted leaky
feature, fits on split == 0, predicts over every row, then emits:
  1. train vs holdout accuracy in one group_by (over/under-fit gap),
  2. the majority-class baseline the holdout must beat,
  3. train/test contamination (keys present in both splits; expect 0),
  4. a single-feature leakage screen in ONE long-format expression,
  5. a temporal check (does training data postdate test data?),
  6. recovery of the live FittedPipeline from the prediction expr (.ls.builder).

Run: uv run validation_checks.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np
from sklearn.datasets import load_breast_cancer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline as SklearnPipeline
from sklearn.preprocessing import StandardScaler

import xorq.api as xo
from xorq.api import _
from xorq.expr.ml import Pipeline

TARGET = "malignant"
BASE_FEATURES = ("mean_radius", "mean_texture", "mean_smoothness", "mean_symmetry")
FEATURES = (*BASE_FEATURES, "leaky_score")


def write_data(path: Path) -> Path:
    raw = load_breast_cancer(as_frame=True).frame
    df = raw[["mean radius", "mean texture", "mean smoothness", "mean symmetry"]].copy()
    df.columns = list(BASE_FEATURES)
    df[TARGET] = 1 - raw["target"]                      # 1 = malignant
    rng = np.random.default_rng(0)
    df["leaky_score"] = df[TARGET] + rng.normal(0, 0.05, len(df))  # planted leak
    df.insert(0, "id", range(len(df)))
    df["event_day"] = np.arange(len(df))                # stand-in timestamp
    df.to_parquet(path, index=False)
    return path


tmp = Path(tempfile.mkdtemp())
source = xo.deferred_read_parquet(write_data(tmp / "cancer.parquet"))
tagged = source.mutate(
    split=xo.calc_split_column(source, unique_key="id", test_sizes=(0.8, 0.2), random_seed=42)
)
train = tagged.filter(_.split == 0)
test = tagged.filter(_.split == 1)

sk = SklearnPipeline([("scale", StandardScaler()), ("clf", LogisticRegression(random_state=0))])
fitted = Pipeline.from_instance(sk).fit(train, features=FEATURES, target=TARGET)
predictions = fitted.predict(tagged, name="predicted")   # keeps id, target, event_day, split

# 1. train vs holdout metric, emitted by the engine
by_split = predictions.group_by("split").aggregate(
    n=_.count(), accuracy=(_[TARGET] == _.predicted).mean()
).order_by("split")

# 2. majority-class baseline from the TRAINING split
baseline = train.aggregate(positive_share=_[TARGET].mean()).mutate(
    majority_share=xo.greatest(_.positive_share, 1 - _.positive_share)
)

# 3. contamination: a key in both splits
contamination = (
    predictions.group_by("id").aggregate(n_splits=_.split.nunique())
    .filter(_.n_splits > 1).count().name("keys_in_both_splits").as_table()
)

# 4. leakage screen: every feature in one long-format expression, grouped by feature
screen = (
    train.select(TARGET, *FEATURES)
    .pivot_longer(list(FEATURES), names_to="feature", values_to="value")
    .group_by("feature")
    .aggregate(abs_corr=_.value.corr(_[TARGET].cast("float64")).abs())
    .order_by(_.abs_corr.desc())
)

# 5. temporal: with a hash split, training rows postdate test rows (fine only for
#    non-temporal data; for time-ordered data split on time instead)
temporal = tagged.aggregate(
    max_train_day=_.event_day.max(where=_.split == 0),
    min_test_day=_.event_day.min(where=_.split == 1),
)

# 6. the prediction expr carries the model: recover it and read its training data
recovered = predictions.ls.builder
recovered_train_rows = recovered.expr.count()


def show(line: str) -> None:
    sys.stdout.write(f"{line}\n")


if __name__ == "__main__":
    show(by_split.execute().to_string(index=False))
    show(baseline.execute().to_string(index=False))
    show(contamination.execute().to_string(index=False))
    show(screen.execute().to_string(index=False))
    show(temporal.execute().to_string(index=False))
    show(f"recovered {type(recovered).__name__}; trained on {recovered_train_rows.execute()} rows")
