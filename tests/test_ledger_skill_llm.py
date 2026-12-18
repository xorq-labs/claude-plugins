"""LLM end-to-end test for the `ledger` skill (xorq/skills/ledger/SKILL.md).

Seeds a repo-local catalog with a live SQLite `customers` source and a `customers-by-tier` compose
over it, then renames the `tier` column in the database. The user-voice prompt says only that the
report broke. Success is the artifact, not the transcript:
  - the `customers-by-tier` alias now points at a NEW entry whose `show` names its ancestor
    ("Rebased from"), i.e. the fix went through rebase rather than an edit or a rebuild, and
  - that entry runs and returns one row per tier.

Opt-in only: ``pytest -m llm``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import _seed, _xq, run_entry_rows, seed_sqlite
from prompts import Ledger

pytestmark = pytest.mark.llm


def test_llm_ledger_renamed_column(xorq_bin: str, claude_project: Path, run_claude: Callable) -> None:
    db = seed_sqlite(claude_project).resolve()
    cat = claude_project / f"{claude_project.name}-catalog"
    _seed(xorq_bin, claude_project, "catalog", "-p", str(cat), "init")
    script = claude_project / "_seed_customers.py"
    script.write_text(f"import xorq.api as xo\nexpr = xo.sqlite.connect({str(db)!r}).table('customers')\n")
    bp = claude_project / "_bp.txt"
    _seed(xorq_bin, claude_project, "build", script.name,
          "--builds-dir", "builds_source", "--emit-build-path-to", str(bp))
    _seed(xorq_bin, claude_project, "catalog", "-p", str(cat), "add", bp.read_text().strip(), "-a", "customers")
    _seed(xorq_bin, claude_project, "catalog", "-p", str(cat), "compose", "customers", "--use-this-venv",
          "-c", "source.group_by('tier').agg(n=source.customer_id.count())", "-a", "customers-by-tier")
    before = _xq(xorq_bin, "catalog", "-p", cat, "show", "customers-by-tier").stdout.splitlines()[0].split()[-1]

    con = sqlite3.connect(db)
    con.execute("ALTER TABLE customers RENAME COLUMN tier TO plan_tier")
    con.commit()
    con.close()

    run = run_claude(Ledger.RENAMED_COLUMN)

    show = _xq(xorq_bin, "catalog", "-p", cat, "show", "customers-by-tier").stdout
    after = show.splitlines()[0].split()[-1]
    assert after != before, f"alias still on the broken entry\n{run.said}"
    assert "Rebased from" in show, f"fixed without rebase:\n{show}\n{run.said}"
    rows = run_entry_rows(xorq_bin, cat, "customers-by-tier")
    assert rows and len(rows) >= 2, rows
