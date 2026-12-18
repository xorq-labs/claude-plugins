# ML patterns (depth for the ml skill)

Patterns beyond the core fit, predict and catalog flow in [SKILL.md](../SKILL.md). Every snippet
assumes `import xorq.api as xo` and `from xorq.expr.ml import Pipeline`, and was run against
Xorq 0.5.3 with scikit-learn 1.9.

## Contents

- Fit over a catalogued source
- ColumnTransformer and imbalanced targets
- Clustering
- Cache and pin
- Low-level deferred fit helpers
- Comparing models

## Fit over a catalogued source

When the training data is already an entry, load it in the fit script instead of re-reading the file.
The fit entry then carries its upstream, and RECOVER works the same way:

```python
from xorq.catalog.catalog import Catalog

catalog = Catalog.from_repo_path("/abs/path/to/catalog")   # the directory you pass as -p
source = catalog.load("iris-source")
tagged = source.mutate(
    split=xo.calc_split_column(source, unique_key="id", test_sizes=(0.8, 0.2), random_seed=42)
)
fitted = Pipeline.from_instance(sk).fit(
    tagged.filter(xo._.split == 0), features=("sepal_length", "petal_length"), target="species",
    cache=ParquetCache.from_kwargs(),
)
expr = fitted.predict(tagged, name="predicted")
```

Use an absolute catalog path. Build and add with the same `xorq uv build --pep723` / `xorq catalog add` pair as SKILL.md §A.

## ColumnTransformer and imbalanced targets

Mixed numeric and categorical inputs with nulls go through one `ColumnTransformer` step; a rare
positive class gets `class_weight="balanced"`. Full runnable version:
[examples/column_transformer.py](../examples/column_transformer.py).

```python
preprocessor = ColumnTransformer([
    ("num", SklearnPipeline([("impute", SimpleImputer(strategy="median")),
                             ("scale", StandardScaler())]), list(NUMERIC)),
    ("cat", SklearnPipeline([("impute", SimpleImputer(strategy="constant", fill_value="missing")),
                             ("onehot", OneHotEncoder(handle_unknown="ignore", sparse_output=False))]),
     list(CATEGORICAL)),
])
sk = SklearnPipeline([
    ("prep", preprocessor),
    ("clf", HistGradientBoostingClassifier(class_weight="balanced", max_depth=4, random_state=42)),
])
fitted = Pipeline.from_instance(sk).fit(train, features=NUMERIC + CATEGORICAL, target="churned")
f1 = fitted.score_expr(test, scorer="f1")
```

- The imputers and scaler fit inside the pipeline, on the training split only; fitting them on the
  full table before the split leaks test statistics into training.
- Engineer features in the expression (`.mutate(contact_hour=_.contacted_at.hour(), churned=(...).cast("int64"))`),
  then `engineered.cache(ParquetSnapshotCache.from_kwargs())` before splitting so both splits share one
  concrete schema.
- Retarget a column list for a source with different names: the key is the transformer's path,
  `pipe.remap_columns({"prep/num": ["radius", "texture"]})`. An unknown key raises `ValueError`
  listing the available paths.

## Clustering

Unsupervised estimators fit without `target`; `predict` adds the cluster label:

```python
from sklearn.cluster import KMeans

km = Pipeline.from_instance(SklearnPipeline([
    ("scale", StandardScaler()),
    ("km", KMeans(n_clusters=3, random_state=0, n_init=10)),
])).fit(source, features=("r", "t", "s"))
clusters = km.predict(source)          # adds "predict" (cluster id)
```

## Cache and pin

- **Cache the fit:** `fit(..., cache=ParquetCache.from_kwargs())` (or `ParquetSnapshotCache`). The
  cache lives under `$XORQ_CACHE_DIR` (default `~/.cache/xorq`) on this machine only.
- **Caching the prediction** (`fitted.predict(t).cache(ParquetSnapshotCache.from_kwargs())`) avoids
  re-scoring, but the entry's kind becomes `source` (`Type: Source (bound)`). `show` still reports
  `Root tag: FittedPipeline-predict` and `Builders:`, and RECOVER still works.
- **Pin in the build script** to ship the fitted results with the entry:
  `expr = fitted.predict(tagged, name="predicted").ls.pin(ensure_materialized=True)`. The entry stays
  `expr_builder`, the build bundles the cached results as extra parquet files under `reads/`, and
  RECOVER still works. Pinning freezes every cache in the expression, so the entry stops reading new
  input rows.
- `xorq catalog pin <alias> -e` on a PEP 723-built model fails outside a Python project in 0.5.3
  (`cannot locate a pyproject.toml to build wheel artifacts from`), which is why the pin goes in the
  script. Cache diagnosis in general belongs to the **`diagnose`** skill.

## Low-level deferred fit helpers

For a single estimator without a `Pipeline`, the helpers return a deferred fit object; unpack its
`deferred_model_udaf_other` triple and apply the last element with `.on_expr`:

```python
from xorq.expr.ml import deferred_fit_predict_sklearn, deferred_fit_transform_sklearn_struct

_model, _udaf, predict = deferred_fit_predict_sklearn(
    expr=train, target="y", features=("r", "t", "s"), cls=KNeighborsClassifier,
    return_type=train["y"].type(), params=(("n_neighbors", 11),),
    cache=ParquetCache.from_kwargs(),
).deferred_model_udaf_other
scored = test.mutate(predicted=predict.on_expr(test))

_model, _udaf, scaler = deferred_fit_transform_sklearn_struct(
    expr=train, features=("r", "t", "s"), cls=StandardScaler,
).deferred_model_udaf_other
scaled = test.select("id", "y", scaler.on_expr(test).name("scaled")).unpack("scaled")
```

`params` is a tuple of `(name, value)` pairs, not a dict. `return_type` is required here (and only
here). These outputs carry no builder tag (`scored.ls.builder` raises `No builder tags found in
expression`), so prefer `Pipeline` for anything you want to RECOVER from the catalog.

## Comparing models

Build, add and score one model at a time, each as its own entry with its own metrics entry
(SKILL.md §C), then compare by running the metrics entries. Within one session, a quick in-process
comparison over the same split:

```python
candidates = (
    ("logreg", LogisticRegression(random_state=0)),
    ("forest", RandomForestClassifier(n_estimators=50, random_state=0)),
)
for name, est in candidates:
    fitted = Pipeline.from_instance(SklearnPipeline([("scale", StandardScaler()), ("clf", est)])).fit(
        train, features=FEATURES, target=TARGET)
    sys.stdout.write(f"{name}: {fitted.score_expr(test, scorer='accuracy').execute():.4f}\n")
```

Never hardcode metric values into a `memtable` or pandas frame to make a leaderboard: the numbers
lose their lineage to the models that produced them.
