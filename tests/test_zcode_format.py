import base64
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from session_migrate.errors import SessionMigrateError
from session_migrate.formats import zcode
from session_migrate.model import AgentFormat, Event, EventKind, Provenance, Role, Session

SESSION_ID = "sess_1caef2dc-0414-4aea-8f75-9a68d882d7cf"
OTHER_ID = "sess_374da49c-c1e8-42f4-9e78-3a526ff74cf3"
TARGET_UUID = "0d2c4e6f-8aaa-4bbb-8ccc-4ddd4eee4fff"
PNG_BYTES = b"\x89PNG\r\n\x1a\nsynthetic-zcode-image"
PNG_URL = "data:image/png;base64," + base64.b64encode(PNG_BYTES).decode()

_SCHEMA = """
CREATE TABLE session (
  id text primary key,
  project_id text not null,
  workspace_id text,
  parent_id text,
  slug text not null,
  directory text not null,
  path text,
  title text not null,
  version text not null,
  share_url text,
  summary_additions integer,
  summary_deletions integer,
  summary_files integer,
  summary_diffs text,
  revert text,
  permission text,
  time_created integer not null,
  time_updated integer not null,
  time_compacting integer,
  time_archived integer,
  task_type text not null default 'interactive',
  title_source text not null default 'first_input'
    check(title_source in ('default', 'first_input', 'generated', 'custom')),
  title_message_id text,
  time_title_updated integer,
  trace_id text,
  time_deleted integer,
  last_outcome text,
  owner_project_path text
);
CREATE TABLE message (
  id text primary key,
  session_id text not null references session(id) on delete cascade,
  time_created integer not null,
  time_updated integer not null,
  data text not null,
  sequence integer
);
CREATE TABLE part (
  id text primary key,
  message_id text not null references message(id) on delete cascade,
  session_id text not null,
  time_created integer not null,
  time_updated integer not null,
  data text not null,
  sequence integer
);
CREATE TABLE schema_migration (
  id text primary key,
  checksum text,
  app_version text,
  time_applied integer
);
CREATE TABLE session_purge (
  session_id text primary key,
  root_id text,
  operation_id text,
  retained_artifacts text,
  workspace_path text,
  workspace_identity text,
  state text,
  owner_project_path text
);
"""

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


def create_store(root: Path) -> Path:
    """Build one initialized ``.zcode`` home matching the pinned 0.18.4 schema."""

    database = zcode.database_path(root)
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as db:
        db.executescript(_SCHEMA)
        db.executemany(
            "INSERT INTO schema_migration(id, checksum, app_version, time_applied)"
            " VALUES (?, ?, ?, 0)",
            [
                (migration_id, checksum, "0.18.4")
                for migration_id, checksum in zcode.ZCODE_MIGRATIONS
            ],
        )
    tasks = zcode.tasks_index_path(root)
    tasks.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(tasks) as db:
        db.executescript(_TASKS_SCHEMA)
    artifacts = zcode.artifacts_root(root)
    artifacts.mkdir(parents=True)
    return root


def portable_session(tmp_path: Path, *, title: str = "Fix timeline merging") -> Session:
    events = (
        Event(
            EventKind.MESSAGE,
            Provenance(0, "user"),
            role=Role.USER,
            text="ZCODE_USER_ALPHA",
            timestamp="2026-08-30T12:00:00Z",
        ),
        Event(
            EventKind.CONTEXT,
            Provenance(0, "user", block_index=1),
            role=Role.USER,
            timestamp="2026-08-30T12:00:00Z",
            payload={"block_type": "image", "image_url": PNG_URL},
        ),
        Event(
            EventKind.MESSAGE,
            Provenance(1, "assistant"),
            role=Role.ASSISTANT,
            text="ZCODE_ASSISTANT_BETA",
            timestamp="2026-08-30T12:00:01Z",
        ),
        Event(
            EventKind.THINKING,
            Provenance(1, "assistant", block_index=1),
            role=Role.ASSISTANT,
            text="PRIVATE_ZCODE_THOUGHT",
            timestamp="2026-08-30T12:00:01Z",
            payload={"signature": "provider-signature"},
        ),
        Event(
            EventKind.TOOL_CALL,
            Provenance(1, "assistant", block_index=2),
            role=Role.ASSISTANT,
            timestamp="2026-08-30T12:00:01Z",
            tool_name="read_file",
            tool_call_id="call-zcode-1",
            payload={"input": {"path": "src/timeline.py"}},
        ),
        Event(
            EventKind.TOOL_RESULT,
            Provenance(2, "tool"),
            role=Role.TOOL,
            text="ZCODE_RESULT_GAMMA",
            timestamp="2026-08-30T12:00:02Z",
            tool_call_id="call-zcode-1",
            payload={"is_error": False},
        ),
        Event(
            EventKind.TOOL_CALL,
            Provenance(3, "assistant"),
            role=Role.ASSISTANT,
            timestamp="2026-08-30T12:00:03Z",
            tool_name="run_command",
            tool_call_id="call-zcode-2",
            payload={"input": {"command": "make test"}},
        ),
        Event(
            EventKind.TOOL_RESULT,
            Provenance(4, "tool"),
            role=Role.TOOL,
            text="ZCODE_ERROR_DELTA",
            timestamp="2026-08-30T12:00:04Z",
            tool_call_id="call-zcode-2",
            payload={"is_error": True},
        ),
        Event(
            EventKind.COMPACTION,
            Provenance(5, "compaction"),
            role=Role.SYSTEM,
            text="ZCODE_SUMMARY_EPSILON",
            timestamp="2026-08-30T12:00:05Z",
            payload={"has_boundary_metadata": True},
        ),
        Event(
            EventKind.MESSAGE,
            Provenance(6, "user"),
            role=Role.USER,
            text="ZCODE_POST_COMPACTION_ZETA",
            timestamp="2026-08-30T12:00:06Z",
        ),
        Event(
            EventKind.MESSAGE,
            Provenance(7, "assistant"),
            role=Role.ASSISTANT,
            text="ZCODE_FINAL_ETA",
            timestamp="2026-08-30T12:00:07Z",
        ),
    )
    return Session(
        source_format=AgentFormat.CLAUDE,
        source_path=tmp_path / "source.jsonl",
        source_sha256="0" * 64,
        session_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        cwd=tmp_path,
        started_at="2026-08-30T12:00:00Z",
        cli_version="2.1.209",
        model="fixture-model",
        title=title,
        events=events,
        raw_record_count=len(events),
        model_provider="anthropic",
    )


