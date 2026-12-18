# Heavy entries: split by shared prep, by column, by fold

An entry is heavy when one script repeats one computation many times: a metric looped over every
column, a model fitted once per cross-validation fold, a cleanup every model re-derives. Each copy is
part of that entry's expression, so it rebuilds as a whole, nobody can re-run or inspect one piece,
and its metadata sidecar (which records the entry's lineage and SQL) grows with every copy. The fix
is a decomposition: the shared piece becomes its own entry, a repeated piece becomes one expression
or one entry per repeat.

The sizes below were measured on one credit-risk chain (1,414 accounts, 27 features, 5-fold logistic
regression). Every split returned the same rows and values as the monolith.

## Contents

- Where the boundary is: cat.load
- Shared prep: its own entry
- A metric per column: one long-format expression
- Cross-validation: one entry per fold, then the union
- The checks

## Where the boundary is: cat.load

An entry stops at what it loads with `cat.load(alias)` (`Catalog.load`): the upstream is wrapped as a
catalog source, recorded by alias in `composed_from`, and its lineage stays in its own entry. A local
alias crosses with `cat.load(alias).cache(ParquetSnapshotCache.from_kwargs(source=con))`; a
warehouse alias keeps `con=con` ([build-scripts.md](build-scripts.md)).

`cat.get_catalog_entry(alias, maybe_alias=True).expr` (and `.load_expr(...)`) returns the upstream's
own expression with no wrapper, so the upstream's whole chain becomes part of the new entry, as if
written inline, and `composed_from` is null. Measured: the same comparison entry was 2.75 MB with
3,761 lineage nodes that way, and 0.049 MB with 70 through `cat.load`. Load every catalog input with
`cat.load`, except a builder entry you need as a live object (the `builder` skill) and
several same-profile warehouse aliases joined in the warehouse (build-scripts.md).

## Shared prep: its own entry

**Seen:** five model scripts and a feature screen each re-derived the same cleanup (sentinel values
>= 999,999,990 to NULL, `*_invalid` flags to float) from the feature table.

**Fix:** one entry, `<subject>-model-features`, that every model and the screen loads. It is a
one-definition win, not a size win (one model entry went from 0.75 MB to 0.68 MB). Split for it
because two readers want it, not for bytes.

## A metric per column: one long-format expression

**Seen:** single-feature AUC as a Python loop: for each of 27 features a `group_by`, cumulative
windows and an `aggregate`, each cached, then the 34 parts unioned in a balanced tree (a 30-deep
left chain exceeds the planner's recursion limit). 2,685 lineage nodes, 127 KB of SQL, a 1.02 MB
sidecar.

**Fix:** unpivot once, compute once, grouped by the feature:

```python
from xorq.vendor import ibis

num_long = (
    data.select("bad", *[data[c].cast("float64").name(c) for c in NUM])
    .pivot_longer(NUM, names_to="feature", values_to="score")
    .filter(xo._.score.notnull())
)
g = num_long.group_by("feature", num_long.score.name("s")).aggregate(
    pos=xo._.bad.sum().cast("float64"),
    neg=(1 - xo._.bad).sum().cast("float64"),
)
g = g.join(g.group_by("feature").aggregate(P=xo._.pos.sum(), N=xo._.neg.sum()), "feature")
asc = ibis.cumulative_window(group_by=g.feature, order_by=g.s)
auc = (
    g.mutate(cum_neg=g.neg.sum().over(asc))
    .mutate(part=xo._.pos * (xo._.cum_neg - 0.5 * xo._.neg))
    .group_by("feature")
    .aggregate(raw_auc=xo._.part.sum() / (xo._.P.max() * xo._.N.max()))
)
```

(Checked against `sklearn.metrics.roc_auc_score` on synthetic data: identical.) A per-category
encoding goes the same way: cast the categorical columns to string, `pivot_longer` to
`(feature, value)`, and `group_by("feature", "value")`. Measured: 284 nodes, 9 KB of SQL, a 0.10 MB
sidecar, the 27 AUCs identical. Every window is grouped by the feature, or the parts bleed into each
other.

## Cross-validation: one entry per fold, then the union

**Seen:** one entry fitted 5 folds (fit on `fold != k`, `predict_proba` on `fold == k`), cached each,
and unioned them: 756 nodes, 21 SQL queries, a 0.68 MB sidecar, and any change re-fit all five.

**Fix:** a fold function, one entry per fold, and a union entry that loads them. The fit API is the
`ml` skill's:

```python
def oof_fold(label, clf, k):
    pipe = Pipeline.from_instance(SklearnPipeline([("scale", StandardScaler()), ("clf", clf)]))
    fitted = pipe.fit(data.filter(xo._.fold != k), features=NUM, target="bad")
    return (
        fitted.predict_proba(data.filter(xo._.fold == k), name="proba")
        .mutate(score=xo._.proba[1].cast("float64"))
        .select("account_id", "bad", "fold", "score")
        .mutate(model=ibis.literal(label))
        .cache(cache)
    )

logit_fold_0, logit_fold_1, logit_fold_2, logit_fold_3, logit_fold_4 = (
    oof_fold("logit", LogisticRegression(max_iter=5000), k) for k in range(5)
)
```

Build each name with `xorq uv build --pep723 folds.py -e logit_fold_0 …` and add it as
`<model>-oof-fold-<k>`. The out-of-fold entry is its own script:

```python
cat = xo.catalog.Catalog.from_repo_path("/abs/path/to/catalog", check_consistency=False)
con = xo.connect()
cache = ParquetSnapshotCache.from_kwargs(source=con)
folds = tuple(cat.load(f"chargeoff-logit-oof-fold-{k}").cache(cache) for k in range(5))
expr = folds[0]
for f in folds[1:]:
    expr = expr.union(f)
expr = expr.cache(cache)
```

Cache each loaded fold before the union. The union entry's `composed_from` names the five folds (it
catalogs as kind `source`, because its root is a cache). Measured: five ~140 KB fold entries and a
21.5 KB union entry. The bytes move, they do not shrink (0.72 MB stored against 0.68 MB); what the
split buys is a fold re-run or inspected alone. `xorq catalog union <fold entries…> -a <alias>`
stacks them too, but records no `composed_from`.

**When:** whenever out-of-fold scores feed a comparison, a chart or a dashboard, which is every
model-selection task (`deferred_cross_val_score` in the `ml` skill is for a quick in-session number). Small data does not change it. The out-of-time fit (fit on the train window,
score the test window) is its own entry per model, `<model>-oot`, not a sixth branch of the fold
union.

## The checks

- A `for` loop over columns, features or folds that ends in `union` is a decomposition question
  before it is code: one long-format expression (columns) or one entry per repeat (folds).
- Every catalog input to a script is a `cat.load` (the cache form for a local alias, `con=con` for a
  warehouse one), unless build-scripts.md sends it through a shared connection cache.
- A shared derivation two scripts repeat is an entry both load.
- After the build, `xorq catalog show <alias> --json` lists in `composed_from` the entries you meant
  to load. Null, or a name from further upstream, means the chain was inlined.
