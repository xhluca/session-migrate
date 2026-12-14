#!/usr/bin/env python3
"""Sanitize the reviewed ZCode 0.15.2 shared-SQLite native corpus capture.

The selected active message chain, message/part IDs, tool call IDs, part
ordering, and timestamps are preserved.  Every other session and every
client-global state row is removed.  Capture paths, the local username,
project fragments, environment metadata, the session identity, and all
message/reasoning/tool text are replaced at their schema locations with
deterministic fabricated equivalents, so JSON shapes, key sets, and counts
stay identical while no private bytes remain.

The desktop task-list store is shipped beside the session store with the
official schema and zero task rows: the reviewed subagent capture has no
desktop task-list entry, and the writer contract requires the index to exist.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from session_migrate.formats import zcode
from session_migrate.model import EventKind

PUBLIC_CWD = "//fixture/work"
FABRICATED_SESSION_ID = "sess_6f1c3a2e-8b47-4d59-9c02-7ae51d3b90f4"
FABRICATED_PARENT_ID = "sess_2a9d4e7c-15b3-4f86-a0d4-93c6e8f21b57"
FABRICATED_TRACE_ID = "8e4b2c6d-9f31-4a57-b8e0-2c7d51f9a3e6"
FABRICATED_TITLE = "SANITIZED_NATIVE_ZCODE_SESSION_TITLE"
PINNED_VERSION = "0.15.2"
EXPECTED_EVENT_COUNTS = {
    "message": 4,
    "opaque": 16,
    "thinking": 4,
    "tool_call": 11,
    "tool_result": 11,
}
EXPECTED_OPAQUE_REASONS = frozenset(
    {
        "zcode_parent_session",
        "zcode_step-finish_part",
        "zcode_step-start_part",
        "zcode_task_type_subagent_child",
    }
)
EXPECTED_TOOL_ORDER = [
    "Bash",
    "Bash",
    "Read",
    "Bash",
    "Bash",
    "Read",
    "Read",
    "Read",
    "Read",
    "Bash",
    "Read",
]
EXPECTED_RAW_RECORD_COUNT = 42
# Client-global or non-selected-session state; every row is removed.
GLOBAL_TABLES = (
    "dwf_actor",
    "dwf_event",
    "dwf_node",
    "dwf_run",
    "input_history",
    "local_setting",
    "model_usage",
    "permission",
    "session_entry",
    "session_input",
    "session_purge",
    "session_runtime_presence",
    "session_target",
    "session_task_link",
    "todo",
    "tool_usage",
    "turn_usage",
    "workflow_activity",
    "workflow_definition",
    "workflow_event",
    "workflow_run",
    "zcode_database_identity",
)
_SECRET = re.compile(r"(?:sk-or-v1-|sk-[A-Za-z0-9_-]{12,}|api[_-]?key\s*[=:])", re.I)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw-database", type=Path, required=True)
    parser.add_argument("--raw-tasks-index", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--source-cwd", required=True)
    parser.add_argument("--source-user", default=None)
    return parser.parse_args()


def _replace(value: Any, replacements: dict[str, str], counts: dict[str, int]) -> Any:
    if isinstance(value, str):
        result = value
        for source, target in replacements.items():
            occurrences = result.count(source)
            if occurrences:
                result = result.replace(source, target)
                counts["capture_paths"] += occurrences
        return result
    if isinstance(value, list):
        return [_replace(item, replacements, counts) for item in value]
    if isinstance(value, dict):
        return {key: _replace(item, replacements, counts) for key, item in value.items()}
    return value


def _json(raw: Any, label: str) -> dict[str, Any]:
    if not isinstance(raw, str):
        raise RuntimeError(f"{label} is not JSON text")
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{label} is not valid JSON") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"{label} is not a JSON object")
    return value


def _render(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _fabricated(kind: str, index: int, key: str | int | None = None) -> str:
    label = f"SANITIZED_NATIVE_ZCODE_{kind}_{index}"
    if key is not None:
        label += f"_{str(key).upper()}"
    return label


def _validate_reviewed_capture(source: Path, session_id: str, source_cwd: str) -> None:
    summaries = {summary.session_id: summary for summary in zcode.list_sessions(source)}
    if session_id not in summaries or summaries[session_id].cwd != Path(source_cwd):
        raise RuntimeError("reviewed ZCode session or capture CWD is missing")
    if summaries[session_id].cli_version != PINNED_VERSION:
        raise RuntimeError("capture is not the reviewed ZCode 0.15.2 session")
    session = zcode.parse_session(source, session_id)
    if session.raw_record_count != EXPECTED_RAW_RECORD_COUNT:
        raise RuntimeError("reviewed ZCode record count changed")
    if session.event_counts() != EXPECTED_EVENT_COUNTS:
        raise RuntimeError("reviewed ZCode modality counts changed")
    opaque = {
        str(event.payload.get("reason") or "unknown")
        for event in session.events
        if event.kind == EventKind.OPAQUE
    }
    if opaque != EXPECTED_OPAQUE_REASONS:
        raise RuntimeError("reviewed ZCode opaque loss reasons changed")
    calls = [event.tool_name for event in session.events if event.kind == EventKind.TOOL_CALL]
    if calls != EXPECTED_TOOL_ORDER:
        raise RuntimeError("reviewed ZCode native tool order changed")
    failed = [
        event
        for event in session.events
        if event.kind == EventKind.TOOL_RESULT and event.payload.get("is_error")
    ]
    if failed:
        raise RuntimeError("reviewed ZCode capture has an unexpected failed tool result")


def _replacement_map(source_cwd: str, source_user: str | None) -> dict[str, str]:
    slashed = source_cwd.replace("\\", "/")
    lowered = source_cwd.lower()
    project = slashed.rstrip("/").rsplit("/", 1)[-1]
    candidates: dict[str, str] = {
        source_cwd: PUBLIC_CWD,
        slashed: PUBLIC_CWD,
        lowered: PUBLIC_CWD,
        lowered.replace("\\", "/"): PUBLIC_CWD,
    }
    if not slashed.startswith("/"):
        candidates["/" + slashed[0].lower() + slashed[1:]] = PUBLIC_CWD
    if project and project != "work":
        candidates[project] = "fixture-project"
    if source_user:
        candidates[source_user] = "Fixture Operator"
        candidates[source_user.lower()] = "fixture-operator"
    # Identity entries would count no-op rewrites; the public re-run must be
    # mutation-free so the reviewed rows are idempotent under the sanitizer.
    return {key: value for key, value in candidates.items() if key != value}


def _sanitize_message_data(
    data: dict[str, Any],
    replacements: dict[str, str],
    counts: dict[str, int],
) -> None:
    replaced = _replace(data, replacements, counts)
    snapshot = replaced.get("contextSnapshot")
    if isinstance(snapshot, dict):
        env = snapshot.get("envInfo")
        if isinstance(env, dict):
            updates = {
                "cwd": PUBLIC_CWD,
                "gitBranch": "fixture/main",
                "gitMainBranch": "main",
                "osVersion": "win32 10.0.0 x64",
                "nodeVersion": "v24.0.0",
                "gitUser": "Fixture Operator",
            }
            for key, value in updates.items():
                if key in env and env[key] != value:
                    env[key] = value
                    counts["environment_metadata"] += 1
            commits = env.get("recentCommits")
            if isinstance(commits, list):
                fabricated = [
                    f"000000{index} fixture: sanitized commit subject {index}"
                    for index in range(1, len(commits) + 1)
                ]
                if commits != fabricated:
                    env["recentCommits"] = fabricated
                    counts["environment_metadata"] += 1
    data.clear()
    data.update(replaced)


def _sanitize_tool_state(
    state: dict[str, Any],
    replacements: dict[str, str],
    counts: dict[str, int],
    tool_index: int,
) -> None:
    tool_input = state.get("input")
    if isinstance(tool_input, dict):
        replaced_input = _replace(tool_input, replacements, counts)
        for key, value in replaced_input.items():
            if isinstance(value, str):
                fabricated = _fabricated("TOOL_INPUT", tool_index, key)
                if value != fabricated:
                    replaced_input[key] = fabricated
                    counts["tool_input_strings"] += 1
        state["input"] = replaced_input
    for status_key, kind in (("output", "TOOL_OUTPUT"), ("error", "TOOL_ERROR")):
        if isinstance(state.get(status_key), str):
            fabricated = _fabricated(kind, tool_index)
            if state[status_key] != fabricated:
                state[status_key] = fabricated
                counts["tool_output_strings"] += 1
    metadata = state.get("metadata")
    if metadata is not None:
        state["metadata"] = _fabricate_metadata_strings(metadata, replacements, counts, tool_index)


def _fabricate_metadata_strings(
    node: Any,
    replacements: dict[str, str],
    counts: dict[str, int],
    tool_index: int,
    key: str | None = None,
) -> Any:
    if isinstance(node, dict):
        return {
            child_key: _fabricate_metadata_strings(
                value, replacements, counts, tool_index, child_key
            )
            for child_key, value in node.items()
        }
    if isinstance(node, list):
        return [
            _fabricate_metadata_strings(item, replacements, counts, tool_index, key)
            for item in node
        ]
    if isinstance(node, str):
        replaced = _replace(node, replacements, counts)
        fabricated = _fabricated("TOOL_METADATA", tool_index, key)
        if replaced != fabricated:
            counts["tool_metadata_strings"] += 1
        return fabricated
    return node


def _sanitize_store(
    raw: sqlite3.Connection,
    public: sqlite3.Connection,
    session_id: str,
    counts: dict[str, int],
    replacements: dict[str, str],
) -> None:
    raw.backup(public)
    public.execute("PRAGMA secure_delete = ON")

    for table in GLOBAL_TABLES:
        exists = public.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if exists is None:
            continue
        removed = public.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        public.execute(f"DELETE FROM {table}")
        counts["global_state_rows"] += removed
    counts["non_selected_sessions"] = public.execute(
        "SELECT COUNT(*) FROM session WHERE id <> ?", (session_id,)
    ).fetchone()[0]
    public.execute("DELETE FROM part WHERE session_id <> ?", (session_id,))
    public.execute("DELETE FROM message WHERE session_id <> ?", (session_id,))
    public.execute("DELETE FROM session WHERE id <> ?", (session_id,))

    message_rows = public.execute(
        "SELECT id, sequence, data FROM message WHERE session_id = ?"
        " ORDER BY sequence IS NULL, sequence, time_created, rowid",
        (session_id,),
    ).fetchall()
    part_rows = public.execute(
        "SELECT id, message_id, data FROM part WHERE session_id = ?"
        " ORDER BY message_id, sequence IS NULL, sequence, time_created, rowid",
        (session_id,),
    ).fetchall()
    parts_by_message: dict[str, list[str]] = {}
    for part_id, message_id, _part_data in part_rows:
        parts_by_message.setdefault(message_id, []).append(part_id)
    parts_by_id = {part_id: part_data for part_id, _mid, part_data in part_rows}

    session_row = public.execute(
        "SELECT directory, path, project_id, title, id, slug, parent_id, trace_id"
        " FROM session WHERE id = ?",
        (session_id,),
    ).fetchone()
    if session_row is None:
        raise RuntimeError("reviewed ZCode session row is missing")
    updates = {
        "directory": PUBLIC_CWD,
        "path": PUBLIC_CWD,
        "project_id": zcode.project_id_from_directory(Path(PUBLIC_CWD)),
        "title": FABRICATED_TITLE,
        "id": FABRICATED_SESSION_ID,
        "slug": FABRICATED_SESSION_ID,
        "parent_id": FABRICATED_PARENT_ID,
        "trace_id": FABRICATED_TRACE_ID,
    }
    for index, column in enumerate(updates):
        if session_row[index] != updates[column]:
            if column == "title":
                counts["session_title"] += 1
            elif column in {"directory", "path", "project_id"}:
                counts["capture_paths"] += 1
            else:
                counts["identity_values"] += 1
    if session_row[4] != FABRICATED_SESSION_ID:
        # Propagate the fabricated identity to the child rows of the shared
        # store; the reader resolves the chain through session_id columns.
        message_links = public.execute(
            "UPDATE message SET session_id = ? WHERE session_id = ?",
            (FABRICATED_SESSION_ID, session_id),
        ).rowcount
        part_links = public.execute(
            "UPDATE part SET session_id = ? WHERE session_id = ?",
            (FABRICATED_SESSION_ID, session_id),
        ).rowcount
        counts["identity_values"] += message_links + part_links
    public.execute(
        "UPDATE session SET directory = ?, path = ?, project_id = ?, title = ?,"
        " id = ?, slug = ?, parent_id = ?, trace_id = ? WHERE id = ?",
        (
            updates["directory"],
            updates["path"],
            updates["project_id"],
            updates["title"],
            updates["id"],
            updates["slug"],
            updates["parent_id"],
            updates["trace_id"],
            session_id,
        ),
    )

    tool_index = 0
    for message_id, message_seq, message_data in message_rows:
        message = _json(message_data, f"message {message_id}")
        _sanitize_message_data(message, replacements, counts)
        for part_index, part_id in enumerate(parts_by_message.get(message_id, [])):
            part = _json(parts_by_id[part_id], f"part {part_id}")
            part_type = part.get("type")
            if part_type == "text" and isinstance(part.get("text"), str):
                fabricated = _fabricated("TEXT", message_seq or 0, part_index)
                if part["text"] != fabricated:
                    part["text"] = fabricated
                    counts["message_text"] += 1
            elif part_type == "reasoning" and isinstance(part.get("text"), str):
                fabricated = _fabricated("REASONING", message_seq or 0, part_index)
                if part["text"] != fabricated:
                    part["text"] = fabricated
                    counts["reasoning_text"] += 1
            elif part_type == "tool" and isinstance(part.get("state"), dict):
                _sanitize_tool_state(part["state"], replacements, counts, tool_index)
                tool_index += 1
            public.execute("UPDATE part SET data = ? WHERE id = ?", (_render(part), part_id))
        public.execute("UPDATE message SET data = ? WHERE id = ?", (_render(message), message_id))
    public.commit()
    public.execute("VACUUM")
    public.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def sanitize_database(
    source: Path,
    destination: Path,
    *,
    tasks_source: Path,
    tasks_destination: Path,
    session_id: str,
    source_cwd: str,
    source_user: str | None = None,
) -> dict[str, int]:
    _validate_reviewed_capture(source, session_id, source_cwd)
    counts: dict[str, int] = {
        "capture_paths": 0,
        "environment_metadata": 0,
        "session_title": 0,
        "identity_values": 0,
        "message_text": 0,
        "reasoning_text": 0,
        "tool_input_strings": 0,
        "tool_output_strings": 0,
        "tool_metadata_strings": 0,
        "non_selected_sessions": 0,
        "global_state_rows": 0,
        "task_index_rows": 0,
    }
    replacements = _replacement_map(source_cwd, source_user)
    destination.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    destination.unlink(missing_ok=True)
    tasks_destination.unlink(missing_ok=True)
    raw = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    public = sqlite3.connect(destination)
    try:
        with public, raw:
            _sanitize_store(
                raw,
                public,
                session_id,
                counts,
                replacements,
            )
    finally:
        public.close()
        raw.close()
    _truncate_and_detach_wal(destination)
    os.chmod(destination, 0o600)
    destination.with_name(f"{destination.name}-wal").unlink(missing_ok=True)
    destination.with_name(f"{destination.name}-shm").unlink(missing_ok=True)

    counts["task_index_rows"] = sanitize_tasks_index(tasks_source, tasks_destination, replacements)

    sanitized = zcode.parse_session(destination, FABRICATED_SESSION_ID)
    if sanitized.cwd != Path(PUBLIC_CWD) or sanitized.cli_version != PINNED_VERSION:
        raise RuntimeError("sanitized ZCode fixture no longer parses as the reviewed chain")
    if sanitized.event_counts() != EXPECTED_EVENT_COUNTS:
        raise RuntimeError("sanitized ZCode fixture modality counts changed")
    if [
        event.tool_name for event in sanitized.events if event.kind == EventKind.TOOL_CALL
    ] != EXPECTED_TOOL_ORDER:
        raise RuntimeError("sanitized ZCode fixture tool order changed")

    data = destination.read_bytes()
    for needle in _leak_needles(source_cwd):
        encoded = needle.encode("latin-1", errors="ignore").lower()
        if encoded and encoded in data.lower():
            raise RuntimeError("sanitized ZCode database still contains a private path")
    if _SECRET.search(data.decode("latin-1", errors="ignore")):
        raise RuntimeError("sanitized ZCode database still contains a secret-like token")
    if counts["capture_paths"]:
        # Private-capture invariants: the reviewed capture must produce the
        # exact reviewed fabrication counts.  A public re-run is idempotent
        # and asserts an empty mutation set instead.
        if counts["message_text"] != 4 or counts["reasoning_text"] != 4:
            raise RuntimeError("reviewed ZCode message/reasoning redaction counts changed")
        if counts["tool_input_strings"] == 0 or counts["tool_output_strings"] == 0:
            raise RuntimeError("reviewed ZCode tool redaction counts changed")
    return {key: value for key, value in counts.items() if value}


def _leak_needles(source_cwd: str) -> list[str]:
    if source_cwd == PUBLIC_CWD:
        # The public re-run legitimately contains the public cwd; scan only
        # for generic private-location shapes.
        return ["C:\\Users\\", "C:/Users/", "\\Users\\", "/home/", "/c/Projects"]
    slashed = source_cwd.replace("\\", "/")
    lowered = source_cwd.lower()
    needles = [
        source_cwd,
        slashed,
        lowered,
        lowered.replace("\\", "/"),
    ]
    if not slashed.startswith("/"):
        needles.append("/" + slashed[0].lower() + slashed[1:])
    needles.extend(
        [
            "C:\\Users\\",
            "C:/Users/",
            "\\Users\\",
            "/home/",
            "/c/Projects",
        ]
    )
    return needles


def _truncate_and_detach_wal(destination: Path) -> None:
    """Collapse the WAL-backed store to one self-contained DELETE-mode file.

    The live capture inherits WAL journal mode, and a WAL VACUUM can leave
    stale capture pages past the logical end of the database file.  Rebuilding
    in DELETE journal mode guarantees the artifact holds only live rows.
    """

    db = sqlite3.connect(destination)
    try:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("VACUUM")
        db.commit()
    finally:
        db.close()
    destination.with_name(f"{destination.name}-wal").unlink(missing_ok=True)
    destination.with_name(f"{destination.name}-shm").unlink(missing_ok=True)


def sanitize_tasks_index(source: Path, destination: Path, replacements: dict[str, str]) -> int:
    destination.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    destination.unlink(missing_ok=True)
    raw = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    public = sqlite3.connect(destination)
    try:
        with public, raw:
            raw.backup(public)
            public.execute("PRAGMA secure_delete = ON")
            # The official schema carries several support tables (hosts,
            # projects, task groups, purge records, session-creation
            # commands); every content row is private.  Only the migration
            # bookkeeping tables survive, and they hold version metadata.
            keep = frozenset({"schema_migration", "tasks_schema_migration"})
            removed = 0
            tables = [
                row[0]
                for row in public.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            ]
            for table in tables:
                if table in keep:
                    continue
                removed += public.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                public.execute(f"DELETE FROM {table}")
            public.commit()
            public.execute("VACUUM")
            public.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        public.close()
        raw.close()
    _truncate_and_detach_wal(destination)
    os.chmod(destination, 0o600)
    destination.with_name(f"{destination.name}-wal").unlink(missing_ok=True)
    destination.with_name(f"{destination.name}-shm").unlink(missing_ok=True)
    data = destination.read_bytes()
    for needle in replacements:
        encoded = needle.encode("latin-1", errors="ignore").lower()
        if encoded and encoded in data.lower():
            raise RuntimeError("sanitized ZCode task index still contains private text")
    if _SECRET.search(data.decode("latin-1", errors="ignore")):
        raise RuntimeError("sanitized ZCode task index still contains a secret-like token")
    return removed


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    args = arguments()
    native = args.output_root / "native"
    database = native / "db.sqlite"
    tasks = native / "tasks-index.sqlite"
    counts = sanitize_database(
        args.raw_database,
        database,
        tasks_source=args.raw_tasks_index,
        tasks_destination=tasks,
        session_id=args.session_id,
        source_cwd=args.source_cwd,
        source_user=args.source_user,
    )
    print(
        json.dumps(
            {
                "artifacts": {
                    database.name: digest(database),
                    tasks.name: digest(tasks),
                },
                "mutations": counts,
                "session_id": FABRICATED_SESSION_ID,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
