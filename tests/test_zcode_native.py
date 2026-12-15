"""Opt-in credential-free native gate for the exact ZCode 0.18.4 CLI.

The gate builds no provider client and sends no model request. Point
``SESSION_MIGRATE_ZCODE_BIN`` at the pinned built ``zcode.cjs`` bundle with
Node.js on PATH to run the official ``storage-migrate`` database-startup check
against an isolated native store.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
from native_corpus.loader import load_standalone_fixture
from native_corpus.route_oracle import parse_native_fixture

from session_migrate.formats import zcode

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/native_corpus/v1/sources/zcode/0.15.2/portable-rich"
PINNED_REVISION = "82a618d43999f50b22115cfba5d602ec2c6b9e8b"

_TASKS_SCHEMA = """
CREATE TABLE tasks (
  workspace_key TEXT,
  workspace_path TEXT,
  workspace_identity TEXT,
  task_id TEXT,
  title TEXT,
  task_status TEXT,
  provider TEXT,
  mode TEXT,
  model TEXT,
  migration_source TEXT,
  forked_from_task_id TEXT,
  created_at INTEGER,
  updated_at INTEGER,
  unread_at INTEGER,
  pinned INTEGER DEFAULT 0,
  archived INTEGER DEFAULT 0,
  deleted INTEGER DEFAULT 0,
  title_overridden INTEGER DEFAULT 0,
  meta_json TEXT,
  searchable_text TEXT,
  cli_title TEXT,
  cli_title_source TEXT,
  cli_created_at INTEGER,
  cli_updated_at INTEGER,
  cli_last_outcome TEXT,
  cli_deleted INTEGER,
  host_id TEXT,
  root_path TEXT,
  project_id TEXT,
  sort_order INTEGER,
  PRIMARY KEY (workspace_key, task_id)
);
"""

_binary_value = os.environ.get("SESSION_MIGRATE_ZCODE_BIN")
if not _binary_value:
    pytest.skip(
        "set SESSION_MIGRATE_ZCODE_BIN to the built ZCode 0.18.4 CLI bundle",
        allow_module_level=True,
    )
_node = shutil.which("node")
if _node is None:
    pytest.skip(
        "node is not on PATH; install Node.js 24.14.0 to run the ZCode gate",
        allow_module_level=True,
    )
BINARY = Path(_binary_value)


def _native_binary() -> Path:
    revision = os.environ.get("SESSION_MIGRATE_ZCODE_REVISION")
    if revision is not None:
        assert revision == PINNED_REVISION
    assert BINARY.is_file(), f"SESSION_MIGRATE_ZCODE_BIN does not exist: {BINARY}"
    return BINARY


def _environment(home: Path, database: Path, temporary: Path) -> dict[str, str]:
    temporary.mkdir(mode=0o700, parents=True, exist_ok=True)
    environment = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "ZCODE_SESSION_DB_PATH": str(database),
        "TERM": "dumb",
        "NO_COLOR": "1",
        "TMPDIR": str(temporary),
        "TEMP": str(temporary),
        "TMP": str(temporary),
    }
    for key in ("LANG", "LC_ALL", "LC_CTYPE", "SYSTEMROOT"):
        value = os.environ.get(key)
        if value:
            environment[key] = value
    return environment


def _run_cli(
    binary: Path,
    arguments: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(_node), str(binary), *arguments],
        cwd=cwd,
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _build_installed_home(tmp_path: Path, binary: Path) -> tuple[Path, Path]:
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    work = tmp_path / "work"
    work.mkdir(mode=0o700)
    temporary = tmp_path / "tmp"
    temporary.mkdir(mode=0o700)
    database = zcode.database_path(home)
    environment = _environment(home, database, temporary)

    version = _run_cli(binary, ["--version"], cwd=work, environment=environment)
    assert version.returncode == 0, (version.stdout, version.stderr)
    assert version.stdout.strip() == zcode.PINNED_ZCODE_VERSION

    # Let the exact CLI create and migrate its own session store first.
    bootstrapped = _run_cli(binary, ["storage-migrate"], cwd=work, environment=environment)
    assert bootstrapped.returncode == 0, (bootstrapped.stdout, bootstrapped.stderr)
    assert database.is_file()

    tasks = zcode.tasks_index_path(home)
    tasks.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(tasks) as db:
        db.executescript(_TASKS_SCHEMA)

    fixture = load_standalone_fixture(FIXTURE)
    session = parse_native_fixture(fixture, tmp_path / "materialized")
    data, _ = zcode.serialize(session, session_id=session.session_id, cwd=session.cwd)
    installed = zcode.install_native_bytes(data, home, session.session_id)
    assert installed == database
    return home, database


def test_zcode_writer_output_is_accepted_by_pinned_cli(tmp_path: Path) -> None:
    binary = _native_binary()
    home, database = _build_installed_home(tmp_path, binary)
    environment = _environment(home, database, tmp_path / "tmp")
    before = hashlib.sha256(database.read_bytes()).hexdigest()

    result = _run_cli(
        binary,
        ["storage-migrate"],
        cwd=tmp_path / "work",
        environment=environment,
    )

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert result.stderr == ""
    assert json.loads(result.stdout) == {
        "version": 1,
        "kind": "storage-migrated",
        "applied": [],
        "backupSkipped": False,
    }
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_zcode_corrupted_migration_ledger_is_rejected(tmp_path: Path) -> None:
    binary = _native_binary()
    home, database = _build_installed_home(tmp_path, binary)

    corrupted_home = tmp_path / "corrupted-home"
    corrupted_home.mkdir(mode=0o700)
    corrupted_database = zcode.database_path(corrupted_home)
    corrupted_database.parent.mkdir(parents=True)
    shutil.copy2(database, corrupted_database)
    corrupted_tasks = zcode.tasks_index_path(corrupted_home)
    corrupted_tasks.parent.mkdir(parents=True)
    shutil.copy2(zcode.tasks_index_path(home), corrupted_tasks)
    migration_id = "0027_session_owner_project_path"
    with sqlite3.connect(corrupted_database) as db:
        changed = db.execute(
            "UPDATE schema_migration SET checksum = ? WHERE id = ?",
            ("0" * 64, migration_id),
        ).rowcount
    assert changed == 1

    environment = _environment(corrupted_home, corrupted_database, tmp_path / "tmp")
    result = _run_cli(
        binary,
        ["storage-migrate"],
        cwd=tmp_path / "work",
        environment=environment,
    )

    assert result.returncode == 1
    assert result.stdout == ""
    assert migration_id in result.stderr
    assert "checksum mismatch" in result.stderr
