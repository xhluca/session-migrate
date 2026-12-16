import base64
import json
import os
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from test_zcode_format import OTHER_ID, TARGET_UUID, create_store, installed, portable_session

from session_migrate import conversion
from session_migrate.conversion import (
    ConversionOptions,
    convert_session,
    install_zcode_artifact,
    load_session,
    load_zcode_session,
    shared_database_manifest_path,
    target_import_paths,
    write_artifact,
)
from session_migrate.errors import JsonlError, SessionMigrateError
from session_migrate.formats import claude, codex, opencode, zcode
from session_migrate.model import (
    AgentFormat,
    Event,
    EventKind,
    Provenance,
    Role,
    Session,
    TargetFormat,
)

TARGET_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def write_jsonl(path: Path, records: list[dict[str, object]]) -> Path:
    path.write_text("\n".join(json.dumps(record) for record in records) + "\n")
    return path


def claude_record(
    record_type: str,
    record_uuid: str,
    parent_uuid: str | None,
    content: object,
    *,
    cwd: str,
) -> dict[str, object]:
    return {
        "type": record_type,
        "uuid": record_uuid,
        "parentUuid": parent_uuid,
        "sessionId": "11111111-1111-4111-8111-111111111111",
        "timestamp": "2026-08-17T12:00:00Z",
        "cwd": cwd,
        "version": "2.1.209",
        "message": {"role": record_type, "content": content},
    }


def semantic_signature(session: Session, *, omit: set[EventKind] | None = None) -> list[tuple]:
    omitted = omit or set()
    signature: list[tuple] = []
    for event in session.events:
        if event.kind in omitted:
            continue
        portable_payload: object = None
        if event.kind == EventKind.TOOL_CALL:
            portable_payload = event.payload.get("input")
        elif event.kind == EventKind.TOOL_RESULT:
            portable_payload = event.payload.get("content_blocks")
        elif event.kind == EventKind.CONTEXT:
            portable_payload = {
                "block_type": event.payload.get("block_type"),
                "image_url": event.payload.get("image_url"),
            }
        signature.append(
            (
                event.kind,
                event.role,
                event.text,
                event.tool_name,
                event.tool_call_id,
                json.dumps(portable_payload, sort_keys=True),
            )
        )
    return signature


