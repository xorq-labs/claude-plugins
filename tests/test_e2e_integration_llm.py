"""End-to-end *integration* LLM tests — one casual request, a whole multi-skill flow.

The other ``*_skill_llm`` tests each exercise a single skill on a pre-seeded catalog. These
go wider: each prompt (tests/prompts.py ``Integration``) is one user-voice ask that the model
must decompose across skills, end to end, with no catalog seeded for it. They mirror the three
requests of a single working session, but run as independent tests so a failure in one is
isolated and debuggable.

Two scenarios, two deliverables — each asserted on the deterministic artifacts the model
leaves behind (never on the model's prose):

  1. penguins      — INGEST a local CSV into a new `penguins` catalog, then COMPOSE the
     heaviest/tiniest answer. Runs offline, so we assert VALUES (the extreme body masses).
  2. iris          — INGEST a local CSV into a new `iris` catalog, then fit TWO from-instance
     pipelines (classify species; regress petal width). We recover each FittedPipeline from the
     catalog and SCORE it: AUC for the classifier, MSE for the regressor.

The penguins/iris CSVs are GENERATED at runtime into the tmp project (iris from sklearn, offline;
penguins from the pinned xorq example, which needs the examples bucket) — nothing is committed. The
network the suite needs: the penguins example fetch, skipped when unreachable.

Opt-in only: ``pytest -m llm``. Skips cleanly without claude / auth / fixture data.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest

from conftest import (
    all_catalogs,
    builder_metric,
    catalog_aliases,
    catalog_entries,
    entry_schema,
    entry_show,
    file_schema,
    named_catalog,
    run_entry_rows,
    seed_iris,
    seed_penguins,
)
from prompts import Integration

pytestmark = pytest.mark.llm


# --- 1) penguins: ingest a local CSV into a `penguins` catalog, compose heaviest/tiniest ------


def test_llm_integration_penguins(
    xorq_bin: str, claude_project: Path, run_claude: Callable
) -> None:
    """Ingest penguins.csv into a new `penguins` catalog, then identify the heaviest/tiniest.

    Offline, so we assert VALUES — and crucially the ATTRIBUTION, not mere existence. "Heaviest/
    tiniest" reads as body mass: the heaviest penguin is a Gentoo at 6300 g, the tiniest a Chinstrap
    at 2700 g (both derived from the fixture). A check that only asks "do 6300 and 2700 both appear?"
    would pass even if the model swapped them, so instead we bind each answer to its label:
      - if the model saved separately-labeled entries, the *heaviest*-labelled entry must return the
        dataset MAX (Gentoo, 6300 g) and the *tiniest*-labelled entry the MIN (Chinstrap, 2700 g) —
        a swap (heaviest entry returning the lightest bird) fails; or
      - if it saved one combined entry, that entry must contain BOTH extreme rows (the rows ARE the
        max/min, so attribution is structural).
    """
    penguins_csv = seed_penguins(claude_project)  # generated from xorq.examples into the tmp project
    run = run_claude(Integration.PENGUINS)

    cat = named_catalog(run, "penguin") or _catalog_with_column(xorq_bin, run, "body_mass_g")
    assert cat is not None, f"no `penguins` catalog created\nclaude said: {run.said}"

    # the raw data became a source entry with the penguins schema
    _assert_source_has_columns(xorq_bin, cat, penguins_csv)

    p = pd.read_csv(penguins_csv)
    hi = p.loc[p.body_mass_g.idxmax()]  # the heaviest penguin: Gentoo, 6300 g
    lo = p.loc[p.body_mass_g.idxmin()]  # the tiniest penguin:  Chinstrap, 2700 g

    # Run every compact answer entry (extract + `xorq run`, robust to materialized sources) and tag
    # each row with the claim it carries — from a "heaviest"/"tiniest" label cell, or from the entry
    # alias. Then bind claim -> value: a "heaviest" answer must be the dataset MAX (Gentoo, 6300 g),
    # a "tiniest" answer the MIN (Chinstrap, 2700 g) — so a swap fails.
    claimed: list[tuple[str, dict]] = []  # (claim, row), claim in {"heavy","tiny"}
    answer_entries: list[list] = []       # rows of each compact entry, for the no-label fallback
    for alias in catalog_aliases(xorq_bin, cat):
        rows = run_entry_rows(xorq_bin, cat, alias)
        if not rows or len(rows) > 25:  # skip the source (344 rows) / anything not an answer
            continue
        answer_entries.append(rows)
        alias_claim = _penguin_claim(alias)
        for r in rows:
            row_claim = next((c for v in r.values() if isinstance(v, str) and (c := _penguin_claim(v))), None)
            if claim := (row_claim or alias_claim):
                claimed.append((claim, r))

    if claimed:
        assert any(c == "heavy" and _is_penguin(r, hi.body_mass_g, hi.species) for c, r in claimed), (
            f"no 'heaviest' answer returns the heaviest penguin ({hi.species}, {hi.body_mass_g:g} g)"
            f"\nclaude said: {run.said}"
        )
        assert any(c == "tiny" and _is_penguin(r, lo.body_mass_g, lo.species) for c, r in claimed), (
            f"no 'tiniest' answer returns the tiniest penguin ({lo.species}, {lo.body_mass_g:g} g)"
            f"\nclaude said: {run.said}"
        )
        # swap guard: a "heaviest" answer must not be the tiniest bird, and vice versa
        assert not any(c == "heavy" and _is_penguin(r, lo.body_mass_g, lo.species) for c, r in claimed) \
            and not any(c == "tiny" and _is_penguin(r, hi.body_mass_g, hi.species) for c, r in claimed), (
            f"heaviest/tiniest are swapped\nclaude said: {run.said}"
        )
    else:  # no label/alias distinguishes them -> one entry must hold BOTH extreme rows (swap-proof)
        assert any(
            _is_in_rows(rows, hi.body_mass_g, hi.species) and _is_in_rows(rows, lo.body_mass_g, lo.species)
            for rows in answer_entries
        ), (
            f"no entry identifies both the heaviest ({hi.species}, {hi.body_mass_g:g} g) and the "
            f"tiniest ({lo.species}, {lo.body_mass_g:g} g) penguin\nclaude said: {run.said}"
        )


# --- 2) iris: ingest into an `iris` catalog, fit two from-instance pipelines, score them ------

# Iris is trivially separable; even a weak model clears these. A degenerate one (predict-the-mean
# regressor ~ 0.58 MSE; a coin-flip classifier ~ 0.5 AUC) fails them.
MIN_CLASSIFIER_AUC = 0.90
MAX_REGRESSOR_MSE = 0.30


def test_llm_integration_iris(
    xorq_bin: str, claude_project: Path, run_claude: Callable
) -> None:
    """Ingest iris.csv into a new `iris` catalog, fit a species classifier and a petal-width
    regressor as from-instance pipelines, and assert BOTH round-trip and score well.

    We recover each FittedPipeline from its catalogued entry and score it on the iris data: a
    classification scorer (roc_auc_ovr) succeeds only on the classifier, a regression scorer
    (neg_mean_squared_error) only on the regressor — so the two models identify themselves by
    which metric they admit. Asserts the `iris` catalog exists with the source + 2 entries that are
    `expr_builder` kind AND report a `fitted_pipeline` builder (so they're genuine from-instance
    FittedPipelines, not just any builder), the classifier's AUC clears MIN_CLASSIFIER_AUC, and the
    regressor's MSE is under MAX_REGRESSOR_MSE.
    """
    iris_csv = seed_iris(claude_project)  # generated from sklearn into the tmp project
    run = run_claude(Integration.IRIS, timeout=900)

    cat = named_catalog(run, "iris") or _catalog_with_column(xorq_bin, run, "petal_width")
    assert cat is not None, f"no `iris` catalog created\nclaude said: {run.said}"

    _assert_source_has_columns(xorq_bin, cat, iris_csv)

    # both models must be expr_builder entries that round-trip as FittedPipelines (what `from_instance`
    # + `.predict()` produces) — `show` reports a `fitted_pipeline` builder block for each.
    builders = [h for h, k in catalog_entries(xorq_bin, cat) if k == "expr_builder"]
    models = [h for h in builders if "fitted_pipeline" in entry_show(xorq_bin, cat, h)]
    assert len(models) >= 2, (
        f"expected 2 fitted-pipeline expr_builder entries, got {len(models)} fitted of "
        f"{len(builders)} expr_builder: {builders}\nclaude said: {run.said}"
    )

    aucs, mses = [], []
    for h in models:
        auc = builder_metric(xorq_bin, cat, h, iris_csv, "roc_auc_ovr")
        if auc is not None:
            aucs.append(auc)
        neg_mse = builder_metric(xorq_bin, cat, h, iris_csv, "neg_mean_squared_error")
        if neg_mse is not None:
            mses.append(-neg_mse)

    assert any(a >= MIN_CLASSIFIER_AUC for a in aucs), (
        f"no fitted model scores as a species classifier with AUC >= {MIN_CLASSIFIER_AUC} "
        f"(AUCs seen: {aucs})\nclaude said: {run.said}"
    )
    assert any(m <= MAX_REGRESSOR_MSE for m in mses), (
        f"no fitted model scores as a petal-width regressor with MSE <= {MAX_REGRESSOR_MSE} "
        f"(MSEs seen: {mses})\nclaude said: {run.said}"
    )


# --- small shared helpers (kept here, not in conftest, as they're integration-specific) -------


def _catalog_with_column(xorq_bin: str, run, column: str) -> Path | None:
    """Fallback catalog finder: the catalog holding an entry whose schema has ``column``
    (identifies the penguins/iris catalog by its data when the model named the dir oddly)."""
    for cat in all_catalogs(run):
        for h, _ in catalog_entries(xorq_bin, cat):
            if column in entry_schema(xorq_bin, cat, h):
                return cat
    return None


def _assert_source_has_columns(xorq_bin: str, cat: Path, csv: Path) -> None:
    """Assert some entry in ``cat`` has every column of ``csv`` (the ingested source schema)."""
    want = set(file_schema(csv))
    got = [set(entry_schema(xorq_bin, cat, h)) for h, _ in catalog_entries(xorq_bin, cat)]
    assert any(want <= cols for cols in got), (
        f"no entry carries the full {csv.name} schema {sorted(want)}; entry columns: {got}"
    )


_HEAVY_KW = ("heav", "big", "large", "max", "most", "top", "largest")
_TINY_KW = ("tini", "small", "min", "light", "least", "low", "lightest", "smallest")


def _penguin_claim(text: str) -> str | None:
    """Classify a label/alias as a 'heavy' or 'tiny' claim (or None)."""
    t = str(text).lower()
    if any(k in t for k in _HEAVY_KW):
        return "heavy"
    if any(k in t for k in _TINY_KW):
        return "tiny"
    return None


def _is_penguin(row: dict, mass: float, species: str) -> bool:
    """True if a row's body mass (g) equals ``mass`` and — if it has a species column — ``species``.

    Binds the numeric answer to the actual bird: 6300 g / 2700 g are the dataset extremes, so a row
    tagged 'heaviest' that carries 6300 g (Gentoo) is the correct heaviest, not a coincidence.
    """
    masses = [v for k, v in row.items()
              if "mass" in k.lower() and isinstance(v, (int, float)) and not isinstance(v, bool)]
    if not any(abs(m - mass) <= 1 for m in masses):
        return False
    species_vals = [str(v) for k, v in row.items() if "species" in k.lower() and isinstance(v, str)]
    return not species_vals or any(s.lower() == str(species).lower() for s in species_vals)


def _is_in_rows(rows: list, mass: float, species: str) -> bool:
    """True if any row matches the given penguin (mass + species)."""
    return any(_is_penguin(r, mass, species) for r in rows)