def serialized(tmp_path: Path, *, session_id: str = TARGET_UUID) -> bytes:
    data, _ = zcode.serialize(
        portable_session(tmp_path),
        session_id=session_id,
        cwd=tmp_path,
    )
    return data


def installed(tmp_path: Path) -> tuple[Path, bytes]:
    data = serialized(tmp_path)
    home = create_store(tmp_path / "zcode-home")
    database = zcode.install_native_bytes(data, home, zcode.native_session_id(TARGET_UUID))
    return database, data


def bundle_with_artifact_id(tmp_path: Path, artifact_id: str) -> bytes:
    """Rewrite the single generated artifact ID together with its file part URL."""

    value = json.loads(serialized(tmp_path))
    original_id = value["artifacts"][0]["id"]
    session_id = zcode.native_session_id(TARGET_UUID)
    original_url = f"zcode-artifact://{session_id}/{original_id}"
    tampered_url = f"zcode-artifact://{session_id}/{artifact_id}"
    value["artifacts"][0]["id"] = artifact_id
    for message in value["messages"]:
        for part in message["parts"]:
            if part["data"].get("url") == original_url:
                part["data"]["url"] = tampered_url
    return json.dumps(value).encode()


@pytest.mark.parametrize(
    "value,expected",
    [
        ("sess_bee6600f-77d4-4728-8034-aa7630ed681a", "sess_bee6600f-77d4-4728-8034-aa7630ed681a"),
        ("bee6600f-77d4-4728-8034-aa7630ed681a", "sess_bee6600f-77d4-4728-8034-aa7630ed681a"),
        (
            "sess_subagent_agent_0aa20505-b6cc-4547-a425-cd969d404406",
            "sess_subagent_agent_0aa20505-b6cc-4547-a425-cd969d404406",
        ),
    ],
)
def test_zcode_native_session_ids_accept_uuids_and_slugs(value: str, expected: str) -> None:
    assert zcode.normalized_session_id(value) == expected


@pytest.mark.parametrize("value", ["", "sess_", "session_other", "has space", "sess_../escape"])
def test_zcode_native_session_ids_fail_closed(value: str) -> None:
    with pytest.raises(SessionMigrateError, match="sess_<uuid>"):
        zcode.normalized_session_id(value)


def test_zcode_data_roots_and_paths_are_environment_aware(tmp_path: Path) -> None:
    assert zcode.data_home(tmp_path, environ={}) == tmp_path / ".zcode"
    assert zcode.data_home(tmp_path, environ={"ZCODE_HOME": str(tmp_path / "custom")}) == (
        tmp_path / "custom"
    )
    root = tmp_path / "home"
    assert zcode.database_path(root) == root / "cli" / "db" / "db.sqlite"
    assert zcode.tasks_index_path(root) == root / "v2" / "tasks-index.sqlite"
    assert zcode.artifacts_root(root) == root / "cli" / "artifacts"
    database = zcode.database_path(root)
    assert zcode.database_path(database) == database
    assert zcode.home_root(database) == root
    assert zcode.resume_command(TARGET_UUID) == (
        "zcode",
        "--resume",
        zcode.native_session_id(TARGET_UUID),
    )


def test_zcode_project_ids_mirror_the_cli_slug_formula() -> None:
    assert zcode.project_id_from_directory(Path(r"C:\Projects\acme-widgets")) == (
        "proj_c-projects-acme-widgets"
    )
    assert zcode.project_id_from_directory(Path("/home/user/Records App")) == (
        "proj_home-user-records-app"
    )


def test_zcode_bundle_round_trip_preserves_messages_tools_image_and_metadata(
    tmp_path: Path,
) -> None:
    data, dropped = zcode.serialize(
        portable_session(tmp_path),
        session_id=TARGET_UUID,
        cwd=tmp_path,
    )
    parsed_bundle = zcode.validate_native_bytes(data, TARGET_UUID)
    home = create_store(tmp_path / "native")
    database = zcode.install_native_bytes(data, home, zcode.native_session_id(TARGET_UUID))
    source = zcode.parse_session(database, zcode.native_session_id(TARGET_UUID))

    assert parsed_bundle.cli_version == zcode.PINNED_ZCODE_VERSION
    assert parsed_bundle.session["title"] == "Fix timeline merging"
    assert parsed_bundle.session["directory"] == str(tmp_path)
    assert parsed_bundle.session["version"] == zcode.PINNED_ZCODE_VERSION
    assert parsed_bundle.task["provider"] == "glm"
    assert parsed_bundle.task["workspace_key"] == str(tmp_path)
    assert zcode.native_record_count(data) == 16
    assert dropped == {
        "compaction:boundary_metadata": 1,
        "thinking:private": 1,
        "thinking:provider_payload": 1,
    }
    assert source.source_format == AgentFormat.ZCODE
    assert source.source_path == Path(f"zcode:{zcode.native_session_id(TARGET_UUID)}")
    assert source.session_id == zcode.native_session_id(TARGET_UUID)
    assert source.cwd == tmp_path
    assert source.model == "fixture-model"
    assert source.title == "Fix timeline merging"
    assert source.event_counts() == {
        "compaction": 1,
        "context": 1,
        "message": 4,
        "tool_call": 2,
        "tool_result": 2,
    }
    image = next(event for event in source.events if event.kind == EventKind.CONTEXT)
    assert image.payload["image_url"] == PNG_URL
    calls = [event for event in source.events if event.kind == EventKind.TOOL_CALL]
    results = [event for event in source.events if event.kind == EventKind.TOOL_RESULT]
    assert [event.tool_call_id for event in calls] == ["call-zcode-1", "call-zcode-2"]
    assert all(event.tool_name for event in calls)
    assert [event.payload["is_error"] for event in results] == [False, True]
    assert results[0].text == "ZCODE_RESULT_GAMMA"
    assert results[1].text == "ZCODE_ERROR_DELTA"
    assert calls[0].payload["input"] == {"path": "src/timeline.py"}
    compaction = next(event for event in source.events if event.kind == EventKind.COMPACTION)
    assert compaction.text == "ZCODE_SUMMARY_EPSILON"
    assert all(event.text != "PRIVATE_ZCODE_THOUGHT" for event in source.events)