def test_claude_parser_uses_last_prompt_leaf(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    path = write_jsonl(
        tmp_path / "claude.jsonl",
        [
            claude_record("user", "u1", None, "root", cwd=cwd),
            claude_record("assistant", "a1", "u1", "answer", cwd=cwd),
            claude_record("user", "active", "a1", "active branch", cwd=cwd),
            claude_record("user", "abandoned", "a1", "abandoned branch", cwd=cwd),
            {"type": "last-prompt", "leafUuid": "active"},
        ],
    )

    session = claude.parse(path)

    messages = [event.text for event in session.events if event.kind == EventKind.MESSAGE]
    assert messages == ["root", "answer", "active branch"]
    assert session.event_counts()["opaque"] == 1


def test_claude_parser_orders_child_after_physical_parent(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    path = write_jsonl(
        tmp_path / "claude-out-of-order.jsonl",
        [
            claude_record("user", "u1", None, "run it", cwd=cwd),
            claude_record(
                "user",
                "u2",
                "a1",
                [{"type": "tool_result", "tool_use_id": "tool-1", "content": "done"}],
                cwd=cwd,
            ),
            claude_record(
                "assistant",
                "a1",
                "u1",
                [{"type": "tool_use", "id": "tool-1", "name": "Read", "input": {}}],
                cwd=cwd,
            ),
            {"type": "last-prompt", "leafUuid": "u2"},
        ],
    )

    session = claude.parse(path)

    assert [event.kind for event in session.events] == [
        EventKind.MESSAGE,
        EventKind.TOOL_CALL,
        EventKind.TOOL_RESULT,
    ]


def test_claude_active_meta_record_is_not_replayed_as_user_history(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    metadata = claude_record("user", "meta", "u1", "internal metadata", cwd=cwd)
    metadata["isMeta"] = True
    path = write_jsonl(
        tmp_path / "claude-meta-ancestor.jsonl",
        [
            claude_record("user", "u1", None, "actual request", cwd=cwd),
            metadata,
            claude_record("assistant", "a1", "meta", "actual answer", cwd=cwd),
            {"type": "last-prompt", "leafUuid": "a1"},
        ],
    )

    session = claude.parse(path)

    assert [event.text for event in session.events if event.kind == EventKind.MESSAGE] == [
        "actual request",
        "actual answer",
    ]
    artifact = convert_session(
        session,
        ConversionOptions(target_format=AgentFormat.CODEX, cwd=tmp_path),
    )
    assert artifact.dropped == {"opaque:active_graph_metadata_record": 1}


def test_claude_non_message_leaf_does_not_merge_abandoned_branch(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    path = write_jsonl(
        tmp_path / "claude-boundary-leaf.jsonl",
        [
            claude_record("user", "u1", None, "root", cwd=cwd),
            claude_record("assistant", "a1", "u1", "answer", cwd=cwd),
            {
                "type": "system",
                "subtype": "compact_boundary",
                "uuid": "boundary",
                "parentUuid": None,
                "logicalParentUuid": "a1",
                "sessionId": "11111111-1111-4111-8111-111111111111",
                "timestamp": "2026-08-17T12:00:02Z",
                "cwd": cwd,
                "version": "2.1.209",
            },
            claude_record("user", "abandoned", "a1", "not active", cwd=cwd),
            {"type": "last-prompt", "leafUuid": "boundary"},
        ],
    )

    session = claude.parse(path)

    assert [event.text for event in session.events if event.kind == EventKind.MESSAGE] == [
        "root",
        "answer",
    ]
    assert session.event_counts() == {"compaction": 1, "message": 2, "opaque": 1}


def test_claude_compaction_pair_maps_once_and_keeps_mainline(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    summary = claude_record("user", "summary", "boundary", "summary text", cwd=cwd)
    summary["isCompactSummary"] = True
    summary["isVisibleInTranscriptOnly"] = True
    path = write_jsonl(
        tmp_path / "claude-compaction.jsonl",
        [
            claude_record("user", "u1", None, "root", cwd=cwd),
            claude_record("assistant", "a1", "u1", "answer", cwd=cwd),
            {
                "type": "system",
                "subtype": "compact_boundary",
                "uuid": "boundary",
                "parentUuid": None,
                "logicalParentUuid": "a1",
                "sessionId": "11111111-1111-4111-8111-111111111111",
                "timestamp": "2026-08-17T12:00:02Z",
                "cwd": cwd,
                "version": "2.1.209",
            },
            summary,
            claude_record("assistant", "a2", "summary", "after summary", cwd=cwd),
            claude_record("user", "abandoned", "a1", "not active", cwd=cwd),
            {"type": "last-prompt", "leafUuid": "a2"},
        ],
    )

    source = claude.parse(path)
    assert [event.text for event in source.events if event.kind != EventKind.OPAQUE] == [
        "root",
        "answer",
        "summary text",
        "after summary",
    ]
    artifact = convert_session(
        source,
        ConversionOptions(target_format=AgentFormat.CODEX, session_id=TARGET_ID, cwd=tmp_path),
    )
    records = [json.loads(line) for line in artifact.native_bytes.splitlines()]
    assert sum(record["type"] == "compacted" for record in records) == 1
    assert artifact.dropped == {"opaque:inactive_or_metadata_conversation_record": 1}


def test_claude_compaction_logical_back_edge_terminates_cycle(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    summary = claude_record("user", "summary", "boundary", "summary text", cwd=cwd)
    summary["isCompactSummary"] = True
    summary["isVisibleInTranscriptOnly"] = True
    path = write_jsonl(
        tmp_path / "claude-compaction-back-edge.jsonl",
        [
            {
                "type": "system",
                "subtype": "compact_boundary",
                "uuid": "boundary",
                "parentUuid": None,
                "logicalParentUuid": "u2",
                "sessionId": "11111111-1111-4111-8111-111111111111",
                "timestamp": "2026-08-17T12:00:00Z",
                "cwd": cwd,
                "version": "2.1.209",
                "compactMetadata": {
                    "preservedSegment": {
                        "anchorUuid": "summary",
                        "headUuid": "a1",
                        "tailUuid": "u2",
                    },
                    "preservedMessages": {
                        "uuids": ["a1", "u2"],
                        "allUuids": ["a1", "u2"],
                    },
                },
            },
            summary,
            claude_record("assistant", "a1", "summary", "after summary", cwd=cwd),
            claude_record("user", "u2", "a1", "continue", cwd=cwd),
            claude_record("assistant", "a2", "u2", "complete", cwd=cwd),
            {"type": "last-prompt", "leafUuid": "a2"},
        ],
    )

    session = claude.parse(path)

    assert [event.text for event in session.events] == [
        "summary text",
        "after summary",
        "continue",
        "complete",
    ]


def test_claude_to_codex_preserves_messages_and_tools(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    source_path = write_jsonl(
        tmp_path / "claude.jsonl",
        [
            claude_record("user", "u1", None, "run it", cwd=cwd),
            claude_record(
                "assistant",
                "a1",
                "u1",
                [
                    {"type": "text", "text": "running"},
                    {
                        "type": "tool_use",
                        "id": "tool-1",
                        "name": "Shell",
                        "input": {"command": "pwd"},
                    },
                ],
                cwd=cwd,
            ),
            claude_record(
                "user",
                "u2",
                "a1",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tool-1",
                        "content": "/work",
                    }
                ],
                cwd=cwd,
            ),
            claude_record("assistant", "a2", "u2", "done", cwd=cwd),
        ],
    )
    source = load_session(source_path)

    artifact = convert_session(
        source,
        ConversionOptions(
            target_format=AgentFormat.CODEX,
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )
    target_path = tmp_path / "target.jsonl"
    target_path.write_bytes(artifact.native_bytes)
    reparsed = codex.parse(target_path)

    assert artifact.native_record_count == 9
    assert artifact.dropped == {}
    assert [event.kind for event in reparsed.events] == [
        EventKind.MESSAGE,
        EventKind.MESSAGE,
        EventKind.TOOL_CALL,
        EventKind.TOOL_RESULT,
        EventKind.MESSAGE,
    ]
    call = reparsed.events[2]
    assert call.tool_name == "Shell"
    assert call.tool_call_id == "tool-1"
    assert call.payload["input"] == {"command": "pwd"}


def test_codex_to_claude_creates_linear_native_graph(tmp_path: Path) -> None:
    source_path = write_jsonl(
        tmp_path / "codex.jsonl",
        [
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "session_id": "22222222-2222-4222-8222-222222222222",
                    "id": "22222222-2222-4222-8222-222222222222",
                    "timestamp": "2026-08-17T12:00:00Z",
                    "cwd": str(tmp_path),
                    "originator": "codex",
                    "cli_version": "0.144.4",
                    "source": "cli",
                    "model_provider": "openai",
                },
            },
            {
                "timestamp": "2026-08-17T12:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "hello"}],
                },
            },
            {
                "timestamp": "2026-08-17T12:00:02Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "hi"}],
                },
            },
        ],
    )
    source = codex.parse(source_path)

    artifact = convert_session(
        source,
        ConversionOptions(
            target_format=AgentFormat.CLAUDE,
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )
    records = [json.loads(line) for line in artifact.native_bytes.splitlines()]

    assert [record["type"] for record in records] == ["user", "assistant"]
    assert records[0]["parentUuid"] is None
    assert records[1]["parentUuid"] == records[0]["uuid"]
    assert all(record["sessionId"] == TARGET_ID for record in records)


def test_codex_developer_messages_are_not_converted_to_user_prompts(tmp_path: Path) -> None:
    source_path = write_jsonl(
        tmp_path / "codex-roles.jsonl",
        [
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "timestamp": "2026-08-17T12:00:00Z",
                    "cwd": str(tmp_path),
                    "originator": "codex",
                    "cli_version": "0.144.4",
                    "model_provider": "openai",
                },
            },
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "developer",
                    "content": [{"type": "input_text", "text": "privileged instructions"}],
                },
            },
            {
                "timestamp": "2026-08-17T12:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "actual request"}],
                },
            },
        ],
    )

    source = codex.parse(source_path)
    assert [event.role for event in source.events] == [Role.SYSTEM, Role.USER]
    artifact = convert_session(
        source,
        ConversionOptions(target_format=AgentFormat.CLAUDE, session_id=TARGET_ID, cwd=tmp_path),
    )
    records = [json.loads(line) for line in artifact.native_bytes.splitlines()]
    assert [record["message"]["content"] for record in records] == ["actual request"]
    assert artifact.dropped == {"message:privileged_role": 1}


