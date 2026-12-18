"""Contract tests for the `ledger` skill (xorq/skills/ledger/SKILL.md).

Drift alarm, NOT a re-test of xorq: each test runs the CLI surface the skill documents and pins
the behavior it states, so a version bump that changes it fails here.

Pins:
  - §2/§3 setup  -> a pushed ledger attaches with `-u <url> -r .`; `-r` again fails; writes push;
                   a recursive clone's detached HEAD refuses writes; `--no-sync` then `push`;
                   `-n -r . init` writes an unclonable submodule URL
  - §6 bundled reads  -> a local-file entry reports `no external sources`, exit 0, after the file
                         changes; a SQLite table is probed live
  - §7 exit codes     -> check-sources exits 0 when equal, 3 when a source changed
  - §8 rebase         -> a renamed column conflicts with exit 4 and suggests --rename; --rename
                         rebases, moves the alias with --move-aliases, and `show` names the ancestor;
                         --dry-run exits 3
  - §8 --swap         -> a bundled read swaps onto a refreshed file by its reads/ archive path
  - §10 pin            -> an unpopulated cache is refused without -e; -e pins into a new entry

Builds use plain `xorq build` from the repo root (this repo is a project with a lockfile, which
`catalog add` needs); row checks use `--use-this-venv` (offline). Verified against xorq 0.5.3.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def _run(xorq_bin: str, *args: object, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        [xorq_bin, *map(str, args)], capture_output=True, text=True, timeout=timeout,
        env={**os.environ, "SOURCE_DATE_EPOCH": "0"}, cwd=REPO,
    )


def _build_add(xorq_bin: str, tmp: Path, cat: Path, name: str, script: str, alias: str) -> Path:
    (tmp / f"{name}.py").write_text(script)
    bp = tmp / f"bp_{name}.txt"
    r = _run(xorq_bin, "build", tmp / f"{name}.py",
             "--builds-dir", tmp / f"builds_{name}", "--emit-build-path-to", bp)
    assert r.returncode == 0, r.stderr
    build = Path(bp.read_text().strip())
    r = _run(xorq_bin, "catalog", "-p", cat, "add", build, "-a", alias)
    assert r.returncode == 0, r.stdout + r.stderr
    return build


def _cat(xorq_bin: str, cat: Path, *args: object) -> subprocess.CompletedProcess:
    return _run(xorq_bin, "catalog", "-p", cat, *args)


def _rows(xorq_bin: str, cat: Path, alias: str) -> list[str]:
    r = _cat(xorq_bin, cat, "run", alias, "--use-this-venv", "-o", "-", "-f", "csv")
    assert r.returncode == 0, r.stderr
    return r.stdout.strip().splitlines()


@pytest.fixture
def cat(xorq_bin: str, tmp_path: Path) -> Path:
    c = tmp_path / "cat"
    r = _run(xorq_bin, "catalog", "-p", c, "init")
    assert r.returncode == 0, r.stderr
    return c


@pytest.fixture
def orders_db(tmp_path: Path) -> Path:
    db = tmp_path / "app.db"
    con = sqlite3.connect(db)
    con.execute("create table orders(id integer, amt real, cust text)")
    con.executemany("insert into orders values (?,?,?)", [(1, 10, "a"), (2, 20, "b"), (3, 5, "a")])
    con.commit()
    con.close()
    return db


def _sqlite_entries(xorq_bin: str, tmp: Path, cat: Path, db: Path) -> None:
    _build_add(xorq_bin, tmp, cat, "src",
               f"import xorq.api as xo\nexpr = xo.sqlite.connect({str(db)!r}).table('orders')\n",
               "orders")
    r = _cat(xorq_bin, cat, "compose", "orders", "--use-this-venv",
             "-c", "source.group_by('cust').agg(total=source.amt.sum())", "-a", "by-cust")
    assert r.returncode == 0, r.stdout + r.stderr


def test_check_sources_probes_sqlite_and_rebase_follows_rename(
    xorq_bin: str, tmp_path: Path, cat: Path, orders_db: Path
) -> None:
    _sqlite_entries(xorq_bin, tmp_path, cat, orders_db)

    r = _cat(xorq_bin, cat, "check-sources", "by-cust")
    assert r.returncode == 0 and "DatabaseTable orders: equal" in r.stdout, r.stdout + r.stderr

    con = sqlite3.connect(orders_db)
    con.execute("alter table orders rename column amt to amount")
    con.commit()
    con.close()

    r = _cat(xorq_bin, cat, "check-sources", "by-cust")
    assert r.returncode == 3, r.stdout + r.stderr
    assert "changed" in r.stdout and "recorded:" in r.stdout and "live:" in r.stdout

    old = _cat(xorq_bin, cat, "show", "by-cust").stdout.splitlines()[0].split()[-1]

    r = _cat(xorq_bin, cat, "rebase", "by-cust", "--move-aliases", "--no-sync")
    assert r.returncode == 4, r.stdout + r.stderr
    assert "--rename <source> <old> <new>" in r.stderr

    r = _cat(xorq_bin, cat, "rebase", "by-cust", "--dry-run", "--no-sync",
             "--rename", "orders", "amt", "amount")
    assert r.returncode == 3, r.stdout + r.stderr

    r = _cat(xorq_bin, cat, "rebase", "by-cust", "--move-aliases", "--no-sync",
             "--rename", "orders", "amt", "amount")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Output:" in r.stderr and "Moved alias 'by-cust'" in r.stderr
    new = r.stdout.strip().splitlines()[-1]
    assert new != old

    show = _cat(xorq_bin, cat, "show", "by-cust").stdout
    assert f"Rebased from:   {old}" in show
    assert sorted(_rows(xorq_bin, cat, "by-cust")[1:]) == ['"a",15', '"b",20']


def test_bundled_file_is_not_probed_and_swaps_onto_refreshed_file(
    xorq_bin: str, tmp_path: Path, cat: Path
) -> None:
    csv = tmp_path / "pay.csv"
    csv.write_text("id,amount\n1,10\n2,20\n")
    build = _build_add(xorq_bin, tmp_path, cat, "pay",
                       f"import xorq.api as xo\nexpr = xo.deferred_read_csv({str(csv)!r})\n", "pay")
    csv.write_text("id,amount\n1,10\n2,20\n3,30\n")

    r = _cat(xorq_bin, cat, "check-sources", "pay")
    assert r.returncode == 0 and "no external sources" in r.stdout, r.stdout + r.stderr
    assert len(_rows(xorq_bin, cat, "pay")) == 3  # header + the 2 bundled rows

    (archived,) = (build / "reads").iterdir()
    r = _cat(xorq_bin, cat, "rebase", "pay", "--swap", f"reads/{archived.name}", csv,
             "--move-aliases", "--no-sync")
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(_rows(xorq_bin, cat, "pay")) == 4


def test_pin_needs_materialized_cache(
    xorq_bin: str, tmp_path: Path, cat: Path, orders_db: Path
) -> None:
    _sqlite_entries(xorq_bin, tmp_path, cat, orders_db)
    r = _cat(xorq_bin, cat, "compose", "orders", "--use-this-venv",
             "-c", "source.cache().group_by('cust').agg(n=xo._.id.count())", "-a", "cached-n")
    assert r.returncode == 0, r.stdout + r.stderr

    r = _cat(xorq_bin, cat, "pin", "cached-n", "-a", "pinned", "--no-sync")
    assert r.returncode != 0
    assert "unmaterialized cache" in r.stdout + r.stderr

    r = _cat(xorq_bin, cat, "pin", "cached-n", "-e", "-a", "pinned", "--no-sync")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _cat(xorq_bin, cat, "show", "pinned").stdout.splitlines()[0] != \
        _cat(xorq_bin, cat, "show", "cached-n").stdout.splitlines()[0]
    assert sorted(_rows(xorq_bin, cat, "pinned")[1:]) == ['"a",2', '"b",1']


def _git(*args: object, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-c", "protocol.file.allow=always", *map(str, args)],
        capture_output=True, text=True, cwd=cwd,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"},
    )


def _xorq_git_ok(xorq_bin: str, *args: object, cwd: Path) -> subprocess.CompletedProcess:
    # local file:// submodules need protocol.file.allow; a real git URL doesn't
    env = {**os.environ, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "protocol.file.allow",
           "GIT_CONFIG_VALUE_0": "always", "SOURCE_DATE_EPOCH": "0"}
    return subprocess.run([xorq_bin, *map(str, args)], capture_output=True, text=True, cwd=cwd, env=env)


def test_ledger_as_project_submodule(xorq_bin: str, tmp_path: Path) -> None:
    """§3: a pushed ledger attaches to a project with `-u <url> -r .` (submodule with the real URL,
    on a branch); writes push; `-r` again fails; a teammate's recursive clone reads it, is on a
    detached HEAD that refuses writes, and `--no-sync` then `push` batches. `-n -r . init` writes a
    URL the recursive clone can't resolve."""
    ledger_remote, proj_remote = tmp_path / "pay-ledger.git", tmp_path / "proj.git"
    _git("init", "-q", "--bare", "-b", "main", ledger_remote)
    _git("init", "-q", "--bare", "-b", "main", proj_remote)
    seed = tmp_path / "seed"
    assert _xorq_git_ok(xorq_bin, "catalog", "-p", seed, "init", "--remote-url", ledger_remote, cwd=tmp_path).returncode == 0
    assert _xorq_git_ok(xorq_bin, "catalog", "-p", seed, "push", cwd=tmp_path).returncode == 0

    proj = tmp_path / "proj"
    proj.mkdir()
    _git("init", "-q", "-b", "main", cwd=proj)
    _git("commit", "-q", "--allow-empty", "-m", "init", cwd=proj)
    r = _xorq_git_ok(xorq_bin, "catalog", "-u", ledger_remote, "-r", ".", "info", cwd=proj)
    assert r.returncode == 0, r.stdout + r.stderr
    sub = proj / ".xorq" / "catalogs" / "pay-ledger"
    assert f"url = {ledger_remote}" in (proj / ".gitmodules").read_text()
    assert _git("branch", "--show-current", cwd=sub).stdout.strip() == "main"
    r = _xorq_git_ok(xorq_bin, "catalog", "-u", ledger_remote, "-r", ".", "info", cwd=proj)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "already exists" in r.stdout + r.stderr

    csv = tmp_path / "pay.csv"
    csv.write_text("id,amount\n1,10\n2,20\n")
    _build_add(xorq_bin, tmp_path, sub, "pay", f"import xorq.api as xo\nexpr = xo.deferred_read_csv({str(csv)!r})\n", "payments")
    assert "aliases payments" in _git("log", "--oneline", "main", cwd=ledger_remote).stdout  # add pushed

    _git("add", ".", cwd=proj)
    _git("commit", "-qm", "ledger", cwd=proj)
    _git("remote", "add", "origin", proj_remote, cwd=proj)
    _git("push", "-q", "origin", "main", cwd=proj)
    clone = tmp_path / "c"
    assert _git("clone", "-q", "--recurse-submodules", proj_remote, clone).returncode == 0
    csub = clone / ".xorq" / "catalogs" / "pay-ledger"
    assert "payments" in _cat(xorq_bin, csub, "list-aliases").stdout

    r = _cat(xorq_bin, csub, "compose", "payments", "--use-this-venv", "-c", "source.filter(source.amount > 15)", "-a", "big")
    assert r.returncode != 0 and "HEAD is detached" in r.stdout + r.stderr
    _git("switch", "-q", "main", cwd=csub)
    entry = _cat(xorq_bin, csub, "show", "payments").stdout.splitlines()[0].split()[-1]
    assert _cat(xorq_bin, csub, "add-alias", entry, "payments-prod", "--no-sync").returncode == 0
    assert "payments-prod" not in _git("log", "--oneline", "main", cwd=ledger_remote).stdout
    assert _cat(xorq_bin, csub, "push").returncode == 0
    assert "payments-prod" in _git("log", "--oneline", "main", cwd=ledger_remote).stdout


def test_name_root_repo_init_writes_unclonable_url(xorq_bin: str, tmp_path: Path) -> None:
    """§3 pitfall: `-n <name> -r . init` records `./.xorq/catalogs/<name>` as the submodule URL."""
    proj = tmp_path / "proj"
    proj.mkdir()
    _git("init", "-q", "-b", "main", cwd=proj)
    _git("commit", "-q", "--allow-empty", "-m", "init", cwd=proj)
    r = _xorq_git_ok(xorq_bin, "catalog", "-n", "pay", "-r", ".", "init", cwd=proj)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "url = ./.xorq/catalogs/pay" in (proj / ".gitmodules").read_text()