def test_zcode_installer_writes_both_stores_and_artifacts(tmp_path: Path) -> None:
    database, data = installed(tmp_path)
    home = zcode.home_root(database)
    session_id = zcode.native_session_id(TARGET_UUID)

    with sqlite3.connect(database) as db:
        row = db.execute(
            "SELECT project_id, slug, directory, version, task_type, trace_id"
            " FROM session WHERE id = ?",
            (session_id,),
        ).fetchone()
        assert row[0] == zcode.project_id_from_directory(tmp_path)
        assert row[1] == session_id
        assert row[2] == str(tmp_path)
        assert row[3] == zcode.PINNED_ZCODE_VERSION
        assert row[4] == "interactive"
        assert row[5] == f"zcode-{session_id}"
        sequences = db.execute(
            "SELECT sequence FROM message WHERE session_id = ? ORDER BY sequence", (session_id,)
        ).fetchall()
        assert [item for (item,) in sequences] == list(range(len(sequences)))
        sequences_are_dense = db.execute(
            "SELECT 1 FROM part WHERE session_id = ? AND sequence IS NULL", (session_id,)
        ).fetchone()
        assert sequences_are_dense is None
    with sqlite3.connect(zcode.tasks_index_path(home)) as db:
        row = db.execute(
            "SELECT title, provider, mode, task_status, model FROM tasks WHERE task_id = ?",
            (session_id,),
        ).fetchone()
        assert row == ("Fix timeline merging", "glm", "build", None, "fixture-model")
    artifact = zcode.artifacts_root(home) / session_id / "img-0001"
    assert artifact.read_bytes() == PNG_BYTES


