"""Corpus-source tests for the exact ZCode native-corpus fixture.

Unlike several corpus suites, no native ZCode CLI binary is required: the
fixture is verified through the loader, the reviewed IR, the route oracle,
and the adapter's own reader/writer contract, all of which run on Windows.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from native_corpus.loader import load_standalone_fixture
from native_corpus.route_oracle import (
    assert_artifact_warning_contract,
    assert_modality_loss_contract,
    assert_source_expectations,
    assert_tool_linkage,
    expected_loss_counters,
    expected_semantic_signature,
    materialize_and_reparse_target,
    parse_native_fixture,
)

from session_migrate.conversion import ConversionOptions, convert_session
from session_migrate.model import EventKind, Role, TargetFormat

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/native_corpus/v1/sources/zcode/0.15.2/portable-rich"
SESSION_ID = "sess_6f1c3a2e-8b47-4d59-9c02-7ae51d3b90f4"
PUBLIC_CWD = "//fixture/work"
TARGET_UUID = "abababab-abab-4bab-8bab-abababababab"


def test_zcode_promoted_fixture_matches_reviewed_ir(tmp_path: Path) -> None:
    fixture = load_standalone_fixture(FIXTURE)
    session = parse_native_fixture(fixture, tmp_path / "materialized")

    assert fixture.provenance.native_session_id == SESSION_ID
    assert fixture.provenance.native_cwd == PUBLIC_CWD
    assert session.session_id == SESSION_ID
    assert session.cwd == Path(PUBLIC_CWD)
    assert session.cli_version == "0.15.2"
    assert session.model == "GLM-5.2"
    assert session.model_provider == "builtin:zai-coding-plan"
    assert session.event_counts() == {
        "message": 4,
        "opaque": 16,
        "thinking": 4,
        "tool_call": 11,
        "tool_result": 11,
    }
    assert_source_expectations(fixture, session)
    assert_tool_linkage(session.events)

    opaque = [
        str(event.payload.get("reason"))
        for event in session.events
        if event.kind == EventKind.OPAQUE
    ]
    assert opaque[:2] == ["zcode_parent_session", "zcode_task_type_subagent_child"]
    assert opaque.count("zcode_step-start_part") == 7
    assert opaque.count("zcode_step-finish_part") == 7
    calls = [event.tool_name for event in session.events if event.kind == EventKind.TOOL_CALL]
    assert calls == [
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
    assert all(
        event.payload.get("is_error") is not True
        for event in session.events
        if event.kind == EventKind.TOOL_RESULT
    )
    assert all(
        str(event.text).startswith("SANITIZED_NATIVE_ZCODE_")
        for event in session.events
        if event.kind == EventKind.MESSAGE
    )


def test_zcode_fixture_artifacts_declare_the_shared_store_pair() -> None:
    fixture = load_standalone_fixture(FIXTURE)

    assert [artifact.path.as_posix() for artifact in fixture.provenance.artifacts] == [
        "native/db.sqlite",
        "native/tasks-index.sqlite",
    ]
    assert [artifact.role for artifact in fixture.provenance.artifacts] == [
        "transcript",
        "metadata",
    ]
    with sqlite3.connect(fixture.root / "native/tasks-index.sqlite") as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_zcode_fixture_converts_to_natively_reloaded_zcode(tmp_path: Path) -> None:
    fixture = load_standalone_fixture(FIXTURE)
    source = parse_native_fixture(fixture, tmp_path / "source")
    assert_source_expectations(fixture, source)

    artifact = convert_session(
        source,
        ConversionOptions(
            target_format=TargetFormat.ZCODE,
            session_id=TARGET_UUID,
            cwd=tmp_path,
        ),
    )
    assert artifact.dropped == expected_loss_counters(source, "zcode")
    assert_modality_loss_contract(source, "zcode", artifact.dropped)
    assert_artifact_warning_contract(
        artifact,
        same_format=True,
        expect_unvalidated_source_version=True,
    )

    observation = materialize_and_reparse_target(artifact, tmp_path / "target")
    assert observation.semantics == expected_semantic_signature(
        fixture.expected_signature(), "zcode"
    )
    assert observation.source_format == "zcode"
    assert observation.session_id == artifact.session_id
    assert observation.native_record_count == artifact.native_record_count


def test_zcode_fixture_modalities_are_truthfully_bounded(tmp_path: Path) -> None:
    fixture = load_standalone_fixture(FIXTURE)
    modalities = fixture.provenance.modalities

    for name in ("text", "readable_reasoning", "tool_call", "tool_result"):
        assert modalities[name].fixture_present is True
        assert modalities[name].portable == "preserve"
    for name in (
        "tool_result_image",
        "user_image",
        "document",
        "audio",
        "video",
        "compaction",
    ):
        assert modalities[name].fixture_present is False
        assert modalities[name].attempted is False
    # ZCode tool state stores plain strings, so result images cannot occur.
    assert modalities["tool_result_image"].portable == "unsupported"
    session = parse_native_fixture(fixture, tmp_path / "materialized")
    assert all(event.role != Role.SYSTEM for event in session.events)
