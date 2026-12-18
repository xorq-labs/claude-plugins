---
name: ml
description: Fits, versions, scores, and validates scikit-learn models over Xorq expressions as deferred pipelines. Wraps an sklearn pipeline with Pipeline.from_instance, fits it on a split column, catalogs the predict expression as a round-trippable expr_builder entry (PEP 723 script plus xorq uv build), and recovers the live FittedPipeline with source.ls.builder to predict on new data. Covers train/test splits, predict / predict_proba / decision_function / feature_importances, score_expr and deferred_sklearn_metric, deferred cross-validation, ColumnTransformer, caching the fit, and a leakage and validation checklist. Use when training, predicting, classifying, regressing, clustering, scoring, cross-validating, comparing, or validating a model on catalogued or local data, or when re-running a catalogued model on new rows.
---

# ML: Fit, Version, and Run Models on Catalogued Data

Xorq's ML workflow (`xorq.expr.ml`) is one shape: **wrap an sklearn pipeline, `.fit()` it over an
expression to get a `FittedPipeline`, then `predict` / `transform` / `score`, then catalog.** Fitting
is deferred: nothing trains until an expression runs. A fitted pipeline's `predict` / `transform`
output is an **already builder-tagged** expr, so cataloguing its build mints an **`expr_builder`**
entry that round-trips: recover the live `FittedPipeline` with **`source.ls.builder`** and run it on
new data.

**Boundary.** This skill owns the **model** workflow (fit, predict, score, validate, version). A
`FittedPipeline` is one kind of **ExprBuilder**; the generic tag and round-trip machinery (custom
handlers) is the **`builder`** skill. Read-only inspection is **`catalog-explore`**; cache hits and misses are
**`diagnose`**; `pin` is **`ledger`**. A model task is several entries (source, model, metrics): plan
it with **`conventions`**, where the input is a `source-*` entry loaded with `catalog.load`; reading a
file in the fit script is for a one-off model nobody else reads.

## Rules

- **Stay deferred.** The build script binds expressions; it never calls `.execute()`, never fits sklearn
  eagerly on a pandas frame, and never wraps executed results in a table to catalog. A frozen
  predictions table has no model to recover or re-score.