def test_zcode_tool_times_live_inside_state_time(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    with sqlite3.connect(database) as db:
        row = db.execute(
            "SELECT data FROM part WHERE session_id = ? AND json_extract(data, '$.type') = 'tool'"
            " AND json_extract(data, '$.state.status') = 'completed'",
            (zcode.native_session_id(TARGET_UUID),),
        ).fetchone()
    state = json.loads(row[0])["state"]
    assert state["time"]["start"] == 1788091201000
    assert state["time"]["end"] == 1788091202000


def test_zcode_installer_refuses_overwrite_and_requires_initialized_stores(
    tmp_path: Path,
) -> None:
    data = serialized(tmp_path)
    home = create_store(tmp_path / "zcode-home")
    zcode.install_native_bytes(data, home, zcode.native_session_id(TARGET_UUID))
    with pytest.raises(SessionMigrateError, match="refusing to overwrite"):
        zcode.install_native_bytes(data, home, zcode.native_session_id(TARGET_UUID))
    with pytest.raises(SessionMigrateError, match="cannot inspect"):
        zcode.install_native_bytes(
            data, tmp_path / "uninitialized", zcode.native_session_id(TARGET_UUID)
        )


def test_zcode_install_dry_run_is_non_mutating_and_checks_collisions(tmp_path: Path) -> None:
    data = serialized(tmp_path)
    home = create_store(tmp_path / "zcode-home")
    candidate = zcode.install_native_bytes(
        data, home, zcode.native_session_id(TARGET_UUID), dry_run=True
    )
    assert candidate == zcode.database_path(home)
    with sqlite3.connect(zcode.database_path(home)) as db:
        assert db.execute("SELECT COUNT(*) FROM session").fetchone()[0] == 0
    zcode.install_native_bytes(data, home, zcode.native_session_id(TARGET_UUID))
    with pytest.raises(SessionMigrateError, match="refusing to overwrite"):
        zcode.install_native_bytes(data, home, zcode.native_session_id(TARGET_UUID), dry_run=True)


def test_zcode_install_failure_compensates_session_and_new_task_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = serialized(tmp_path)
    home = create_store(tmp_path / "zcode-home")
    session_id = zcode.native_session_id(TARGET_UUID)

    def failing_fsync(path: Path) -> None:
        raise SessionMigrateError("injected artifact publication failure")

    monkeypatch.setattr(zcode, "_fsync_directory", failing_fsync)
    with pytest.raises(SessionMigrateError, match="failed while publishing artifacts"):
        zcode.install_native_bytes(data, home, session_id)

    with sqlite3.connect(zcode.database_path(home)) as db:
        assert db.execute("SELECT 1 FROM session WHERE id = ?", (session_id,)).fetchone() is None
        assert (
            db.execute("SELECT 1 FROM message WHERE session_id = ?", (session_id,)).fetchone()
            is None
        )
    with sqlite3.connect(zcode.tasks_index_path(home)) as db:
        assert db.execute("SELECT 1 FROM tasks WHERE task_id = ?", (session_id,)).fetchone() is None
    assert not (zcode.artifacts_root(home) / session_id).exists()

    monkeypatch.undo()
    zcode.install_native_bytes(data, home, session_id)
    with sqlite3.connect(zcode.database_path(home)) as db:
        present = db.execute("SELECT 1 FROM session WHERE id = ?", (session_id,)).fetchone()
        assert present is not None


def test_zcode_install_failure_restores_preexisting_task_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = serialized(tmp_path)
    home = create_store(tmp_path / "zcode-home")
    session_id = zcode.native_session_id(TARGET_UUID)
    tasks = zcode.tasks_index_path(home)

    with sqlite3.connect(tasks) as db:
        db.execute(
            "INSERT INTO tasks (workspace_key, workspace_path, workspace_identity, task_id,"
            " title, task_status, provider, mode, created_at, updated_at, unread_at,"
            " meta_json, searchable_text) VALUES (?, ?, ?, ?, 'Legacy title', 'completed',"
            " 'glm', 'build', 1, 2, 3, '{}', 'legacy text')",
            (str(tmp_path), str(tmp_path), str(tmp_path), session_id),
        )

    def failing_fsync(path: Path) -> None:
        raise SessionMigrateError("injected artifact publication failure")

    monkeypatch.setattr(zcode, "_fsync_directory", failing_fsync)
    with pytest.raises(SessionMigrateError, match="failed while publishing artifacts"):
        zcode.install_native_bytes(data, home, session_id)

    with sqlite3.connect(tasks) as db:
        row = db.execute(
            "SELECT title, task_status, created_at, updated_at, searchable_text"
            " FROM tasks WHERE task_id = ?",
            (session_id,),
        ).fetchone()
        assert row == ("Legacy title", "completed", 1, 2, "legacy text")
    with sqlite3.connect(zcode.database_path(home)) as db:
        assert db.execute("SELECT 1 FROM session WHERE id = ?", (session_id,)).fetchone() is None


def test_zcode_shared_store_lists_and_selects_multiple_logical_sessions(
    tmp_path: Path,
) -> None:
    database, _ = installed(tmp_path)
    other_data, _ = zcode.serialize(
        replace(portable_session(tmp_path), title="Review auth boundary"),
        session_id=OTHER_ID,
        cwd=tmp_path,
    )
    zcode.install_native_bytes(
        other_data, zcode.home_root(database), zcode.native_session_id(OTHER_ID)
    )
    summaries = zcode.list_sessions(database)
    assert len(summaries) == 2
    assert {item.session_id for item in summaries} == {
        zcode.native_session_id(TARGET_UUID),
        zcode.native_session_id(OTHER_ID),
    }
    assert all(item.cli_version is not None for item in summaries)
    assert (
        zcode.parse_session(database, zcode.native_session_id(OTHER_ID)).title
        == "Review auth boundary"
    )
    with pytest.raises(SessionMigrateError, match="requires an explicit session ID"):
        zcode.parse_session(database)


def test_zcode_session_digest_ignores_unrelated_shared_store_changes(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    before = zcode.parse_session(database, zcode.native_session_id(TARGET_UUID)).source_sha256
    other_data, _ = zcode.serialize(
        portable_session(tmp_path),
        session_id=OTHER_ID,
        cwd=tmp_path,
    )
    zcode.install_native_bytes(
        other_data, zcode.home_root(database), zcode.native_session_id(OTHER_ID)
    )
    assert (
        zcode.parse_session(database, zcode.native_session_id(TARGET_UUID)).source_sha256 == before
    )


def test_zcode_portable_rewrites_keep_compaction_semantics_stable(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    first = zcode.parse_session(database, zcode.native_session_id(TARGET_UUID))
    second_data, _ = zcode.serialize(
        first,
        session_id=OTHER_ID,
        cwd=tmp_path,
    )
    second_home = create_store(tmp_path / "second")
    second_database = zcode.install_native_bytes(
        second_data, second_home, zcode.native_session_id(OTHER_ID)
    )
    second = zcode.parse_session(second_database, zcode.native_session_id(OTHER_ID))
    first_compactions = [event.text for event in first.events if event.kind == EventKind.COMPACTION]
    second_compactions = [
        event.text for event in second.events if event.kind == EventKind.COMPACTION
    ]
    assert first_compactions == second_compactions == ["ZCODE_SUMMARY_EPSILON"]


def _native_rows(database: Path, session_id: str) -> list[tuple[str, str, str]]:
    with sqlite3.connect(database) as db:
        return db.execute(
            "SELECT id, sequence, data FROM message WHERE session_id = ?"
            " ORDER BY sequence IS NULL, sequence, time_created, rowid",
            (session_id,),
        ).fetchall()


def test_zcode_reader_drops_model_only_and_reads_native_shapes(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    session_id = zcode.native_session_id(TARGET_UUID)
    reminder_id = "msg_native_reminder_0001"
    summary_id = "msg_native_summary_0001"
    reminder_data = json.dumps(
        {
            "role": "user",
            "time": {"created": 1783924806000},
            "agent": "zcode-agent",
            "metadata": {"source": "todo_reminder", "visibility": "model-only"},
            "modelSelection": {"providerId": "builtin:zai-coding-plan", "modelId": "GLM-5.2"},
            "model": {},
            "visibility": "model-only",
        }
    )
    legacy_assistant = json.dumps(
        {
            "role": "assistant",
            "time": {"created": 1783924807000, "completed": 1783924807000},
            "modelID": "GLM-5.3",
            "providerID": "builtin:zai-coding-plan",
            "mode": "yolo",
            "agent": "zcode-agent",
            "cost": 0,
            "tokens": {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}},
            "finish": "stop",
        }
    )
    with sqlite3.connect(database) as db:
        db.execute(
            "INSERT INTO message(id, session_id, time_created, time_updated, data, sequence)"
            " VALUES (?, ?, 1783924806000, 1783924806000, ?, 99)",
            (reminder_id, session_id, reminder_data),
        )
        db.execute(
            "INSERT INTO message(id, session_id, time_created, time_updated, data, sequence)"
            " VALUES (?, ?, 1783924807000, 1783924807000, ?, 100)",
            (summary_id, session_id, legacy_assistant),
        )
        for part_index, part_data in enumerate(
            ({"type": "text", "text": "ZCODE_HIDDEN_REMINDER", "time": {"start": 0, "end": 0}},)
        ):
            db.execute(
                "INSERT INTO part("
                "id, message_id, session_id, time_created, time_updated, data, sequence)"
                " VALUES (?, ?, ?, 1, 1, ?, ?)",
                (
                    f"part_native_{part_index}",
                    reminder_id,
                    session_id,
                    json.dumps(part_data),
                    part_index,
                ),
            )
        db.execute(
            "INSERT INTO part("
            "id, message_id, session_id, time_created, time_updated, data, sequence)"
            " VALUES (?, ?, ?, 1, 1, ?, 0)",
            (
                "part_native_step",
                summary_id,
                session_id,
                json.dumps({"type": "step-start"}),
            ),
        )
        db.execute(
            "INSERT INTO part("
            "id, message_id, session_id, time_created, time_updated, data, sequence)"
            " VALUES (?, ?, ?, 1, 1, ?, 1)",
            (
                "part_native_running",
                summary_id,
                session_id,
                json.dumps(
                    {
                        "type": "tool",
                        "callID": "call-native-1",
                        "tool": "read_file",
                        "state": {
                            "status": "running",
                            "input": {},
                            "title": "read_file",
                            "time": {"start": 1},
                        },
                    }
                ),
            ),
        )

    source = zcode.parse_session(database, session_id)
    texts = [event.text for event in source.events if event.kind == EventKind.MESSAGE]
    assert "ZCODE_HIDDEN_REMINDER" not in texts
    assert source.model == "GLM-5.3"
    assert source.model_provider == "builtin:zai-coding-plan"
    opaque = [event for event in source.events if event.kind == EventKind.OPAQUE]
    reasons = {event.payload.get("reason") for event in opaque}
    assert "zcode_model_only" in reasons
    assert "zcode_step-start_part" in reasons
    running = [event for event in opaque if event.payload.get("reason") == "zcode_tool_running"]
    assert len(running) == 1


def test_zcode_reader_rejects_schema_drift_and_unknown_identity(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    with pytest.raises(SessionMigrateError, match="not present"):
        zcode.parse_session(database, zcode.native_session_id(OTHER_ID))
    with sqlite3.connect(database) as db:
        db.execute("ALTER TABLE message ADD COLUMN drift integer")
    with pytest.raises(SessionMigrateError, match="schema does not match"):
        zcode.parse_session(database, zcode.native_session_id(TARGET_UUID))


def test_zcode_reader_rejects_deleted_sessions_and_malformed_rows(tmp_path: Path) -> None:
    database, data = installed(tmp_path)
    session_id = zcode.native_session_id(TARGET_UUID)
    with sqlite3.connect(database) as db:
        db.execute("UPDATE session SET time_deleted = 1 WHERE id = ?", (session_id,))
    with pytest.raises(SessionMigrateError, match="deleted"):
        zcode.parse_session(database, session_id)
    home = create_store(tmp_path / "broken")
    database = zcode.database_path(home)
    with sqlite3.connect(database) as db:
        db.execute("DELETE FROM schema_migration WHERE id = '0027_session_owner_project_path'")
        db.execute(
            "INSERT INTO session(id, project_id, slug, directory, title, version,"
            " time_created, time_updated) VALUES (?, 'proj_x', ?, ?, 't', '0.18.4', 1, 1)",
            (session_id, session_id, str(tmp_path)),
        )
        db.execute(
            "INSERT INTO message(id, session_id, time_created, time_updated, data)"
            " VALUES ('m1', ?, 1, 1, 'not-json')",
            (session_id,),
        )
    with pytest.raises(SessionMigrateError, match="migrations do not match"):
        zcode.parse_session(database, session_id)


def test_zcode_bundle_rejects_duplicate_keys_and_structural_tampering(
    tmp_path: Path,
) -> None:
    data, _ = zcode.serialize(
        portable_session(tmp_path),
        session_id=TARGET_UUID,
        cwd=tmp_path,
    )
    with pytest.raises(SessionMigrateError, match="not valid UTF-8 JSON"):
        zcode.validate_native_bytes(
            b'{"schema":"session-migrate.zcode.v1","schema":"duplicate"}',
            TARGET_UUID,
        )
    value = json.loads(data)
    value["session"]["version"] = "9.9.9"
    with pytest.raises(SessionMigrateError, match="pinned writer|does not match its writer"):
        zcode.validate_native_bytes(json.dumps(value).encode(), TARGET_UUID)
    value = json.loads(data)
    value["messages"][0]["sequence"] = 5
    with pytest.raises(SessionMigrateError, match="not contiguous"):
        zcode.validate_native_bytes(json.dumps(value).encode(), TARGET_UUID)
    value = json.loads(data)
    value["task"]["provider"] = "other"
    with pytest.raises(SessionMigrateError, match="glm"):
        zcode.validate_native_bytes(json.dumps(value).encode(), TARGET_UUID)
    value = json.loads(data)
    value["messages"][0]["parts"][0]["data"].pop("time")
    with pytest.raises(SessionMigrateError, match="part time"):
        zcode.validate_native_bytes(json.dumps(value).encode(), TARGET_UUID)
    value = json.loads(data)
    del value["artifacts"][0]
    with pytest.raises(SessionMigrateError, match="do not match"):
        zcode.validate_native_bytes(json.dumps(value).encode(), TARGET_UUID)


@pytest.mark.parametrize(
    "artifact_id",
    [
        "../escape",
        "/tmp/evil",
        "..\\evil",
        "D:evil.png",
        "a\x00b",
        "img-0001.",
        "img-0001 ",
        "CON",
        "NUL",
    ],
)
def test_zcode_installer_refuses_unsafe_artifact_ids(tmp_path: Path, artifact_id: str) -> None:
    data = bundle_with_artifact_id(tmp_path, artifact_id)
    home = create_store(tmp_path / "zcode-home")
    session_id = zcode.native_session_id(TARGET_UUID)
    with pytest.raises(SessionMigrateError, match="artifact IDs are invalid"):
        zcode.install_native_bytes(data, home, session_id)
    assert list(zcode.artifacts_root(home).iterdir()) == []
    assert not (zcode.artifacts_root(home) / session_id).exists()
    with sqlite3.connect(zcode.database_path(home)) as db:
        assert db.execute("SELECT 1 FROM session WHERE id = ?", (session_id,)).fetchone() is None


def test_zcode_installer_refuses_case_colliding_artifact_ids(tmp_path: Path) -> None:
    value = json.loads(serialized(tmp_path))
    session_id = zcode.native_session_id(TARGET_UUID)
    original = value["artifacts"][0]
    duplicate = dict(original)
    duplicate["id"] = original["id"].upper()
    value["artifacts"].append(duplicate)
    original_url = f"zcode-artifact://{session_id}/{original['id']}"
    duplicate_url = f"zcode-artifact://{session_id}/{duplicate['id']}"
    for message in value["messages"]:
        for part in message["parts"]:
            if part["data"].get("url") == original_url:
                clone = json.loads(json.dumps(part))
                clone["id"] = f"{part['id']}_case"
                clone["sequence"] = len(message["parts"])
                clone["data"]["url"] = duplicate_url
                message["parts"].append(clone)
                break
    data = json.dumps(value).encode()
    home = create_store(tmp_path / "zcode-home")
    with pytest.raises(SessionMigrateError, match="artifact IDs are invalid"):
        zcode.install_native_bytes(data, home, session_id)
    assert list(zcode.artifacts_root(home).iterdir()) == []
    assert not (zcode.artifacts_root(home) / session_id).exists()
    with sqlite3.connect(zcode.database_path(home)) as db:
        assert db.execute("SELECT 1 FROM session WHERE id = ?", (session_id,)).fetchone() is None


def test_zcode_installer_accepts_generated_artifact_ids(tmp_path: Path) -> None:
    data = bundle_with_artifact_id(tmp_path, "img-0001")
    home = create_store(tmp_path / "zcode-home")
    session_id = zcode.native_session_id(TARGET_UUID)
    zcode.install_native_bytes(data, home, session_id)
    artifact = zcode.artifacts_root(home) / session_id / "img-0001"
    assert artifact.read_bytes() == PNG_BYTES


def test_zcode_bundle_requires_tool_times_inside_state_time(tmp_path: Path) -> None:
    data, _ = zcode.serialize(
        portable_session(tmp_path),
        session_id=TARGET_UUID,
        cwd=tmp_path,
    )
    value = json.loads(data)
    for message in value["messages"]:
        for part in message["parts"]:
            if part["data"]["type"] == "tool":
                part["data"]["state"]["time"]["start"] = None
    with pytest.raises(SessionMigrateError, match="part time"):
        zcode.validate_native_bytes(json.dumps(value).encode(), TARGET_UUID)


def test_zcode_bundle_enforces_bounded_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(zcode, "MAX_MESSAGE_BYTES", 32)
    with pytest.raises(SessionMigrateError, match="exceeds the safety limit"):
        zcode.serialize(portable_session(tmp_path), session_id=TARGET_UUID, cwd=tmp_path)


def test_zcode_validate_refuses_oversized_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = serialized(tmp_path)
    home = create_store(tmp_path / "zcode-home")
    session_id = zcode.native_session_id(TARGET_UUID)
    monkeypatch.setattr(zcode, "MAX_BUNDLE_BYTES", len(data) - 1)
    with pytest.raises(SessionMigrateError, match="native artifact safety limit"):
        zcode.validate_native_bytes(data, TARGET_UUID)
    with pytest.raises(SessionMigrateError, match="native artifact safety limit"):
        zcode.install_native_bytes(data, home, session_id)
    assert list(zcode.artifacts_root(home).iterdir()) == []
    with sqlite3.connect(zcode.database_path(home)) as db:
        assert db.execute("SELECT 1 FROM session WHERE id = ?", (session_id,)).fetchone() is None


def test_zcode_validate_refuses_oversized_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = serialized(tmp_path)
    monkeypatch.setattr(zcode, "MAX_IMAGE_BYTES", len(PNG_BYTES) - 4)
    with pytest.raises(SessionMigrateError, match="artifact exceeds the safety limit"):
        zcode.validate_native_bytes(data, TARGET_UUID)


def test_zcode_validate_refuses_deeply_nested_json(tmp_path: Path) -> None:
    data = b'{"a":' * 5000 + b"0" + b"}" * 5000
    home = create_store(tmp_path / "zcode-home")
    session_id = zcode.native_session_id(TARGET_UUID)
    with pytest.raises(SessionMigrateError, match="not valid UTF-8 JSON"):
        zcode.validate_native_bytes(data, TARGET_UUID)
    with pytest.raises(SessionMigrateError, match="not valid UTF-8 JSON"):
        zcode.install_native_bytes(data, home, session_id)
    assert list(zcode.artifacts_root(home).iterdir()) == []
    with sqlite3.connect(zcode.database_path(home)) as db:
        assert db.execute("SELECT 1 FROM session WHERE id = ?", (session_id,)).fetchone() is None


def test_zcode_writer_generates_missing_ids_and_counts_orphans(tmp_path: Path) -> None:
    events = (
        Event(
            EventKind.MESSAGE,
            Provenance(0, "user"),
            role=Role.USER,
            text="ZCODE_ORPHAN_USER",
            timestamp="2026-08-30T12:00:00Z",
        ),
        Event(
            EventKind.TOOL_RESULT,
            Provenance(1, "tool"),
            role=Role.TOOL,
            text="ZCODE_ORPHAN_RESULT",
            timestamp="2026-08-30T12:00:01Z",
            tool_call_id="call-unknown",
            payload={"is_error": False},
        ),
        Event(
            EventKind.TOOL_CALL,
            Provenance(2, "assistant"),
            role=Role.ASSISTANT,
            timestamp="2026-08-30T12:00:02Z",
            tool_name=None,
            tool_call_id=None,
            payload={"input": "not-an-object"},
        ),
    )
    session = Session(
        source_format=AgentFormat.CLAUDE,
        source_path=tmp_path / "source.jsonl",
        source_sha256="0" * 64,
        session_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        cwd=tmp_path,
        started_at="2026-08-30T12:00:00Z",
        cli_version="2.1.209",
        model=None,
        title=None,
        events=events,
        raw_record_count=len(events),
    )
    data, dropped = zcode.serialize(session, session_id=TARGET_UUID, cwd=tmp_path)
    value = json.loads(data)
    assert dropped == {
        "tool_result:orphan_id": 1,
        "tool_call:missing_id": 1,
        "tool_call:missing_name": 1,
        "tool_call:non_object_input": 1,
    }
    tool_part = next(
        part
        for message in value["messages"]
        for part in message["parts"]
        if part["data"]["type"] == "tool"
    )
    assert tool_part["data"]["callID"].startswith("call_session_migrate_")
    assert tool_part["data"]["tool"] == "unknown_tool"
    assert tool_part["data"]["state"]["status"] == "running"


def _native_user_attachment_message(
    database: Path,
    session_id: str,
    message_id: str,
    parts: list[dict[str, object]],
) -> None:
    """Insert one synthetic native user message whose parts are caller-supplied."""

    with sqlite3.connect(database) as db:
        db.execute(
            "INSERT INTO message(id, session_id, time_created, time_updated, data, sequence)"
            " VALUES (?, ?, 1783924809000, 1783924809000, ?, 900)",
            (
                message_id,
                session_id,
                json.dumps(
                    {
                        "role": "user",
                        "time": {"created": 1783924809000},
                        "agent": "zcode-agent",
                        "modelSelection": {"providerId": "glm", "modelId": "GLM-5.2"},
                        "model": {},
                    }
                ),
            ),
        )
        for index, part in enumerate(parts):
            db.execute(
                "INSERT INTO part("
                "id, message_id, session_id, time_created, time_updated, data, sequence)"
                " VALUES (?, ?, ?, 1, 1, ?, ?)",
                (f"{message_id}_part_{index}", message_id, session_id, json.dumps(part), index),
            )


def _pasted_text_path(
    database: Path, name: str = "pasted-text-20260715-005653-778b014a.txt"
) -> Path:
    return zcode.home_root(database) / "tmp" / "paste-attachments" / name


def test_zcode_reader_preserves_pasted_text_file_parts(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    session_id = zcode.native_session_id(TARGET_UUID)
    attachment = _pasted_text_path(database)
    attachment.parent.mkdir(parents=True)
    payload = b"PASTED_TEXT_NONCE_7a1f\nsecond line\n"
    attachment.write_bytes(payload)
    _native_user_attachment_message(
        database,
        session_id,
        "msg_native_paste_0001",
        [{"type": "file", "mime": "text/plain", "url": str(attachment)}],
    )

    source = zcode.parse_session(database, session_id)

    documents = [
        event
        for event in source.events
        if event.kind == EventKind.CONTEXT and event.payload.get("block_type") == "document"
    ]
    assert len(documents) == 1
    document = documents[0]
    assert document.role == Role.USER
    assert document.timestamp == "2026-07-13T06:40:09.000Z"
    assert document.payload["name"] == attachment.name
    assert document.payload["mime"] == "text/plain"
    assert base64.b64decode(document.payload["data"], validate=True) == payload
    assert not [
        event
        for event in source.events
        if event.kind == EventKind.OPAQUE
        and event.payload.get("reason") == "zcode_nonportable_file"
    ]


def test_zcode_reader_keeps_file_source_metadata_with_portable_document(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    session_id = zcode.native_session_id(TARGET_UUID)
    attachment = _pasted_text_path(database)
    attachment.parent.mkdir(parents=True)
    attachment.write_bytes(b"source-tagged paste")
    _native_user_attachment_message(
        database,
        session_id,
        "msg_native_paste_source",
        [
            {
                "type": "file",
                "mime": "text/plain",
                "url": str(attachment),
                "source": {"type": "file", "path": "notes.txt"},
            }
        ],
    )

    source = zcode.parse_session(database, session_id)

    assert any(
        event.kind == EventKind.CONTEXT and event.payload.get("block_type") == "document"
        for event in source.events
    )
    reasons = [
        event.payload.get("reason") for event in source.events if event.kind == EventKind.OPAQUE
    ]
    assert reasons.count("zcode_file_source_metadata") == 1
    assert "zcode_nonportable_file" not in reasons


def test_zcode_reader_falls_back_to_opaque_for_unusable_pasted_text_parts(
    tmp_path: Path,
) -> None:
    database, _ = installed(tmp_path)
    session_id = zcode.native_session_id(TARGET_UUID)
    attachment = _pasted_text_path(database)
    attachment.parent.mkdir(parents=True)
    missing = attachment.parent / "missing.txt"
    oversized = attachment.parent / "oversized.txt"
    oversized.write_bytes(b"x" * (zcode.MAX_ATTACHMENT_BYTES + 1))
    outside = tmp_path / "outside-paste.txt"
    outside.write_bytes(b"outside the zcode root")
    traversal = attachment.parent / ".." / ".." / ".." / "outside-paste.txt"
    _native_user_attachment_message(
        database,
        session_id,
        "msg_native_paste_fallbacks",
        [
            {"type": "file", "mime": "text/plain", "url": str(missing)},
            {"type": "file", "mime": "text/plain", "url": str(outside)},
            {"type": "file", "mime": "text/plain", "url": str(traversal)},
            {"type": "file", "mime": "text/plain", "url": str(oversized)},
            {"type": "file", "mime": "text/plain", "url": attachment.name},
            {"type": "file", "mime": "application/pdf", "url": str(outside)},
        ],
    )

    source = zcode.parse_session(database, session_id)

    assert not [
        event
        for event in source.events
        if event.kind == EventKind.CONTEXT and event.payload.get("block_type") == "document"
    ]
    reasons = [
        event.payload.get("reason") for event in source.events if event.kind == EventKind.OPAQUE
    ]
    assert reasons.count("zcode_nonportable_file") == 6


def test_zcode_reader_rejects_pasted_text_symlink_outside_root(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    session_id = zcode.native_session_id(TARGET_UUID)
    attachment = _pasted_text_path(database)
    attachment.parent.mkdir(parents=True)
    outside = tmp_path / "outside-secret.txt"
    outside.write_bytes(b"outside the zcode root")
    link = attachment.parent / "linked.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks are unavailable: {exc}")
    _native_user_attachment_message(
        database,
        session_id,
        "msg_native_paste_symlink",
        [{"type": "file", "mime": "text/plain", "url": str(link)}],
    )

    source = zcode.parse_session(database, session_id)

    assert not [
        event
        for event in source.events
        if event.kind == EventKind.CONTEXT and event.payload.get("block_type") == "document"
    ]
    reasons = [
        event.payload.get("reason") for event in source.events if event.kind == EventKind.OPAQUE
    ]
    assert reasons.count("zcode_nonportable_file") == 1


def test_zcode_reader_falls_back_to_opaque_for_oversized_artifact_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, _ = installed(tmp_path)
    session_id = zcode.native_session_id(TARGET_UUID)
    monkeypatch.setattr(zcode, "MAX_IMAGE_BYTES", len(PNG_BYTES) - 1)

    source = zcode.parse_session(database, session_id)

    assert not [
        event
        for event in source.events
        if event.kind == EventKind.CONTEXT and event.payload.get("block_type") == "image"
    ]
    reasons = [
        event.payload.get("reason") for event in source.events if event.kind == EventKind.OPAQUE
    ]
    assert reasons.count("zcode_nonportable_file") == 1


def test_zcode_reader_rejects_image_symlink_outside_artifact_root(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    session_id = zcode.native_session_id(TARGET_UUID)
    artifact = zcode.artifacts_root(zcode.home_root(database)) / session_id / "img-0001"
    artifact.unlink()
    outside = tmp_path / "outside-image.png"
    outside.write_bytes(PNG_BYTES)
    try:
        artifact.symlink_to(outside)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks are unavailable: {exc}")

    source = zcode.parse_session(database, session_id)

    assert not [
        event
        for event in source.events
        if event.kind == EventKind.CONTEXT and event.payload.get("block_type") == "image"
    ]
    reasons = [
        event.payload.get("reason") for event in source.events if event.kind == EventKind.OPAQUE
    ]
    assert reasons.count("zcode_nonportable_file") == 1


def test_zcode_reader_falls_back_to_opaque_for_non_regular_artifact(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    session_id = zcode.native_session_id(TARGET_UUID)
    artifact = zcode.artifacts_root(zcode.home_root(database)) / session_id / "img-0001"
    artifact.unlink()
    artifact.mkdir()

    source = zcode.parse_session(database, session_id)

    assert not [
        event
        for event in source.events
        if event.kind == EventKind.CONTEXT and event.payload.get("block_type") == "image"
    ]
    reasons = [
        event.payload.get("reason") for event in source.events if event.kind == EventKind.OPAQUE
    ]
    assert reasons.count("zcode_nonportable_file") == 1


def test_zcode_reader_rejects_artifact_url_outside_session_root(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    session_id = zcode.native_session_id(TARGET_UUID)
    (tmp_path / "outside-image.png").write_bytes(PNG_BYTES)
    _native_user_attachment_message(
        database,
        session_id,
        "msg_native_artifact_traversal",
        [
            {
                "type": "file",
                "mime": "image/png",
                "url": f"zcode-artifact://{session_id}/../outside-image.png",
            }
        ],
    )

    source = zcode.parse_session(database, session_id)

    reasons = [
        event.payload.get("reason") for event in source.events if event.kind == EventKind.OPAQUE
    ]
    assert reasons.count("zcode_nonportable_file") == 1


def test_zcode_reader_notes_null_sequence_rows_and_orders_them_last(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    session_id = zcode.native_session_id(TARGET_UUID)
    with sqlite3.connect(database) as db:
        first_message = db.execute(
            "SELECT id FROM message WHERE session_id = ? ORDER BY sequence LIMIT 1",
            (session_id,),
        ).fetchone()[0]
        db.execute("UPDATE message SET sequence = NULL WHERE id = ?", (first_message,))
        first_part = db.execute(
            "SELECT id FROM part WHERE session_id = ? ORDER BY message_id, sequence LIMIT 1",
            (session_id,),
        ).fetchone()[0]
        db.execute("UPDATE part SET sequence = NULL WHERE id = ?", (first_part,))

    source = zcode.parse_session(database, session_id)

    reasons = [
        event.payload.get("reason") for event in source.events if event.kind == EventKind.OPAQUE
    ]
    assert reasons.count("zcode_null_sequence_message") == 1
    assert reasons.count("zcode_null_sequence_part") == 1
    texts = [event.text for event in source.events if event.text]
    assert texts.index("ZCODE_FINAL_ETA") < texts.index("ZCODE_USER_ALPHA")