def test_codex_developer_images_are_not_converted_to_user_images(tmp_path: Path) -> None:
    source_path = write_jsonl(
        tmp_path / "codex-developer-image.jsonl",
        [
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "timestamp": "2026-08-17T12:00:00Z",
                    "cwd": str(tmp_path),
                    "originator": "codex",
                    "cli_version": "0.144.4",
                    "model_provider": "openai",
                },
            },
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "developer",
                    "content": [{"type": "input_image", "image_url": "data:image/png;base64,AAAA"}],
                },
            },
            {
                "timestamp": "2026-08-17T12:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "actual request"}],
                },
            },
        ],
    )

    artifact = convert_session(
        codex.parse(source_path),
        ConversionOptions(target_format=AgentFormat.CLAUDE, session_id=TARGET_ID, cwd=tmp_path),
    )
    records = [json.loads(line) for line in artifact.native_bytes.splitlines()]
    assert [record["message"]["content"] for record in records] == ["actual request"]
    assert artifact.dropped == {"context:privileged_image": 1}


@pytest.mark.parametrize("field", ["thread_name", "name"])
def test_codex_parser_reads_current_and_legacy_thread_name_fields(
    tmp_path: Path, field: str
) -> None:
    source = write_jsonl(
        tmp_path / f"codex-title-{field}.jsonl",
        [
            {
                "timestamp": "2026-08-18T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "11111111-1111-4111-8111-111111111111",
                    "timestamp": "2026-08-18T12:00:00Z",
                    "cwd": str(tmp_path),
                    "cli_version": "0.147.0",
                    "history_mode": "legacy",
                },
            },
            {
                "timestamp": "2026-08-18T12:00:01Z",
                "type": "event_msg",
                "payload": {"type": "thread_name_updated", field: "Synthetic title"},
            },
            {
                "timestamp": "2026-08-18T12:00:02Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "question"}],
                },
            },
        ],
    )

    assert codex.parse(source).title == "Synthetic title"


def test_import_paths_are_native_and_manifest_is_private(tmp_path: Path) -> None:
    source_path = write_jsonl(
        tmp_path / "codex.jsonl",
        [
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "timestamp": "2026-08-17T12:00:00Z",
                    "cwd": str(tmp_path / "a.b_c-d e"),
                    "originator": "codex",
                    "cli_version": "0.144.4",
                    "model_provider": "openai",
                },
            },
            {
                "timestamp": "2026-08-17T12:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "hello"}],
                },
            },
        ],
    )
    artifact = convert_session(
        codex.parse(source_path),
        ConversionOptions(target_format=AgentFormat.CLAUDE, session_id=TARGET_ID),
    )
    native_path, manifest_path = target_import_paths(artifact, tmp_path / "claude-home")

    assert native_path.name == f"{TARGET_ID}.jsonl"
    assert "a-b-c-d-e" in native_path.parent.name
    write_artifact(artifact, output_path=native_path, manifest_path=manifest_path)
    assert native_path.exists()
    assert manifest_path.exists()
    assert native_path.stat().st_mode & 0o777 == 0o600
    assert manifest_path.stat().st_mode & 0o777 == 0o600
    manifest = json.loads(manifest_path.read_text())
    assert manifest["source"]["sha256"] == artifact.source.source_sha256
    assert manifest["target"]["sha256"] == artifact.target_sha256


def test_images_map_through_portable_data_urls(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    source_path = write_jsonl(
        tmp_path / "claude-image.jsonl",
        [
            claude_record(
                "user",
                "u1",
                None,
                [
                    {"type": "text", "text": "inspect this"},
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": "c3ludGhldGlj",
                        },
                    },
                ],
                cwd=cwd,
            )
        ],
    )

    codex_artifact = convert_session(
        claude.parse(source_path),
        ConversionOptions(target_format=AgentFormat.CODEX, session_id=TARGET_ID, cwd=tmp_path),
    )
    codex_records = [json.loads(line) for line in codex_artifact.native_bytes.splitlines()]
    image_item = next(
        record
        for record in codex_records
        if record["type"] == "response_item"
        and record["payload"].get("content", [{}])[0].get("type") == "input_image"
    )
    assert image_item["payload"]["content"][0]["image_url"] == (
        "data:image/png;base64,c3ludGhldGlj"
    )
    assert codex_artifact.dropped == {}

    codex_path = tmp_path / "codex-image.jsonl"
    codex_path.write_bytes(codex_artifact.native_bytes)
    claude_artifact = convert_session(
        codex.parse(codex_path),
        ConversionOptions(
            target_format=AgentFormat.CLAUDE,
            session_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            cwd=tmp_path,
        ),
    )
    claude_records = [json.loads(line) for line in claude_artifact.native_bytes.splitlines()]
    image_block = next(
        block
        for record in claude_records
        for block in (
            record["message"]["content"] if isinstance(record["message"]["content"], list) else []
        )
        if block.get("type") == "image"
    )
    assert image_block["source"] == {
        "type": "base64",
        "media_type": "image/png",
        "data": "c3ludGhldGlj",
    }
    assert claude_artifact.dropped == {}


def test_structured_tool_results_preserve_text_and_images(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    source_path = write_jsonl(
        tmp_path / "claude-tool-result.jsonl",
        [
            claude_record(
                "assistant",
                "a1",
                None,
                [{"type": "tool_use", "id": "tool-1", "name": "Read", "input": {}}],
                cwd=cwd,
            ),
            claude_record(
                "user",
                "u1",
                "a1",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tool-1",
                        "content": [
                            {"type": "text", "text": "result"},
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": "image/jpeg",
                                    "data": "c3ludGhldGlj",
                                },
                            },
                            {"type": "tool_reference", "tool_name": "Read"},
                        ],
                    }
                ],
                cwd=cwd,
            ),
        ],
    )

    artifact = convert_session(
        claude.parse(source_path),
        ConversionOptions(target_format=AgentFormat.CODEX, session_id=TARGET_ID, cwd=tmp_path),
    )
    records = [json.loads(line) for line in artifact.native_bytes.splitlines()]
    output = next(
        record["payload"]["output"]
        for record in records
        if record["type"] == "response_item"
        and record["payload"].get("type") == "function_call_output"
    )
    assert output == [
        {"type": "input_text", "text": "result"},
        {
            "type": "input_image",
            "image_url": "data:image/jpeg;base64,c3ludGhldGlj",
        },
    ]
    assert artifact.dropped == {"tool_result:tool_reference": 1}


