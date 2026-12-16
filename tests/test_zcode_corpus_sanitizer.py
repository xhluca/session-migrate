"""Focused tests for the exact ZCode native-corpus sanitizer."""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path
from types import ModuleType

import pytest

from session_migrate.formats import zcode

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/native_corpus/v1/sources/zcode/0.15.2/portable-rich"
SCRIPT = ROOT / "scripts/native-corpus/sanitize-zcode.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sanitize_zcode_corpus", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_zcode_sanitizer_replacement_map_is_schema_preserving() -> None:
    sanitizer = _load()
    counts = {"capture_paths": 0}
    value = {
        "cwd": "C:\\Projects\\acme-widgets\\src\\tool.py",
        "slashed": "C:/Projects/acme-widgets/dist",
        "fragment": "acme-widgets",
        "user": "Example Operator",
        "nested": ["C:/Projects/acme-widgets/x", {"safe": 1}],
    }
    result = sanitizer._replace(
        value,
        sanitizer._replacement_map("C:\\Projects\\acme-widgets", "Example Operator"),
        counts,
    )
    assert result == {
        "cwd": "//fixture/work\\src\\tool.py",
        "slashed": "//fixture/work/dist",
        "fragment": "fixture-project",
        "user": "Fixture Operator",
        "nested": ["//fixture/work/x", {"safe": 1}],
    }
    assert counts == {"capture_paths": 5}


def test_zcode_sanitizer_replacement_map_skips_identity_entries() -> None:
    sanitizer = _load()
    assert sanitizer._replacement_map(sanitizer.PUBLIC_CWD, None) == {}
    assert sanitizer.FABRICATED_SESSION_ID.startswith("sess_")


def test_zcode_sanitizer_is_idempotent_on_reviewed_public_rows(tmp_path: Path) -> None:
    sanitizer = _load()
    source = FIXTURE / "native/db.sqlite"
    tasks_source = FIXTURE / "native/tasks-index.sqlite"

    counts = sanitizer.sanitize_database(
        source,
        tmp_path / "db.sqlite",
        tasks_source=tasks_source,
        tasks_destination=tmp_path / "tasks-index.sqlite",
        session_id=sanitizer.FABRICATED_SESSION_ID,
        source_cwd=sanitizer.PUBLIC_CWD,
    )

    assert counts == {}
    # Deterministic rebuild: the rerun reproduces the reviewed bytes exactly.
    assert (tmp_path / "db.sqlite").read_bytes() == source.read_bytes()
    assert (tmp_path / "tasks-index.sqlite").read_bytes() == tasks_source.read_bytes()
    parsed = zcode.parse_session(tmp_path / "db.sqlite", sanitizer.FABRICATED_SESSION_ID)
    assert parsed.cwd == Path("//fixture/work")
    assert parsed.cli_version == "0.15.2"
    assert parsed.event_counts() == {
        "message": 4,
        "opaque": 16,
        "thinking": 4,
        "tool_call": 11,
        "tool_result": 11,
    }
    with sqlite3.connect(tmp_path / "tasks-index.sqlite") as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_zcode_sanitizer_rejects_unreviewed_capture(tmp_path: Path) -> None:
    sanitizer = _load()
    source = FIXTURE / "native/db.sqlite"
    tasks_source = FIXTURE / "native/tasks-index.sqlite"
    tampered = tmp_path / "tampered-store" / "db.sqlite"
    tampered.parent.mkdir(parents=True)
    raw = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    public = sqlite3.connect(tampered)
    try:
        raw.backup(public)
    finally:
        public.close()
        raw.close()
    with sqlite3.connect(tampered) as db:
        db.execute("UPDATE session SET version = '9.9.9'")

    with pytest.raises(RuntimeError, match="reviewed ZCode"):
        sanitizer.sanitize_database(
            tampered,
            tmp_path / "out.sqlite",
            tasks_source=tasks_source,
            tasks_destination=tmp_path / "tasks.sqlite",
            session_id=sanitizer.FABRICATED_SESSION_ID,
            source_cwd=sanitizer.PUBLIC_CWD,
        )


def test_zcode_sanitizer_rejects_missing_reviewed_session(tmp_path: Path) -> None:
    sanitizer = _load()
    source = FIXTURE / "native/db.sqlite"
    tasks_source = FIXTURE / "native/tasks-index.sqlite"

    with pytest.raises(RuntimeError, match="session or capture CWD is missing"):
        sanitizer.sanitize_database(
            source,
            tmp_path / "out.sqlite",
            tasks_source=tasks_source,
            tasks_destination=tmp_path / "tasks.sqlite",
            session_id="sess_00000000-0000-4000-8000-000000000000",
            source_cwd=sanitizer.PUBLIC_CWD,
        )
