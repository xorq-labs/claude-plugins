# Metrics and cross-validation (depth for the ml skill)

Scoring a `FittedPipeline` without leaving the expression graph. Every form below is deferred: it
returns an expression (or a `CrossValScore`) and computes on `.execute()`. Imports used:
`from xorq.expr.ml import deferred_sklearn_metric, deferred_cross_val_score` and the sklearn metric
functions. Runnable: [examples/classification_metrics.py](../examples/classification_metrics.py),
[examples/cross_validation.py](../examples/cross_validation.py).

## Contents

- Scorer names for score_expr
- Deferred sklearn metrics
- AUC from probabilities
- Decision scores
- Feature importances
- Cross-validation
- Pure-Ibis metric columns

## Scorer names for score_expr

`fitted.score_expr(test, scorer=...)` takes a registered sklearn scorer name (or `None` for the
estimator's own `score`, accuracy for classifiers). The test table must still carry the feature
columns: scoring a `predict` output fails with `Column '<feature>' is not found in table`.

| Metric | `scorer=` |
|---|---|
| Accuracy / F1 / precision / recall | `"accuracy"` / `"f1"` / `"precision"` / `"recall"` |
| ROC AUC (binary) | `"roc_auc"` |
| ROC AUC (multiclass) | `"roc_auc_ovr"` |
| PR AUC | `"average_precision"` |
| Log loss | `"neg_log_loss"` |

- An unregistered name raises `ValueError: '<name>' is not a valid scoring value`.
- With a binary target, `roc_auc` and `average_precision` call the estimator's `decision_function`.
  A random forest or k-NN has none and raises `AttributeError: ... has no attribute
  'decision_function'`; use the probability route below. `neg_log_loss` uses `predict_proba`.
- `fitted.score(X, y, scorer=...)` is the eager sklearn-style variant over in-memory arrays; keep it
  out of build scripts.

## Deferred sklearn metrics

`deferred_sklearn_metric(expr, target, pred, metric, *, metric_kwargs=(), return_type=Float64,
name=None)` applies any sklearn metric function to a prediction column. `pred` is the column name and
`metric` is the function:

```python
predictions = fitted.predict(test, name="predicted")
f1 = deferred_sklearn_metric(
    expr=predictions, target="species", pred="predicted", metric=f1_score,
    metric_kwargs={"average": "macro"},
)
f1.execute()
```

There is no `pred_col` or `metric_fn` keyword. One metric per call: to build a table of model x
cohort cells, call it (or `score_expr`) once per cell on the filtered test split.

## AUC from probabilities

`predict_proba` adds a list-valued column; `deferred_sklearn_metric` passes it to the metric whole,
so `roc_auc_score` works for binary and (with `multi_class`) multiclass targets:

```python
proba = fitted.predict_proba(test, name="proba")
auc = deferred_sklearn_metric(
    expr=proba, target="species", pred="proba", metric=roc_auc_score,
    metric_kwargs={"multi_class": "ovr"},     # drop for a binary target
)
```

Call `predict_proba` on a table that still has the feature columns (the original test split), not on
an already-trimmed predictions table.

## Decision scores

For margin classifiers without `predict_proba` (for example `LinearSVC`):

```python
scores = fitted.decision_function(test)          # adds "decision_function"
auc = deferred_sklearn_metric(expr=scores, target="y", pred="decision_function", metric=roc_auc_score)
same = fitted.score_expr(test, scorer="roc_auc")  # equal value on a binary target
```

## Feature importances

```python
importances = fitted.feature_importances(test)
values = importances.execute()["feature_importances"].iloc[0]   # one row, list in feature order
```

Only estimators with `feature_importances_` (trees, forests, boosting) support it; on others (for
example `LogisticRegression`) it raises `AttributeError`.

## Cross-validation

`deferred_cross_val_score(pipeline, expr, features, target, cv=5, scoring=None, random_seed=None,
order_by=None)` takes the **unfitted** `Pipeline` and fits once per fold:

```python
pipe = Pipeline.from_instance(SklearnPipeline([("scale", StandardScaler()),
                                               ("clf", LogisticRegression(random_state=42, max_iter=1000))]))
cv_int = deferred_cross_val_score(pipe, data, FEATURES, "target", cv=5, random_seed=42)
cv_strat = deferred_cross_val_score(pipe, data, FEATURES, "target",
                                    cv=StratifiedKFold(n_splits=5, shuffle=True, random_state=42),
                                    scoring="f1", random_seed=42)
cv_time = deferred_cross_val_score(pipe, data, FEATURES, "target",
                                   cv=TimeSeriesSplit(n_splits=4), order_by="t")
scores = cv_int.execute()            # numpy array, one score per fold
```

- An int `cv` folds by deterministic hash (`random_seed`), so per-fold scores differ from sklearn's
  index-based `KFold` while the mean lands close.
- An sklearn splitter runs over rows put in a deterministic hash order first.
- `TimeSeriesSplit` needs `order_by=` naming the time column (expanding windows).
- `cv_time.fold_expr` is the fold assignment as columns `fold_0..fold_k` (0 = unused, 1 = train,
  2 = test), inspectable before running the folds.
- To catalog out-of-fold scores, catalog one entry per fold rather than one entry fitting every fold.

## Pure-Ibis metric columns

Metrics you catalog and quote should not depend on an sklearn UDF. Accuracy, per-split counts and
class shares are plain aggregates over the predict output:

```python
per_split = predictions.group_by("split").aggregate(
    n=_.count(), accuracy=(_.species == _.predicted).mean(),
)
```

That is the expression SKILL.md §C composes into a `<alias>-metrics` entry.