def test_missing_tool_ids_are_linked_and_reported(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    source_path = write_jsonl(
        tmp_path / "claude-missing-tool-id.jsonl",
        [
            claude_record(
                "assistant",
                "a1",
                None,
                [{"type": "tool_use", "name": "Read", "input": {}}],
                cwd=cwd,
            ),
            claude_record(
                "user",
                "u1",
                "a1",
                [{"type": "tool_result", "content": "result"}],
                cwd=cwd,
            ),
        ],
    )

    artifact = convert_session(
        claude.parse(source_path),
        ConversionOptions(target_format=AgentFormat.CODEX, session_id=TARGET_ID, cwd=tmp_path),
    )
    response_items = [
        json.loads(line)["payload"]
        for line in artifact.native_bytes.splitlines()
        if json.loads(line)["type"] == "response_item"
    ]
    call = next(item for item in response_items if item["type"] == "function_call")
    output = next(item for item in response_items if item["type"] == "function_call_output")
    assert call["call_id"] == output["call_id"]
    assert artifact.dropped == {"tool_call:missing_id": 1, "tool_result:missing_id": 1}


def test_orphan_and_duplicate_tool_ids_are_reported_in_both_directions(
    tmp_path: Path,
) -> None:
    cwd = str(tmp_path)
    claude_source = write_jsonl(
        tmp_path / "claude-invalid-tool-links.jsonl",
        [
            claude_record("user", "u0", None, "start", cwd=cwd),
            claude_record(
                "assistant",
                "a1",
                "u0",
                [
                    {"type": "tool_use", "id": "duplicate", "name": "Read", "input": {}},
                    {"type": "tool_use", "id": "duplicate", "name": "Read", "input": {}},
                ],
                cwd=cwd,
            ),
            claude_record(
                "user",
                "u1",
                "a1",
                [
                    {"type": "tool_result", "tool_use_id": "orphan", "content": "one"},
                    {"type": "tool_result", "tool_use_id": "orphan", "content": "two"},
                ],
                cwd=cwd,
            ),
        ],
    )
    claude_artifact = convert_session(
        claude.parse(claude_source),
        ConversionOptions(target_format=AgentFormat.CODEX, cwd=tmp_path),
    )
    assert claude_artifact.dropped == {
        "tool_call:duplicate_id": 1,
        "tool_result:duplicate_id": 1,
        "tool_result:orphan_id": 2,
    }
    orphan_warning = next(
        warning
        for warning in claude_artifact.warnings
        if warning.get("event_kind") == "tool_result:orphan_id"
    )
    assert "record was retained" in orphan_warning["message"]

    codex_source = write_jsonl(
        tmp_path / "codex-invalid-tool-links.jsonl",
        [
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "cwd": cwd,
                    "cli_version": "0.144.4",
                },
            },
            *[
                {
                    "timestamp": "2026-08-17T12:00:01Z",
                    "type": "response_item",
                    "payload": {
                        "type": "function_call",
                        "name": "Read",
                        "arguments": "{}",
                        "call_id": "duplicate",
                    },
                }
                for _ in range(2)
            ],
            *[
                {
                    "timestamp": "2026-08-17T12:00:02Z",
                    "type": "response_item",
                    "payload": {
                        "type": "function_call_output",
                        "call_id": "orphan",
                        "output": output,
                    },
                }
                for output in ("one", "two")
            ],
        ],
    )
    codex_artifact = convert_session(
        codex.parse(codex_source),
        ConversionOptions(target_format=AgentFormat.CLAUDE, cwd=tmp_path),
    )
    assert codex_artifact.dropped == {
        "tool_call:duplicate_id": 1,
        "tool_result:duplicate_id": 1,
        "tool_result:orphan_id": 2,
    }


def test_metadata_only_session_has_specific_empty_history_error(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "metadata-only.jsonl",
        [
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "cwd": str(tmp_path),
                    "cli_version": "0.144.4",
                },
            }
        ],
    )

    with pytest.raises(SessionMigrateError, match="no resumable conversation history"):
        convert_session(
            codex.parse(path),
            ConversionOptions(target_format=AgentFormat.CLAUDE, cwd=tmp_path),
        )


def test_invalid_event_timestamp_falls_back_and_is_reported(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    first = claude_record("user", "u1", None, "hello", cwd=cwd)
    second = claude_record("assistant", "a1", "u1", "hi", cwd=cwd)
    second["timestamp"] = "not-a-timestamp"
    source_path = write_jsonl(tmp_path / "claude-time.jsonl", [first, second])

    artifact = convert_session(
        claude.parse(source_path),
        ConversionOptions(
            target_format=AgentFormat.CODEX,
            session_id=TARGET_ID,
            cwd=tmp_path,
            target_cli_version="9.9.9",
        ),
    )
    records = [json.loads(line) for line in artifact.native_bytes.splitlines()]
    assert all(record["timestamp"] != "not-a-timestamp" for record in records)
    assert artifact.dropped == {"timestamp:invalid": 1}
    assert any(warning["code"] == "unvalidated_target_version" for warning in artifact.warnings)


def test_load_session_rejects_source_change_during_parse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_jsonl(
        tmp_path / "changing.jsonl",
        [claude_record("user", "u1", None, "hello", cwd=str(tmp_path))],
    )
    original_parse = claude.parse

    def parse_then_append(source_path: Path) -> Session:
        session = original_parse(source_path)
        with source_path.open("a") as stream:
            stream.write("{}\n")
        return session

    monkeypatch.setattr(claude, "parse", parse_then_append)

    with pytest.raises(JsonlError, match="source session changed"):
        load_session(path, AgentFormat.CLAUDE)


def test_rejects_unknown_history_mode_and_expands_replacement_history(tmp_path: Path) -> None:
    base_meta = {
        "timestamp": "2026-08-17T12:00:00Z",
        "type": "session_meta",
        "payload": {
            "id": "22222222-2222-4222-8222-222222222222",
            "timestamp": "2026-08-17T12:00:00Z",
            "cwd": str(tmp_path),
            "cli_version": "0.144.4",
            "model_provider": "openai",
        },
    }
    # "paginated" is the layout Codex 0.147+ writes and is now accepted; see
    # tests/test_codex_paginated_history_mode.py for the equivalence evidence.
    # An unrecognized mode must still fail closed.
    future = json.loads(json.dumps(base_meta))
    future["payload"]["history_mode"] = "some-future-mode"
    future_path = write_jsonl(tmp_path / "future-mode.jsonl", [future])
    with pytest.raises(SessionMigrateError, match="history mode"):
        codex.parse(future_path)

    replacement_path = write_jsonl(
        tmp_path / "replacement.jsonl",
        [
            base_meta,
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "visible history"}],
                },
            },
            {
                "timestamp": "2026-08-17T12:00:01Z",
                "type": "event_msg",
                "payload": {"type": "context_compacted"},
            },
            {
                "timestamp": "2026-08-17T12:00:01Z",
                "type": "compacted",
                "payload": {
                    "message": "summary",
                    "replacement_history": [
                        {
                            "type": "compaction",
                            "encrypted_content": "opaque-provider-state",
                        }
                    ],
                },
            },
        ],
    )
    session = codex.parse(replacement_path)
    assert [event.kind for event in session.events] == [
        EventKind.MESSAGE,
        EventKind.COMPACTION,
    ]
    artifact = convert_session(
        session,
        ConversionOptions(target_format=AgentFormat.CLAUDE, cwd=tmp_path),
    )
    assert artifact.dropped == {"compaction:replacement_history_expanded": 1}
    assert "visible pre-compaction transcript" in artifact.warnings[0]["message"]


