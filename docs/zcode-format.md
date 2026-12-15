# ZCode session format

`session-migrate` reads and writes native local ZCode sessions. This adapter
is pinned to ZCode `0.18.4` and the exact SQLite schema that release
initializes. ZCode is Z.ai's OpenCode-derived coding CLI:

- [ZCode repository](https://github.com/zai-org/ZCode)

A new ZCode release is not assumed compatible until its database, task index,
and native gate have been checked and this pin has deliberately changed.

## Native storage and identity

ZCode keeps every local conversation in one shared SQLite database, rather
than one transcript file per conversation:

| Store | Path |
| --- | --- |
| Session database | `~/.zcode/cli/db/db.sqlite` |
| Desktop task index | `~/.zcode/v2/tasks-index.sqlite` |
| Image artifacts | `~/.zcode/cli/artifacts/<session ID>/` |

`ZCODE_HOME` relocates the whole `.zcode` root. A conversation's identity is
therefore the pair `(database path, session.id)`, not a transcript path.
Native IDs are `sess_<uuid>` for root sessions; child tasks mint slugs such as
`sess_subagent_agent_<uuid>`, and any `sess_<safe-slug>` identity is accepted
verbatim. A bare UUID is canonicalized into a `sess_<uuid>` ID. Native resume
is:

```bash
zcode --resume sess_<uuid>
```

The session database is the authoritative history store, but a row only
appears in ZCode's own desktop list when the task index has a matching `tasks`
row whose `provider` is `glm`. Deleted sessions (`time_deleted` set or a
`session_purge` row) are refused.

## Pinned schema

The exact column order of every read table, plus every migration ID and
checksum from `0001` through `0027`, is validated before any read or write:

| Table | Columns |
| --- | --- |
| `session` | `id`, `project_id`, `workspace_id`, `parent_id`, `slug`, `directory`, `path`, `title`, `version`, `share_url`, `summary_additions`, `summary_deletions`, `summary_files`, `summary_diffs`, `revert`, `permission`, `time_created`, `time_updated`, `time_compacting`, `time_archived`, `task_type`, `title_source`, `title_message_id`, `time_title_updated`, `trace_id`, `time_deleted`, `last_outcome`, `owner_project_path` |
| `message` | `id`, `session_id`, `time_created`, `time_updated`, `data`, `sequence` |
| `part` | `id`, `message_id`, `session_id`, `time_created`, `time_updated`, `data`, `sequence` |
| `schema_migration` | `id`, `checksum`, `app_version`, `time_applied` |

Message and part payloads are JSON stored in text columns. Timestamps are
integer epoch milliseconds. The task index is versioned separately
(`tasks_schema_migration`) and historically only gains columns, so installs
verify the columns the official restore plugin writes—`workspace_key`,
`task_id`, `title`, `provider`, `mode`, `model`, `meta_json`,
`searchable_text`, and their siblings—instead of the full table shape.

The reader opens the live WAL-backed store read-only and works from one
consistent SQLite backup snapshot. Supported `task_type` values are
`interactive`, `subagent_child`, `selection_side_chat`, `fork`,
`workflow_child`, `nested_workflow_child`, and `workflow_parent`; only
`interactive` sessions can be written. Subagent and fork lineage is carried as
content-free opaque events, never spliced into the conversation.

Messages and parts are ordered with the official client's exact `ORDER BY`
(numbered rows first, then timestamps and row id). Rows with a NULL
`sequence` — left behind by older ZCode binaries whose inserts did not write
the column — are projected normally, sort last exactly as the official client
displays them, and are each counted as a `zcode_null_sequence_message` or
`zcode_null_sequence_part` note in the migration manifest.

## Portable mapping

Observed native message roles are `user` and `assistant`; other roles fail
closed. Within a message, part payloads map as follows:

| Native ZCode history | Portable projection | ZCode target behavior |
| --- | --- | --- |
| user/assistant `text` part | ordered message | written as native text parts |
| user `file` part with artifact image | user image context | republished into the target's `cli/artifacts` store |
| user `file` part with `text/plain` pasted text | user document context (`name`, `mime`, base64 `data`) | not written into a ZCode bundle; targets with a portable attachment field (currently OpenCode) keep the bytes |
| user `file` part with other media | opaque event (`zcode_nonportable_file`) | omitted and counted |
| assistant `tool` part (`state.status` `completed`/`error`) | linked tool call/result | written into a native tool part with `state` |
| assistant `reasoning` part | private thinking event | omitted on import; another provider's trace cannot be fabricated |
| user message with `compaction` part | compaction event | rewritten as one clearly labeled compaction summary message |
| message with `visibility: "model-only"` | not projected | counted as `zcode_model_only` |
| unknown/step part types | opaque events | counted per part type |
| empty or summary-only messages | opaque events | counted |

Tool times live inside `state.time`; the app-server session reader fails on
parts that carry them elsewhere, so the writer emits nothing else and the
reader accepts no other location. Tool results may contain text only; image or
other structured result blocks are counted as `tool_result:non_text_content`.
User images are bounded to GIF/JPEG/PNG/WebP and 64 MiB, resolved through the
`zcode-artifact://` scheme against the session's artifact directory.

ZCode also stores pasted text as a `file` part whose `url` is an absolute path
inside its own data root (normally `~/.zcode/tmp/paste-attachments`). The reader
resolves that path against the real `.zcode` root rather than the database
snapshot, and reads it only when the resolved path (after following symlinks)
stays inside that root, the target is a regular file, and the file is at most
1 MiB. Every other case—missing file, relative path, path or symlink outside
the root, oversized or unreadable file, or any other media type—keeps the
previous opaque projection, so a hostile path can never break a read. A
resolved paste becomes one user document context block carrying the file's base
name, `text/plain`, and base64 data; the OpenCode writer republishes it as an
inline attachment (`files[]` entry with `name`, `mime`, `data`,
`source: inline` in 2.0 transfers, a named `file` part in 1.17.20 imports),
including on user messages whose text is empty.

The writer requires at least one portable user message. User messages carry
`modelSelection` (`providerId: "glm"` plus the model label, defaulting to
`GLM-5.2`) and an empty legacy `model` object; assistant messages carry the
frozen model/provider fields, `mode: "build"`, zeroed cost/tokens, a `parentID`
chain rooted at the latest user message, and a `stop`/`tool-calls` finish
reason. Message timestamps are made monotonically ordered and adjustments are
counted. The writer does not invent tool output, reasoning, runtime
configuration, or task statuses; every omission and transformation is counted
in the manifest. Same-format routes are portable rewrites into a new
`sess_<uuid>` identity, and reparsing a generated session keeps compaction
semantics stable across repeated rewrites.

## Installation

Serialization produces one bounded `session-migrate.zcode.v1` JSON bundle, not
a copy of the user's shared database. Installation validates the entire bundle
and then touches both stores in a fixed order:

- Both the session database and the task index must already exist. ZCode
  creates and migrates them on first run; this adapter never fabricates the
  other tables of a live store.
- Every predictable collision is refused before the first write: an existing
  session ID, an existing artifact directory, or an uninitialized store.
- The task-index row is upserted with the official restore plugin's conflict
  handling: a user-overridden title is kept, `created_at`/`updated_at` take
  the earlier/later value, unread state is preserved, and `searchable_text`
  is kept when the existing row is newer.
- The session rows are inserted under a strict new-identity guard, then image
  artifacts are published as mode-`0600` files inside a mode-`0700`
  per-session directory.
- A failure after the first write is compensated: newly created artifacts and
  session rows are removed, and the prior task-index row is restored.
- `dry_run=True` performs bundle, schema, path, and collision validation
  without creating or mutating a file or directory.

CI validates an installed store with the official CLI's `storage-migrate`
command, the same database-startup migration check the desktop app runs; it
must accept the writer's database byte-identically and reject a corrupted
migration ledger.

Bounds enforced before materializing portable events: 256 MiB per bundle, a
16 GiB database file, 1,000,000 messages, 4,000,000 parts, 64 MiB per message
or image, a 256 MiB total chain, JSON depth 96, 1,000,000 JSON nodes, and a
20,000-character `searchable_text` prefix. Duplicate JSON keys, NaN/Infinity
constants, non-absolute working directories, mismatched project IDs,
synthesized workspace identities, and identity/timestamp inconsistencies all
fail closed. Symlinked database files are rejected.

## Validation

The default unit suite is credential-free and network-free. It covers bundle
round trips with messages, tools, errors, images, and compaction; installs
into both stores with artifact publication; tool times inside `state.time`;
overwrite and uninitialized-store refusals; non-mutating dry runs; session and
task-index compensation on injected failures, including artifact cleanup;
multiple logical identities in one shared store; per-identity digests that
ignore unrelated shared-store changes; stable portable-rewrite compaction
semantics; model-only drops and legacy frozen-model fields; schema drift and
unknown-identity rejection; deleted sessions; duplicate JSON keys and
structural tampering; artifact ID allowlist rejection of traversal,
drive-qualified, NUL, trailing-dot/space, reserved-device, and case-fold
colliding IDs with the store left untouched; oversize bundle and artifact
limits and JSON-depth rejection on the validation path; bounded-history
limits; reader-side artifact path containment, regular-file checks, and
bounded image reads with opaque fallback; and generated IDs for missing call
IDs with orphan counting.

Run it with:

```bash
uv run pytest tests/test_zcode_format.py
```

## Known limits

- Both stores must pre-exist; a fresh machine needs one native ZCode launch
  before it can receive an import.
- The task index is upserted, not appended: importing over a workspace/task
  pair updates that row under the conflict rules above rather than adding a
  second entry.
- Model-only messages, step/unknown parts, readable reasoning, system runtime
  messages, and tool-result images are dropped and counted in the manifest;
  they never become target conversation history.
- Only `interactive` sessions are written; child/fork/workflow types migrate
  through their parent session.
