# Validating a catalogued model (depth for the ml skill)

A gate to run on a model entry before calling it good: it re-runs the entry and reads numbers the
engine emits, and it never refits or edits the model. Commands assume the SKILL.md §A shape (key `id`,
target `species`, prediction `predicted`, int `split` with 0 = train, 1 = test); substitute your
names. Wrap a scalar as `.name("x").as_table()` so `run` can print it. The in-process version of
every check, with a planted leak, is [examples/validation_checks.py](../examples/validation_checks.py).

## Contents

- Principle: select, never compute
- Preconditions
- Checks that re-run the entry
- Checks that read the pipeline
- Verdict

## Principle: select, never compute

Make the engine emit each number as a column, run it, and quote the cell. Selecting `135` and `148`
and writing `135/148 = 0.912` is hand arithmetic; push the division into `.mean()` instead. Use the
split column already in the lineage; never re-split to validate (a new split can put training rows
in the holdout).

## Preconditions

Check these first. If one fails, the verdict is "could not validate", not a caveated pass.

1. **The model is recoverable.** This prints the training row count only if `source.ls.builder`
   finds the `FittedPipeline`:

   ```bash
   xorq catalog run <alias> -c 'source.ls.builder.expr.count().name("n_train").as_table()' -o - -f csv
   ```

   `source.ls.builder.expr.limit(5)` shows the training rows themselves. A kind of `source` is not
   proof of a dead snapshot (a cached predict reports it); only `No builder tags found in expression`
   is.
2. **The split is a column.** A filter buried in the graph cannot be checked for contamination.
   Without a `split` column on the output, report that leakage is uncheckable.
3. **Train and holdout are both scorable.** Either the output carries both splits (§A predicts over the
   whole tagged table), or the recovered model re-scores its own training data:

   ```bash
   xorq catalog run <alias> \
     -c 'source.ls.builder.score_expr(source.ls.builder.expr, scorer="accuracy").name("train_accuracy").as_table()' \
     -o - -f csv
   ```

## Checks that re-run the entry

1. **Holdout and train metric in one run** (also the over/under-fit check: a large train-over-holdout
   gap means overfit, both low means underfit):

   ```bash
   xorq catalog run <alias> \
     -c 'source.group_by("split").aggregate(acc=(source.species == source.predicted).mean(), n=source.count())' \
     -o - -f csv
   ```

   For AUC or F1 use `deferred_sklearn_metric` the same way ([metrics](metrics.md)).
2. **Baseline.** The majority-class share of the training target; a holdout accuracy at or below it
   means no real signal:

   ```bash
   xorq catalog run <alias> \
     -c 'source.ls.builder.expr.group_by("species").aggregate(n=xo._.count()).mutate(share=xo._.n / xo._.n.sum())' \
     -o - -f csv
   ```

3. **Train/test contamination.** Keys present in both splits; expect 0:

   ```bash
   xorq catalog run <alias> \
     -c 'source.group_by("id").aggregate(s=source.split.nunique()).filter(xo._.s > 1).count().name("overlap").as_table()' \
     -o - -f csv
   ```

4. **Target leakage.** A single feature that nearly separates the target is a leak. Screen every
   feature in one long-format expression, grouped by feature, rather than one query per column:

   ```bash
   xorq catalog run <alias> \
     -c 'source.ls.builder.expr.pivot_longer(["sepal_length", "sepal_width", "petal_length", "petal_width"], names_to="feature", values_to="value").group_by(["feature", "species"]).aggregate(mean=xo._.value.mean())' \
     -o - -f csv
   ```

   For a binary target the example computes `abs(corr(value, target))` per feature; a value near 1
   flags the leak. A single feature dominating `feature_importances` is the same smell.
5. **Temporal leakage.** With a time column, compare the newest training row to the oldest test row:
   `t.aggregate(max_train=_.ts.max(where=_.split == 0), min_test=_.ts.min(where=_.split == 1))`.
   `max_train >= min_test` means the model trained on the future; split on time for time-ordered data.
6. **Imbalance vs metric.** If the baseline shows a rare class and only accuracy was reported, report
   `f1` / `average_precision` as well.

## Checks that read the pipeline

7. **Preprocessing leakage.** `xorq catalog show <alias>` lists the `Builders:` steps. Scalers,
   encoders and imputers must be steps of the pipeline (fit on the training split), not applied to the
   whole table before the split.
8. **Deferred and seeded.** The entry is a `FittedPipeline` (precondition 1), not an eagerly fitted
   model whose predictions were materialized, and the split and estimators carry fixed seeds.
9. **Best effort:** cross-validation fold variance ([metrics](metrics.md#cross-validation)),
   per-slice performance (the check 1 query grouped by a segment column as well).

## Verdict

One line, quoting selected cells:

- `VALIDATED @<alias>: holdout <metric>=<value> (train <value>); <fit note and top finding>`, only when
  the preconditions held and checks 1 to 3 ran.
- `COULD-NOT-VALIDATE @<alias>: <why>` when any precondition or core check could not run.

A flagged `VALIDATED` (overfit, weak baseline) is for a model that was fully scored and has a named
quality issue backed by selected evidence.