def test_codex_mixed_ui_messages_recover_only_unmatched_fallback(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "partial-rollout.jsonl",
        [
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "cwd": str(tmp_path),
                    "cli_version": "0.144.4",
                },
            },
            {
                "timestamp": "2026-08-17T12:00:01Z",
                "type": "event_msg",
                "payload": {"type": "user_message", "message": "canonical"},
            },
            {
                "timestamp": "2026-08-17T12:00:02Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "canonical"}],
                },
            },
            {
                "timestamp": "2026-08-17T12:00:03Z",
                "type": "event_msg",
                "payload": {"type": "agent_message", "message": "partial only"},
            },
        ],
    )

    session = codex.parse(path)

    assert [event.kind for event in session.events] == [EventKind.MESSAGE, EventKind.MESSAGE]
    assert [event.text for event in session.events] == ["canonical", "partial only"]
    assert session.events[-1].payload == {"ui_only_projection": True}
    artifact = convert_session(
        session,
        ConversionOptions(target_format=AgentFormat.CLAUDE, cwd=tmp_path),
    )
    assert artifact.dropped == {"message:ui_only_projection": 1}
    assert "retained as visible conversation history" in artifact.warnings[0]["message"]


def test_rejects_invalid_claude_graphs(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    duplicate_path = write_jsonl(
        tmp_path / "duplicate.jsonl",
        [
            claude_record("user", "same", None, "one", cwd=cwd),
            claude_record("assistant", "same", None, "two", cwd=cwd),
        ],
    )
    with pytest.raises(SessionMigrateError, match="duplicate record UUID"):
        claude.parse(duplicate_path)

    mixed = claude_record("assistant", "a1", "u1", "two", cwd=cwd)
    mixed["sessionId"] = "99999999-9999-4999-8999-999999999999"
    mixed_path = write_jsonl(
        tmp_path / "mixed-session.jsonl",
        [claude_record("user", "u1", None, "one", cwd=cwd), mixed],
    )
    with pytest.raises(SessionMigrateError, match="mixed sessionId"):
        claude.parse(mixed_path)

    broken_path = write_jsonl(
        tmp_path / "broken-parent.jsonl",
        [claude_record("assistant", "a1", "missing", "answer", cwd=cwd)],
    )
    with pytest.raises(SessionMigrateError, match="missing parent UUID"):
        claude.parse(broken_path)


def test_rejects_standalone_claude_sidechain_with_precise_error(tmp_path: Path) -> None:
    record = claude_record("user", "u1", None, "subagent prompt", cwd=str(tmp_path))
    record["isSidechain"] = True
    path = write_jsonl(tmp_path / "sidechain.jsonl", [record])

    with pytest.raises(SessionMigrateError, match="sidechain/subagent"):
        claude.parse(path)


def test_custom_tool_input_is_wrapped_and_reported(tmp_path: Path) -> None:
    source_path = write_jsonl(
        tmp_path / "codex-custom-tool.jsonl",
        [
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "timestamp": "2026-08-17T12:00:00Z",
                    "cwd": str(tmp_path),
                    "cli_version": "0.144.4",
                    "model_provider": "openai",
                },
            },
            {
                "timestamp": "2026-08-17T12:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "custom_tool_call",
                    "name": "freeform",
                    "input": "raw input",
                    "call_id": "call-1",
                },
            },
        ],
    )

    artifact = convert_session(
        codex.parse(source_path),
        ConversionOptions(target_format=AgentFormat.CLAUDE, session_id=TARGET_ID, cwd=tmp_path),
    )
    records = [json.loads(line) for line in artifact.native_bytes.splitlines()]
    assert records[0]["message"]["content"][0]["input"] == {"input": "raw input"}
    assert artifact.dropped == {"tool_call:non_object_input": 1}


def test_invalid_image_media_is_omitted_and_reported(tmp_path: Path) -> None:
    cwd = str(tmp_path)
    source_path = write_jsonl(
        tmp_path / "invalid-image.jsonl",
        [
            claude_record(
                "user",
                "u1",
                None,
                [
                    {"type": "text", "text": "safe text remains"},
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "text/html",
                            "data": "PGgxPk5PUEU8L2gxPg==",
                        },
                    },
                ],
                cwd=cwd,
            )
        ],
    )

    artifact = convert_session(
        claude.parse(source_path),
        ConversionOptions(target_format=AgentFormat.CODEX, session_id=TARGET_ID, cwd=tmp_path),
    )
    assert artifact.dropped == {"context:image": 1}
    assert b"text/html" not in artifact.native_bytes


def test_rejects_conversion_without_resumable_history(tmp_path: Path) -> None:
    source_path = write_jsonl(
        tmp_path / "title-only.jsonl",
        [
            {
                "type": "custom-title",
                "customTitle": "Synthetic title",
                "sessionId": "11111111-1111-4111-8111-111111111111",
            }
        ],
    )

    with pytest.raises(SessionMigrateError, match="no resumable conversation history"):
        convert_session(
            claude.parse(source_path),
            ConversionOptions(target_format=AgentFormat.CODEX, session_id=TARGET_ID, cwd=tmp_path),
        )


def test_unknown_structured_tool_output_is_counted(tmp_path: Path) -> None:
    source_path = write_jsonl(
        tmp_path / "codex-encrypted-tool-output.jsonl",
        [
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "timestamp": "2026-08-17T12:00:00Z",
                    "cwd": str(tmp_path),
                    "cli_version": "0.144.4",
                    "model_provider": "openai",
                },
            },
            {
                "timestamp": "2026-08-17T12:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "name": "tool",
                    "arguments": "{}",
                    "call_id": "call-1",
                },
            },
            {
                "timestamp": "2026-08-17T12:00:02Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call_output",
                    "call_id": "call-1",
                    "output": [
                        {"type": "encrypted_content", "data": "opaque"},
                        17,
                    ],
                },
            },
        ],
    )

    artifact = convert_session(
        codex.parse(source_path),
        ConversionOptions(target_format=AgentFormat.CLAUDE, session_id=TARGET_ID, cwd=tmp_path),
    )
    assert artifact.dropped == {"tool_result:opaque": 2}