- **Read from a resolvable source:** a `deferred_read_*` of an absolute path (local files are bundled
  into the build) or a catalogued entry ([patterns](reference/patterns.md#fit-over-a-catalogued-source)).
- **Carry the split as a column.** `xo.calc_split_column(...)` gives an int64 `split` (0 = train,
  1 = test). Fit on `split == 0`; predict over the whole tagged table so both splits, the key and the
  target survive on the output and leakage stays checkable.
- **Pass `features=` as a tuple** (it defaults to every non-target column, which sweeps in `id` and
  `split`), and **seed every estimator** (`random_state=`) so builds and recoveries reproduce.
- **Cache the fit** (`cache=ParquetCache.from_kwargs()`) so re-runs and recoveries read the model from
  cache instead of refitting. `ParquetCache` keys on modification time, so the model refits when
  its data changes: the one exception to the conventions' snapshot default.
- **Report metrics the engine emits.** Headline numbers are aggregate columns you run and read
  (Section C), not arithmetic done in prose.
- **Compare models one at a time:** build, add and score each model before starting the next.

## A. Fit a pipeline and catalog it (BUILD-ADD)

Write a PEP 723 fit script that binds the predict expr to `expr`:

```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["xorq>=0.5.3", "scikit-learn"]
# ///
import xorq.api as xo
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline as SklearnPipeline
from sklearn.preprocessing import StandardScaler
from xorq.caching import ParquetCache
from xorq.expr.ml import Pipeline

FEATURES = ("sepal_length", "sepal_width", "petal_length", "petal_width")
TARGET = "species"

source = xo.deferred_read_parquet("/abs/path/to/iris.parquet")   # or catalog.load("<alias>")
tagged = source.mutate(
    split=xo.calc_split_column(source, unique_key="id", test_sizes=(0.8, 0.2), random_seed=42)
)
sk = SklearnPipeline([("scaler", StandardScaler()),
                      ("clf", LogisticRegression(random_state=0))])   # explicit (name, estimator) steps
fitted = Pipeline.from_instance(sk).fit(
    tagged.filter(xo._.split == 0), features=FEATURES, target=TARGET,
    cache=ParquetCache.from_kwargs(),
)
expr = fitted.predict(tagged, name="predicted")   # already builder-tagged -> kind: expr_builder
```

```bash
xorq uv build --pep723 fit_model.py --builds-dir builds_ml --emit-build-path-to bp.txt
xorq catalog add "$(cat bp.txt)" -a <alias>      # kind: expr_builder
```

- Bind **`expr = fitted.predict(...)`** (or `.transform(...)` / `.predict_proba(...)`): that tagged
  expr is what makes the entry an `expr_builder`. Explicit `(name, estimator)` steps keep the captured
  metadata and the content hash stable across builds.
- List every package the script imports in the header's `dependencies` (`scikit-learn`, plus e.g.
  `xgboost` or a backend extra like `xorq[duckdb]`). The build records them, and every later
  `catalog run` of the entry installs them.
- `predict` drops the feature columns and keeps the rest (`id`, `species`, `split`, any extras).

## Construct and fit

- `Pipeline.from_instance(sklearn_pipeline)` wraps each `(name, estimator)` slot as a Xorq `Step`.
  A lone estimator: `Pipeline((Step.from_instance_name(est, "<name>"),))`.
- `pipe.set_params(clf__C=0.1)` reparameterizes with sklearn's double-underscore names.
- A `ColumnTransformer` is a normal first step (impute + scale / impute + one-hot):
  [examples/column_transformer.py](examples/column_transformer.py). `pipe.remap_columns({"prep/num":
  [...]})` retargets one of its column lists for a differently named source.
- **`target` is required** for a predict step, else `Can't infer target for a prediction step`.
  Clustering (`KMeans`) fits without one ([patterns](reference/patterns.md#clustering)).
- **Splits.** `train, test = train_test_splits(source, test_sizes=(0.8, 0.2), unique_key="id",
  random_seed=42)` (from `xorq.expr.ml`) returns filtered tables; `xo.calc_split_column` returns the
  column form above. Leave `num_buckets` at its default (10000): whole hash buckets go to one part, so
  `test_sizes=[0.8, 0.2]` with `num_buckets=2` leaves the test split empty.
- Seed both the split (`random_seed=`) and the estimator (`random_state=`).

## Predict, transform, score

Each response method returns an **already builder-tagged** expr; any one can be the `expr` you build:

| Method | Adds (default name; override with `name=`) |
|---|---|
| `fitted.predict(t)` | `predict` |
| `fitted.predict_proba(t)` | `predict_proba` (list of class probabilities) |
| `fitted.decision_function(t)` | `decision_function` |
| `fitted.transform(t)` | the preprocessed feature columns |
| `fitted.feature_importances(t)` | a one-row table with a list-valued `feature_importances` column |

`FittedPipeline.predict` takes `name=` but no `return_type=` (`TypeError`); `return_type` belongs to the
low-level helpers in [patterns](reference/patterns.md#low-level-deferred-fit-helpers).

Score with **deferred** expressions; nothing runs until `.execute()` (or `xorq catalog run`):

```python
acc = fitted.score_expr(test, scorer="accuracy")          # a registered sklearn scorer name
f1 = deferred_sklearn_metric(expr=fitted.predict(test, name="predicted"), target="species",
                             pred="predicted", metric=f1_score, metric_kwargs={"average": "macro"})
cv = deferred_cross_val_score(pipe, source, FEATURES, "species", cv=5, random_seed=42)
```

`deferred_sklearn_metric` and `deferred_cross_val_score` import from `xorq.expr.ml`. Scorer names,
which ones need `decision_function`, AUC from `predict_proba`, and the cross-validation forms are in
[reference/metrics.md](reference/metrics.md); runnable versions are in
[examples/classification_metrics.py](examples/classification_metrics.py) and
[examples/cross_validation.py](examples/cross_validation.py). For imbalanced targets report `f1` /
`average_precision`, not accuracy alone.

## B. Recover and run from the catalog (RECOVER)

The entry round-trips: **RECOVER** gets the live `FittedPipeline` and runs its methods on new data:

```bash
xorq catalog run <alias> \
  -c 'source.ls.builder.predict(xo.deferred_read_parquet("/abs/path/to/<new>.parquet"))' \
  -o - -f json --limit 5
```

`source.ls.builder` is the `FittedPipeline`; `.predict(...)` / `.predict_proba(...)` /
`.transform(...)` apply it. The new data needs the feature columns only; the output column is the
default `predict` (the `name=` from the build is not carried). `source.ls.builder.expr` is the
training expression it was fit on. This is **`builder`** §A applied to a fitted pipeline.

## C. Catalog the headline metrics

Make the numbers you will state an entry of their own, computed in pure Ibis over the predict entry
(no sklearn UDF, so it re-runs anywhere):

```bash
xorq catalog compose <alias> \
  -c 'source.group_by("split").aggregate(n=source.count(), accuracy=(source.species == source.predicted).mean())' \
  -a <alias>-metrics
xorq catalog run <alias>-metrics -o - -f csv
```

Quote metrics from that run's cells. Train (`split` 0) next to holdout (`split` 1) shows the fit gap.

## Verify

Run **VERIFY** (essentials). Expect kind **`expr_builder`**; `xorq catalog show <alias>` reports
`Type: Expression Builder`, `Root tag: FittedPipeline-predict` and a `Builders:` block (type
`fitted_pipeline`, steps, features, target). Confirm the round-trip with the RECOVER command from B.

If the script caches the prediction (`fitted.predict(...).cache(...)`), `list --kind` reports
`source` and `show` reports `Type: Source (bound)`, yet `Root tag` and `Builders:` are still there and
RECOVER still works. Judge "is it a model" by `show` and RECOVER, not by the kind.

## Validate

Before reporting a model as good, run the checks in [reference/validation.md](reference/validation.md)
against the catalogued entry: holdout vs train metric, majority-class baseline, train/test
contamination, single-feature leakage, temporal ordering, and preprocessing fit inside the pipeline.
[examples/validation_checks.py](examples/validation_checks.py) runs them all in-process. Fail closed:
if a check cannot run (no split column, nothing to recover), say the model could not be validated
rather than reporting a caveated pass.

## Pitfalls (ml-specific; shared ones are in the essentials)

- **`predict` / `transform` are already tagged, so use BUILD-ADD, not `catalog compose`, for the model
  entry.** Composing wraps the tagged expr as a **`composed`** entry; to mint an **`expr_builder`** the
  response-method expr must be the `expr` you build (outermost-tag rule, see **`builder`** Pitfalls).
  Composing *metrics over* the model (Section C) is fine.
- **The build resolves its own scikit-learn.** An unpinned `"scikit-learn"` resolves the newest
  release, and the entry captures that version's estimator parameters. Running it in your env
  (`--use-this-venv`) with an older sklearn then fails RECOVER (sklearn 1.10 build, 1.9 env:
  `LogisticRegression.__init__() got an unexpected keyword argument 'alpha'`). Without
  `--use-this-venv` the entry runs in its own environment and works; to use your env, pin
  `"scikit-learn==<your version>"` in the header.
- **Recovery reconstructs the model from the embedded training source.** Seed the estimators and
  pass `cache=` to `fit` so recovery is reproducible and can reuse the cached fit.
- **`roc_auc` / `average_precision` scorers call `decision_function`.** On estimators without it
  (random forests, k-NN) a binary target raises `AttributeError`; score `predict_proba` with
  `deferred_sklearn_metric` instead ([metrics](reference/metrics.md#auc-from-probabilities)).
- **Scorer names must be registered sklearn names**; an invented one (`"roc_auc_metric"`) raises
  `ValueError ... is not a valid scoring value`.
- **Coercion error at predict / score** (`coercion from ... to the signature Exact(...) failed`) on
  engineered columns: cache the engineered table before splitting,
  `engineered = engineered.cache(ParquetSnapshotCache.from_kwargs())`, so train and test share one
  concrete schema ([examples/column_transformer.py](examples/column_transformer.py)).
- **`Column 'predicted' not found`:** the default prediction column is `predict`. Pass `name=` and use
  that name everywhere.
- **Feature columns missing after `predict`:** `predict` drops features by design. Keep a key (`id`) on
  the input to join them back.
- **`xorq catalog pin` on a PEP 723-built model fails** outside a Python project (0.5.3: `cannot locate
  a pyproject.toml to build wheel artifacts from`). Pin inside the build script instead
  ([patterns](reference/patterns.md#cache-and-pin)).

## References and examples

- [reference/patterns.md](reference/patterns.md): fit over a catalogued source, ColumnTransformer and
  imbalanced targets, clustering, cache and pin, low-level deferred fit helpers, comparing models.
- [reference/metrics.md](reference/metrics.md): scorer names, deferred metrics, AUC from probabilities
  or decision scores, feature importances, cross-validation.
- [reference/validation.md](reference/validation.md): the leakage and validation checklist as
  `xorq catalog run -c` commands.
- Examples, each a standalone PEP 723 script (`uv run <this-skill>/examples/<name>.py`, local data, no
  network beyond package installs):
  [classification_metrics.py](examples/classification_metrics.py) (split column, fit, predict, three
  ways to score, feature importances),
  [column_transformer.py](examples/column_transformer.py) (mixed types, nulls, rare class),
  [cross_validation.py](examples/cross_validation.py) (int, stratified and time-series folds),
  [validation_checks.py](examples/validation_checks.py) (the checklist in-process, with a planted leak).

## Arguments

`$ARGUMENTS`: the data and target to model (and any features / estimator), and/or the target catalog
(`-p` / `-n`).
