# /// script
# requires-python = ">=3.11"
# dependencies = ["xorq>=0.5.3", "scikit-learn", "pandas", "pyarrow", "numpy"]
# ///
"""Mixed numeric + categorical features with nulls and a rare positive class.

Feature engineering happens in the expression (deferred). The engineered table is
cached before the split so train and test share one concrete schema, then a
ColumnTransformer (impute + scale / impute + one-hot) feeds a class-weighted
HistGradientBoostingClassifier. Imbalanced targets are scored with f1 and
average_precision, not accuracy alone.

Run: uv run column_transformer.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline as SklearnPipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

import xorq.api as xo
from xorq.api import _
from xorq.caching import ParquetSnapshotCache
from xorq.expr.ml import Pipeline, train_test_splits

NUMERIC = ("age", "balance", "contact_hour")
CATEGORICAL = ("plan", "region")
FEATURES = NUMERIC + CATEGORICAL
TARGET = "churned"


def write_customers(path: Path, n: int = 4000) -> Path:
    rng = np.random.default_rng(0)
    df = pd.DataFrame({
        "id": np.arange(n),
        "age": rng.integers(18, 80, n).astype(float),
        "balance": rng.normal(1000, 400, n),
        "contacted_at": pd.Timestamp("2024-01-01")
        + pd.to_timedelta(rng.integers(0, 365 * 24, n), unit="h"),
        "plan": rng.choice(["basic", "plus", "pro"], n),
        "region": rng.choice(["north", "south", "east", "west"], n),
    })
    df.loc[rng.random(n) < 0.05, "age"] = np.nan          # some missing numerics
    df.loc[rng.random(n) < 0.05, "region"] = None         # some missing categories
    risk = (df["plan"] == "basic") * 1.5 - df["balance"] / 600 + rng.normal(0, 0.7, n)
    df["status"] = np.where(risk > 0.6, "closed", "open")  # roughly 10% positive
    df.to_parquet(path, index=False)
    return path


tmp = Path(tempfile.mkdtemp())
raw = xo.deferred_read_parquet(write_customers(tmp / "customers.parquet"))

engineered = raw.mutate(
    contact_hour=_.contacted_at.hour(),
    churned=(_.status == "closed").cast("int64"),
).select("id", *FEATURES, TARGET)
# A parquet round trip pins every derived column to one concrete type before the
# split; the fit UDF's signature is taken from the training split's types.
engineered = engineered.cache(ParquetSnapshotCache.from_kwargs())

train, test = train_test_splits(engineered, test_sizes=(0.8, 0.2), unique_key="id", random_seed=42)

preprocessor = ColumnTransformer([
    ("num", SklearnPipeline([
        ("impute", SimpleImputer(strategy="median")),
        ("scale", StandardScaler()),
    ]), list(NUMERIC)),
    ("cat", SklearnPipeline([
        ("impute", SimpleImputer(strategy="constant", fill_value="missing")),
        ("onehot", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
    ]), list(CATEGORICAL)),
])
sk = SklearnPipeline([
    ("prep", preprocessor),
    ("clf", HistGradientBoostingClassifier(class_weight="balanced", max_depth=4, random_state=42)),
])
fitted = Pipeline.from_instance(sk).fit(train, features=FEATURES, target=TARGET)

predictions = fitted.predict(test, name="predicted")
positive_rate = engineered.aggregate(positive_rate=_.churned.mean())
f1_expr = fitted.score_expr(test, scorer="f1")
pr_auc_expr = fitted.score_expr(test, scorer="average_precision")
accuracy_expr = fitted.score_expr(test, scorer="accuracy")


def show(line: str) -> None:
    sys.stdout.write(f"{line}\n")


if __name__ == "__main__":
    show(positive_rate.execute().to_string(index=False))
    show(predictions.limit(5).execute().to_string(index=False))
    show(f"accuracy           {accuracy_expr.execute():.4f}  (misleading on its own)")
    show(f"f1                 {f1_expr.execute():.4f}")
    show(f"average_precision  {pr_auc_expr.execute():.4f}")