def test_malformed_known_tool_result_blocks_are_counted_in_both_directions(
    tmp_path: Path,
) -> None:
    cwd = str(tmp_path)
    claude_source = write_jsonl(
        tmp_path / "claude-malformed-tool-result.jsonl",
        [
            claude_record("user", "u1", None, "start", cwd=cwd),
            claude_record(
                "assistant",
                "a1",
                "u1",
                [{"type": "tool_use", "id": "call-1", "name": "Read", "input": {}}],
                cwd=cwd,
            ),
            claude_record(
                "user",
                "u2",
                "a1",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": "call-1",
                        "content": [
                            {"type": "image", "source": {"type": "base64"}},
                            {"type": "tool_reference"},
                        ],
                    }
                ],
                cwd=cwd,
            ),
        ],
    )
    claude_artifact = convert_session(
        claude.parse(claude_source),
        ConversionOptions(target_format=AgentFormat.CODEX, cwd=tmp_path),
    )
    assert claude_artifact.dropped == {"tool_result:opaque": 2}

    codex_source = write_jsonl(
        tmp_path / "codex-malformed-tool-result.jsonl",
        [
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "timestamp": "2026-08-17T12:00:00Z",
                    "cwd": cwd,
                    "cli_version": "0.144.4",
                    "model_provider": "openai",
                },
            },
            {
                "timestamp": "2026-08-17T12:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "name": "Read",
                    "arguments": "{}",
                    "call_id": "call-1",
                },
            },
            {
                "timestamp": "2026-08-17T12:00:02Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call_output",
                    "call_id": "call-1",
                    "output": [
                        {"type": "input_image"},
                        {"type": "tool_reference"},
                    ],
                },
            },
        ],
    )
    codex_artifact = convert_session(
        codex.parse(codex_source),
        ConversionOptions(target_format=AgentFormat.CLAUDE, cwd=tmp_path),
    )
    assert codex_artifact.dropped == {"tool_result:opaque": 2}


def test_manifest_failure_does_not_delete_replaced_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_path = write_jsonl(
        tmp_path / "codex.jsonl",
        [
            {
                "timestamp": "2026-08-17T12:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "timestamp": "2026-08-17T12:00:00Z",
                    "cwd": str(tmp_path),
                    "cli_version": "0.144.4",
                    "model_provider": "openai",
                },
            },
            {
                "timestamp": "2026-08-17T12:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "hello"}],
                },
            },
        ],
    )
    artifact = convert_session(
        codex.parse(source_path),
        ConversionOptions(target_format=AgentFormat.CLAUDE, session_id=TARGET_ID, cwd=tmp_path),
    )
    output_path = tmp_path / "output.jsonl"
    manifest_path = tmp_path / "manifest.json"
    original_writer = conversion.write_private_atomic
    calls = 0

    def fail_after_replacement(path: Path, data: bytes) -> tuple[int, int]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return original_writer(path, data)
        output_path.unlink()
        output_path.write_bytes(b"replacement owned by another process")
        raise JsonlError("synthetic manifest failure")

    monkeypatch.setattr(conversion, "write_private_atomic", fail_after_replacement)

    with pytest.raises(JsonlError, match="synthetic manifest failure"):
        write_artifact(
            artifact,
            output_path=output_path,
            manifest_path=manifest_path,
        )

    assert output_path.read_bytes() == b"replacement owned by another process"


def test_claude_fixture_semantics_survive_codex_round_trip(tmp_path: Path) -> None:
    fixture = Path(__file__).parent / "fixtures" / "claude-2.1.209" / "basic.jsonl"
    source = claude.parse(fixture)
    artifact = convert_session(
        source,
        ConversionOptions(target_format=AgentFormat.CODEX, session_id=TARGET_ID, cwd=tmp_path),
    )
    converted = tmp_path / "converted-codex.jsonl"
    converted.write_bytes(artifact.native_bytes)
    reparsed = codex.parse(converted)

    assert semantic_signature(source, omit={EventKind.OPAQUE}) == semantic_signature(reparsed)


def test_codex_fixture_semantics_survive_claude_round_trip(tmp_path: Path) -> None:
    fixture = Path(__file__).parent / "fixtures" / "codex-0.144.4" / "basic.jsonl"
    source = codex.parse(fixture)
    artifact = convert_session(
        source,
        ConversionOptions(target_format=AgentFormat.CLAUDE, session_id=TARGET_ID, cwd=tmp_path),
    )
    converted = tmp_path / "converted-claude.jsonl"
    converted.write_bytes(artifact.native_bytes)
    reparsed = claude.parse(converted)

    assert semantic_signature(source, omit={EventKind.COMPACTION}) == semantic_signature(reparsed)


def test_load_zcode_session_addresses_the_shared_store_by_native_id(tmp_path: Path) -> None:
    database, _ = installed(tmp_path)
    home = zcode.home_root(database)
    native_id = zcode.native_session_id(TARGET_UUID)

    session = load_zcode_session(native_id, source_home=home)

    assert session.source_format == AgentFormat.ZCODE
    assert session.session_id == native_id
    assert session.source_path == Path(f"zcode:{native_id}")
    assert session.title == "Fix timeline merging"

    bare = load_zcode_session(TARGET_UUID, source_home=home)
    assert bare.session_id == native_id
    assert bare.source_path == session.source_path

    with pytest.raises(SessionMigrateError, match="not present"):
        load_zcode_session(OTHER_ID, source_home=home)


def test_zcode_target_conversion_pins_the_native_identity_and_defaults(
    tmp_path: Path,
) -> None:
    artifact = convert_session(
        portable_session(tmp_path),
        ConversionOptions(target_format=AgentFormat.ZCODE, session_id=TARGET_UUID, cwd=tmp_path),
    )

    assert artifact.session_id == zcode.native_session_id(TARGET_UUID)
    assert artifact.target_cli_version == zcode.PINNED_ZCODE_VERSION
    assert artifact.native_record_count == zcode.native_record_count(artifact.native_bytes)
    assert artifact.dropped == {
        "compaction:boundary_metadata": 1,
        "thinking:private": 1,
        "thinking:provider_payload": 1,
    }
    bundle = zcode.validate_native_bytes(artifact.native_bytes, artifact.session_id)
    assert bundle.session["title"] == "Fix timeline merging"
    assert bundle.task["model"] == "fixture-model"

    with pytest.raises(SessionMigrateError, match="pinned writer"):
        convert_session(
            portable_session(tmp_path),
            ConversionOptions(
                target_format=AgentFormat.ZCODE,
                session_id=TARGET_UUID,
                cwd=tmp_path,
                target_cli_version="9.9.9",
            ),
        )

    custom_model = convert_session(
        portable_session(tmp_path),
        ConversionOptions(
            target_format=AgentFormat.ZCODE,
            session_id=TARGET_UUID,
            cwd=tmp_path,
            model="overridden-model",
        ),
    )
    bundle = zcode.validate_native_bytes(custom_model.native_bytes, custom_model.session_id)
    assert bundle.task["model"] == "overridden-model"


