# /// script
# requires-python = ">=3.11"
# dependencies = ["xorq>=0.5.3", "scikit-learn", "pandas", "pyarrow"]
# ///
"""Deferred classification end to end: split column, fit, predict, score.

Writes sklearn's bundled iris data to a local parquet file (no network), then:
  1. carries the train/test split as an integer COLUMN (calc_split_column),
  2. fits a wrapped sklearn pipeline on split == 0 only,
  3. predicts over the whole tagged table so both splits survive on the output,
  4. scores three ways: pure-Ibis aggregate columns, score_expr, deferred_sklearn_metric.

Nothing trains until an expression is executed.
Run: uv run classification_metrics.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from sklearn.datasets import load_iris
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, f1_score, roc_auc_score
from sklearn.pipeline import Pipeline as SklearnPipeline
from sklearn.preprocessing import StandardScaler

import xorq.api as xo
from xorq.api import _
from xorq.expr.ml import Pipeline, deferred_sklearn_metric

COLUMNS = ("sepal_length", "sepal_width", "petal_length", "petal_width")
FEATURES = ("sepal_length", "sepal_width")  # the two sepal columns keep the task non-trivial
TARGET = "species"


def write_iris(path: Path) -> Path:
    df = load_iris(as_frame=True).frame
    df.columns = [*COLUMNS, TARGET]
    df[TARGET] = df[TARGET].map(dict(enumerate(("setosa", "versicolor", "virginica"))))
    df.insert(0, "id", range(len(df)))
    df.to_parquet(path, index=False)
    return path


tmp = Path(tempfile.mkdtemp())
source = xo.deferred_read_parquet(write_iris(tmp / "iris.parquet"))

# split is int64: 0 = train (0.8), 1 = test (0.2), hashed from the unique key
tagged = source.mutate(
    split=xo.calc_split_column(source, unique_key="id", test_sizes=(0.8, 0.2), random_seed=42)
)
train = tagged.filter(_.split == 0)
test = tagged.filter(_.split == 1)

sk = SklearnPipeline([
    ("scaler", StandardScaler()),
    ("clf", RandomForestClassifier(n_estimators=50, random_state=42)),
])
fitted = Pipeline.from_instance(sk).fit(train, features=FEATURES, target=TARGET)

# predict drops the feature columns and keeps the rest (id, species, split)
predictions = fitted.predict(tagged, name="predicted")
proba = fitted.predict_proba(test, name="proba")

# 1. pure-Ibis metric columns: the engine computes them, no sklearn UDF needed to re-run
per_split = predictions.group_by("split").aggregate(
    n=_.count(),
    accuracy=(_.species == _.predicted).mean(),
).order_by("split")

# 2. score_expr takes a registered sklearn scorer name
accuracy_expr = fitted.score_expr(test, scorer="accuracy")

# 3. deferred_sklearn_metric applies any sklearn metric function to a prediction column
test_predictions = predictions.filter(_.split == 1)
f1_expr = deferred_sklearn_metric(
    expr=test_predictions, target=TARGET, pred="predicted", metric=f1_score,
    metric_kwargs={"average": "macro"},
)
acc_metric_expr = deferred_sklearn_metric(
    expr=test_predictions, target=TARGET, pred="predicted", metric=accuracy_score,
)
auc_expr = deferred_sklearn_metric(
    expr=proba, target=TARGET, pred="proba", metric=roc_auc_score,
    metric_kwargs={"multi_class": "ovr"},
)

importances = fitted.feature_importances(test)  # one row, one list-valued column


def show(line: str) -> None:
    sys.stdout.write(f"{line}\n")


if __name__ == "__main__":
    show(per_split.execute().to_string(index=False))
    show(f"score_expr accuracy:       {accuracy_expr.execute():.4f}")
    show(f"deferred accuracy:         {acc_metric_expr.execute():.4f}")
    show(f"deferred f1 (macro):       {f1_expr.execute():.4f}")
    show(f"deferred roc_auc (ovr):    {auc_expr.execute():.4f}")
    values = importances.execute()["feature_importances"].iloc[0]
    for feature, value in zip(FEATURES, values):
        show(f"  importance {feature:13s} {value:.4f}")