def test_install_zcode_artifact_reserves_manifest_and_refuses_reinstalls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        # conversion._fsync_directory cannot os.open() a directory on Windows;
        # the shared-DB installer's manifest reservation then reports failure
        # after the native import already succeeded.  The adapter-level writer
        # already skips the directory flush there (formats/zcode.py), so apply
        # the same platform behavior to the conversion layer under test.
        monkeypatch.setattr(conversion, "_fsync_directory", lambda _path: None)

    artifact = convert_session(
        portable_session(tmp_path),
        ConversionOptions(target_format=AgentFormat.ZCODE, session_id=TARGET_UUID, cwd=tmp_path),
    )
    home = create_store(tmp_path / "zcode-home")

    dry_database, dry_manifest = install_zcode_artifact(artifact, target_home=home, dry_run=True)
    assert dry_database == zcode.database_path(home)
    assert dry_manifest == shared_database_manifest_path(artifact, target_home=home)
    assert not dry_manifest.exists()
    with sqlite3.connect(dry_database) as database:
        assert database.execute("SELECT COUNT(*) FROM session").fetchone()[0] == 0

    database, manifest_path = install_zcode_artifact(artifact, target_home=home)
    assert database == zcode.database_path(home)
    assert manifest_path == (
        home / "session-migrate" / "manifests" / f"zcode-{artifact.session_id}.json"
    )
    manifest = json.loads(manifest_path.read_text())
    assert manifest["target"]["format"] == "zcode"
    assert manifest["target"]["path"] == f"zcode:{artifact.session_id}"
    assert manifest["target"]["sha256"] == artifact.target_sha256

    with pytest.raises(JsonlError, match="refusing to overwrite existing target"):
        install_zcode_artifact(artifact, target_home=home)

    claude_artifact = convert_session(
        portable_session(tmp_path),
        ConversionOptions(target_format=AgentFormat.CLAUDE, session_id=TARGET_UUID, cwd=tmp_path),
    )
    with pytest.raises(SessionMigrateError, match="database-backed target"):
        shared_database_manifest_path(claude_artifact, target_home=home)


def test_opencode_v2_session_model_falls_back_to_explicit_target_model(tmp_path: Path) -> None:
    session = replace(
        portable_session(tmp_path),
        model=None,
        model_provider=None,
        events=(
            Event(
                kind=EventKind.OPAQUE,
                payload={"reason": "synthetic_metadata"},
                provenance=Provenance(0, "system"),
            ),
        ),
        raw_record_count=1,
    )
    session_id = "ses_" + TARGET_UUID.replace("-", "")
    data, dropped = opencode.serialize(
        session,
        session_id=session_id,
        cwd=tmp_path,
        cli_version="2.0.23",
        provider_id="builtin:zai-coding-plan",
        model_id="GLM-5.2",
    )
    value = json.loads(data)
    assert value["messages"] == []
    assert value["info"]["model"] == {"id": "GLM-5.2", "providerID": "builtin:zai-coding-plan"}
    assert dropped == {"opaque:synthetic_metadata": 1}
    with pytest.raises(SessionMigrateError, match="no resumable conversation context"):
        opencode.validate_native_bytes(data, session_id)
    with pytest.raises(SessionMigrateError, match="no resumable conversation context"):
        convert_session(
            session,
            ConversionOptions(
                target_format=TargetFormat.OPENCODE,
                target_cli_version="2.0.23",
                cwd=tmp_path,
                model_provider="builtin:zai-coding-plan",
                model="GLM-5.2",
            ),
        )


DOCUMENT_NAME = "pasted-text-20260715-005653-778b014a.txt"
DOCUMENT_TEXT = b"PASTED_DOCUMENT_NONCE_9c41\n"
DOCUMENT_BASE64 = "UEFTVEVEX0RPQ1VNRU5UX05PTkNFXzljNDEK"


def _document_session(tmp_path: Path, *, text: str | None = "summarize this paste") -> Session:
    events: list[Event] = []
    if text is not None:
        events.append(
            Event(
                EventKind.MESSAGE,
                Provenance(0, "message:user"),
                role=Role.USER,
                text=text,
                timestamp="2026-08-30T12:00:00Z",
            )
        )
    events.extend(
        [
            Event(
                EventKind.CONTEXT,
                Provenance(0, "message:user", block_index=2),
                role=Role.USER,
                timestamp="2026-08-30T12:00:00Z",
                payload={
                    "block_type": "document",
                    "name": DOCUMENT_NAME,
                    "mime": "text/plain",
                    "data": DOCUMENT_BASE64,
                },
            ),
            Event(
                EventKind.MESSAGE,
                Provenance(1, "message:assistant"),
                role=Role.ASSISTANT,
                text="read it",
                timestamp="2026-08-30T12:00:01Z",
            ),
        ]
    )
    return Session(
        source_format=AgentFormat.ZCODE,
        source_path=Path("zcode:sess_probe"),
        source_sha256="0" * 64,
        session_id="sess_probe",
        cwd=tmp_path,
        started_at="2026-08-30T12:00:00Z",
        cli_version="0.18.4",
        model="GLM-5.2",
        title="Pasted text",
        events=tuple(events),
        raw_record_count=4,
        model_provider="builtin:zai-coding-plan",
    )


def test_opencode_legacy_document_context_becomes_inline_file_part(tmp_path: Path) -> None:
    artifact = convert_session(
        _document_session(tmp_path),
        ConversionOptions(
            target_format=TargetFormat.OPENCODE,
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )

    assert artifact.dropped == {}
    value = json.loads(artifact.native_bytes)
    user = value["messages"][0]
    assert user["info"]["role"] == "user"
    assert [part["type"] for part in user["parts"]] == ["text", "file"]
    assert user["parts"][0]["text"] == "summarize this paste"
    file_part = user["parts"][1]
    assert file_part["mime"] == "text/plain"
    assert file_part["filename"] == DOCUMENT_NAME
    assert file_part["url"] == f"data:text/plain;base64,{DOCUMENT_BASE64}"
    assert base64.b64decode(file_part["url"].split(";base64,", 1)[1]) == DOCUMENT_TEXT
    opencode.validate_native_bytes(artifact.native_bytes, artifact.session_id)


def test_opencode_v2_document_context_becomes_named_inline_file(tmp_path: Path) -> None:
    artifact = convert_session(
        _document_session(tmp_path),
        ConversionOptions(
            target_format=TargetFormat.OPENCODE,
            target_cli_version="2.0.23",
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )

    assert artifact.dropped == {}
    value = json.loads(artifact.native_bytes)
    user = next(message for message in value["messages"] if message["type"] == "user")
    assert user["text"] == "summarize this paste"
    assert user["files"] == [
        {
            "name": DOCUMENT_NAME,
            "mime": "text/plain",
            "data": DOCUMENT_BASE64,
            "source": {"type": "inline"},
        }
    ]
    opencode.validate_native_bytes(artifact.native_bytes, artifact.session_id)


def test_opencode_document_only_user_message_is_preserved(tmp_path: Path) -> None:
    legacy = convert_session(
        _document_session(tmp_path, text=None),
        ConversionOptions(
            target_format=TargetFormat.OPENCODE,
            target_cli_version="1.17.20",
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )
    legacy_value = json.loads(legacy.native_bytes)
    legacy_parts = legacy_value["messages"][0]["parts"]
    assert [part["type"] for part in legacy_parts] == ["file"]
    assert legacy_parts[0]["filename"] == DOCUMENT_NAME
    opencode.validate_native_bytes(legacy.native_bytes, legacy.session_id)

    v2 = convert_session(
        _document_session(tmp_path, text=None),
        ConversionOptions(
            target_format=TargetFormat.OPENCODE,
            target_cli_version="2.0.23",
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )
    v2_value = json.loads(v2.native_bytes)
    v2_user = next(message for message in v2_value["messages"] if message["type"] == "user")
    assert v2_user["text"] == ""
    assert v2_user["files"] == [
        {
            "name": DOCUMENT_NAME,
            "mime": "text/plain",
            "data": DOCUMENT_BASE64,
            "source": {"type": "inline"},
        }
    ]
    opencode.validate_native_bytes(v2.native_bytes, v2.session_id)


def test_opencode_messages_without_documents_are_unchanged(tmp_path: Path) -> None:
    session = _document_session(tmp_path)
    without_document = replace(
        session,
        events=tuple(
            event
            for event in session.events
            if not (
                event.kind == EventKind.CONTEXT and event.payload.get("block_type") == "document"
            )
        ),
    )

    legacy = convert_session(
        without_document,
        ConversionOptions(
            target_format=TargetFormat.OPENCODE,
            target_cli_version="1.17.20",
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )
    legacy_value = json.loads(legacy.native_bytes)
    assert [part["type"] for part in legacy_value["messages"][0]["parts"]] == ["text"]
    assert b'"file"' not in legacy.native_bytes

    v2 = convert_session(
        without_document,
        ConversionOptions(
            target_format=TargetFormat.OPENCODE,
            target_cli_version="2.0.23",
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )
    v2_user = next(
        message for message in json.loads(v2.native_bytes)["messages"] if message["type"] == "user"
    )
    assert "files" not in v2_user
    assert b'"files"' not in v2.native_bytes


def test_opencode_oversized_document_is_counted_and_omitted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(opencode, "MAX_DOCUMENT_BASE64_CHARS", 8)
    artifact = convert_session(
        _document_session(tmp_path),
        ConversionOptions(
            target_format=TargetFormat.OPENCODE,
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )

    assert artifact.dropped == {"context:document": 1}
    value = json.loads(artifact.native_bytes)
    assert [part["type"] for part in value["messages"][0]["parts"]] == ["text"]
    opencode.validate_native_bytes(artifact.native_bytes, artifact.session_id)


@pytest.mark.parametrize(
    "change",
    [
        {"name": ""},
        {"data": "not base64!"},
        {"name": "n" * (opencode.MAX_DOCUMENT_NAME_CHARS + 1)},
    ],
)
def test_opencode_v2_validator_rejects_malformed_document_attachments(
    tmp_path: Path, change: dict[str, object]
) -> None:
    artifact = convert_session(
        _document_session(tmp_path),
        ConversionOptions(
            target_format=TargetFormat.OPENCODE,
            target_cli_version="2.0.23",
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )
    value = json.loads(artifact.native_bytes)
    user = next(message for message in value["messages"] if message["type"] == "user")
    user["files"][0].update(change)
    with pytest.raises(SessionMigrateError):
        opencode.validate_native_bytes(json.dumps(value).encode(), artifact.session_id)


@pytest.mark.parametrize(
    "change",
    [
        {"mime": "application/pdf"},
        {"name": ""},
        {"data": "not base64!"},
    ],
)
def test_opencode_unportable_document_context_is_counted(
    tmp_path: Path, change: dict[str, object]
) -> None:
    session = _document_session(tmp_path)
    events = tuple(
        replace(event, payload={**event.payload, **change})
        if event.kind == EventKind.CONTEXT
        else event
        for event in session.events
    )
    artifact = convert_session(
        replace(session, events=events),
        ConversionOptions(
            target_format=TargetFormat.OPENCODE,
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )

    assert artifact.dropped == {"context:document": 1}
    value = json.loads(artifact.native_bytes)
    assert [part["type"] for part in value["messages"][0]["parts"]] == ["text"]
    opencode.validate_native_bytes(artifact.native_bytes, artifact.session_id)


def test_opencode_legacy_validator_rejects_oversized_document_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = convert_session(
        _document_session(tmp_path),
        ConversionOptions(
            target_format=TargetFormat.OPENCODE,
            session_id=TARGET_ID,
            cwd=tmp_path,
        ),
    )
    value = json.loads(artifact.native_bytes)
    file_part = value["messages"][0]["parts"][1]
    file_part["url"] = f"data:text/plain;base64,{base64.b64encode(b'x' * 32).decode()}"
    monkeypatch.setattr(opencode, "MAX_DOCUMENT_BASE64_CHARS", 8)
    with pytest.raises(SessionMigrateError):
        opencode.validate_native_bytes(json.dumps(value).encode(), artifact.session_id)
    file_part["url"] = f"data:text/plain;base64,{DOCUMENT_BASE64}"
    file_part["filename"] = ""
    with pytest.raises(SessionMigrateError):
        opencode.validate_native_bytes(json.dumps(value).encode(), artifact.session_id)
