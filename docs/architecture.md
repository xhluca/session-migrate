# Architecture

`session-migrate` converts native coding-agent histories without treating a
terminal transcript as an interchange format.

```text
native source
    │ bounded parse + identity checks
    ▼
ordered portable event timeline
    │ target-specific projection + loss accounting
    ▼
validated native target + content-free manifest
```

The source is always authoritative and never modified. A target is a new,
independent conversation.

## Layers

| Layer | Responsibility |
| --- | --- |
| `model.py` | Agent/target enums and neutral `Session`/`Event` types |
| `formats/*.py` | One bounded native reader/writer per agent |
| `inspection.py` | Content-free format detection and structural inventory |
| `discovery.py` | Exact native-ID lookup without trusting mutable indexes |
| `catalog.py` | Private multi-root metadata index and title/ID search |
| `conversion.py` | Dispatch, portable rewrite, validation, manifests, installation |
| `cli.py` | User-facing commands and JSON/error contracts |

The neutral event kinds are message, tool call, tool result, thinking,
compaction, context, and opaque. Roles are user, assistant, system, and tool.
Each event retains source record ordinal/type and, where available, source IDs
and block ordinals. The model is intentionally small: it represents portable
conversation history, not an agent's entire runtime.

## Read paths

### JSON and JSONL sources

Claude, Codex, Pi, OMP, Copilot, Vibe, Muse, Qwen, Kimi, Grok, and OpenHands
messages are bounded
JSON/line streams. Readers cap total
bytes, record bytes, record count, JSON nesting/nodes, and media payloads. They
validate source identity before and after reading so an actively appending,
replaced, or truncated file fails with a retryable error.

- Claude reconstructs the active UUID ancestry selected by `last-prompt`,
  validates compaction back-edges, and excludes inactive branches/meta prompts.
- Codex replays canonical legacy `response_item` history. For a complete root
  paginated rollout it validates contiguous ordinals and takes visible turns
  only from `event_msg.item_completed` TurnItems, never from contextual
  provider messages. External `history_base` and subagent projections remain
  fail-closed.
- Pi follows the v3 `id`/`parentId` active tree and rejects unsupported schema
  versions.
- OMP follows its v3 active tree after validating the fixed 256-byte title
  slot, honors native reset boundaries, and safely resolves hashed image blobs.
- Copilot validates its schema-v1 event envelope, root agent, assets, and tool
  linkage.
- Vibe snapshots `meta.json` and `messages.jsonl` together, validates the
  documented `LLMMessage` shape, and projects readable reasoning, tools,
  images, compaction, and injected-runtime omissions.
- Muse validates its durable metadata, retained markers, and linked
  intent→run→materialization lifecycle before projecting committed events.
- Qwen follows the active UUID/parent chat graph and counts inactive branches.
- Kimi snapshots `state.json` and the main-agent protocol-`1.5` wire journal
  together before projecting context events.
- Grok snapshots `summary.json` and its ACP `updates.jsonl` together, validates
  the encoded workspace/UUID linkage, and projects messages, images, and tools.
- OpenHands coherently snapshots its ordered event files plus optional bounded
  complete SDK base state, validates the event union and action linkage, and
  projects messages, actions/observations, images, and condensations. Its native
  picker title is the bounded first user text.

### OpenCode and Kilo virtual sources

The catalog reads only native session metadata from `opencode.db` or `kilo.db`.
A selected source is exported through the exact pinned official CLI, parsed as
an official bundle, and represented by the virtual path `<format>:<id>`. The
migrator never queries message/part tables or writes either SQLite database.

### SQLite/protobuf sources

Antigravity and Cursor readers make a consistent SQLite backup that includes
committed WAL state. They then validate exact table/index/user-version
contracts and decode protobuf wire structures through independently written,
bounded codecs.

- Antigravity projects user/planner messages and observed generic tool
  steps/results.
- Cursor walks SHA-256-addressed root→turn→user/assistant blobs and projects
  text only. Every unsupported native occurrence becomes a reason-specific
  opaque event so a later target manifest cannot silently claim losslessness.
- Hermes walks active message rows for one selected ID in `state.db`, including
  tools, images, and compressed summaries, while accounting for inactive and
  provider-bound reasoning state.
- MastraCode reads one thread and its format-v2 message parts from `mastra.db`,
  including observational-memory compaction.
- Devin follows only the `main_chain_id` ancestry in `sessions.db`; abandoned
  branches remain outside the migrated conversation.
- ZCode reads one selected `sess_<uuid>` identity from a consistent snapshot of
  its shared `db.sqlite` after validating the pinned table/migration contract.
  ZCode's own desktop list additionally filters on the `v2/tasks-index.sqlite`
  task row, whose `provider` must be `glm`.

## Write paths

Writers consume the same ordered event timeline and return `(native_bytes,
loss_counters)`. No writer reads another source format directly.

| Target | Native artifact |
| --- | --- |
| Claude | UUID-linked project JSONL |
| Codex | Legacy rollout JSONL with canonical response items and UI projection |
| Pi | v3 session JSONL tree |
| Oh My Pi | v3 title-slot session JSONL tree |
| OpenCode | Official JSON import bundle |
| Copilot | Schema-v1 event JSONL plus workspace sidecar |
| Antigravity | Complete trajectory SQLite/protobuf DB plus picker summary on install |
| Cursor | Complete content-addressed SQLite/protobuf DB, text only |
| Vibe | Native `meta.json` plus `messages.jsonl` session directory |
| Muse | Date-partitioned durable session event JSONL |
| Qwen | Project-scoped append-only chat graph JSONL |
| Kimi | Native `state.json` plus main-agent `wire.jsonl` session directory |
| Grok | Workspace-scoped `summary.json` plus ACP `updates.jsonl` |
| Kilo Code | Official JSON import bundle |
| OpenHands | Ordered SDK event JSON files in a conversation directory |
| Hermes Agent | Official exported-session transaction bundle |
| MastraCode | One-thread LibSQL database artifact |
| Devin CLI | Schema-v16 transaction bundle |
| ZCode | Bounded shared-store JSON bundle (`session-migrate.zcode.v1`) |

Every generated artifact is reparsed/validated before publication. Target
required IDs, timestamps, and metadata may be synthesized. Source tool output,
reasoning, or system instructions are never invented. Known transformations
and omissions are counted.

OpenCode IDs and timestamps are made monotonically sortable because its runtime
pages history by `(time_created, id)`. Claude emits a fresh linear parent chain.
Codex emits legacy history rather than synthesizing the more coupled paginated
projection. Cursor groups assistant steps beneath the most recent user turn and
rejects histories with no portable user message.

## Same-format migration

Same-format is not a fast copy. It deliberately runs reader→portable
model→writer, allocates a new target identity, and emits
`same_format_portable_rewrite`. This removes source-only runtime state just as a
cross-format route would. It is useful for moving between homes or normalizing
an older supported transcript, but it is not byte-identical and does not keep
the two sessions synchronized.

## Native installation

Filesystem targets use no-clobber publication. New files are mode `0600`; new
state directories are mode `0700`; existing directory permissions are not
silently changed. The source is never overwritten.

- Claude/Codex/Pi/OMP write one native transcript and one manifest atomically.
- Muse/Qwen write one native transcript and one manifest atomically.
- Grok publishes its paired summary/update files and manifest with rollback guards.
- OpenHands publishes the complete event-file directory and manifest with rollback guards.
- Kimi reserves a native session directory and publishes its state, wire
  journal, and manifest with rollback guards.
- Vibe reserves a short-ID-safe native directory and atomically publishes its
  metadata, message stream, and manifest.
- Copilot reserves the complete session directory and writes events, workspace
  sidecar, and manifest.
- OpenCode and Kilo reserve a private external manifest, invoke only the
  supported OpenCode or pinned Kilo importer, confirm the ID through official read/export
  operations, then finalize the manifest.
- Antigravity and Cursor reserve the manifest, verify the exact pinned binary,
  invoke their clean-room atomic database installers, validate the installed
  session, then finalize the manifest.
- Hermes reserves the manifest and invokes the pinned official
  `SessionDB.import_sessions` transaction. MastraCode and Devin validate and
  merge a single native identity into their shared database transactionally.
- ZCode requires both target databases to already exist, refuses every
  identity collision, upserts the task-index row with the official restore
  plugin's conflict handling, inserts the session rows and artifact files, and
  compensates partial writes to either store on failure.

If failure occurs after an external/native installer succeeds, the error says
that the session may already exist. Blind retry is intentionally avoided.

## Version boundaries

Claude/Codex writers are pinned to the local integration image; Pi, OMP,
Copilot, Antigravity, Cursor, Vibe, Muse, Qwen, Kimi, Grok, Kilo,
OpenHands, Hermes, MastraCode, Devin, and ZCode to exact host
builds/releases. A source declaring a
different version produces `unvalidated_source_version`. A
`--target-cli-version` override changes metadata only for most writers and
produces `unvalidated_target_version`. OpenCode selects between its legacy
and 2.0 public transfer schemas; native import detects the installed CLI,
while convert-only defaults to legacy. Exact release warnings are scoped to
the selected schema. See [OpenCode v2](opencode-v2.md).

Automatic Kilo, Antigravity, Cursor, and Hermes installation is stricter: metadata
overrides cannot bypass exact runtime version checks. OpenCode requires legacy
1.17.20 or its supported 2.0 schema family and rejects artifact/CLI schema
mismatches. Antigravity verifies its
binary digest. Cursor verifies launcher, main bundle, protobuf-bearing chunk,
bundled Node, sizes, SHA-256 values, and reported version.

Cursor remains experimental because only text history has passed the native
loader/TUI/backend-blob gates and a real authenticated assistant checkpoint
followed by a second resume has not been proven.

## Catalog architecture

The catalog is a derived, private SQLite database. It stores roots, scan runs,
session metadata, and bounded labels—never message/tool/media bodies. Native
files/rows remain authoritative.

Enumeration covers:

- Claude main sessions and nested sidechains;
- Codex active and archived rollouts;
- Pi and OMP workspace buckets, classified by their native heads;
- every OpenCode `session_v2`/legacy `session` and Kilo `session` row,
  including parents/archives;
- Copilot session directories, including missing event logs;
- Antigravity conversation DBs;
- Cursor workspace/chat DBs, including missing stores;
- Vibe and Kimi multi-file session directories;
- Muse date-partitioned event streams;
- Qwen project chat graphs;
- Grok workspace session directories;
- OpenHands conversation event directories; and
- every Hermes, MastraCode, Devin, and ZCode logical identity inside its shared
  database.

JSONL rows use stat identity. Vibe and Kimi fingerprint both native files.
Antigravity/Cursor include DB/WAL/SHM fingerprints. Hermes, MastraCode, Devin,
and ZCode use per-session inventory fingerprints so unrelated identities remain
incremental.
OpenCode and Kilo rows use a fingerprint of every indexed metadata field. Unavailable
roots retain prior rows instead of falsely marking everything missing.

Search covers native names/titles and IDs. Paths/CWDs are opt-in. “All sessions”
means all recognized sessions in auto-selected, registered, or explicitly
bounded-discovered roots; arbitrary whole-disk discovery is neither safe nor
honest.

## Manifest semantics

Schema-v2 manifests contain migration/source/target identities, paths, hashes,
versions, structural counts, `dropped_events`, and warning objects. They contain
no message/tool/media bodies. The historical `dropped_events` name includes:

- data that was omitted;
- data that was transformed or grouped; and
- inconsistent records retained with a warning.

Non-empty counters do not necessarily mean a whole event vanished. Operators
should inspect warning keys before resume.

## Data and credential boundary

The project does not read or copy login stores, cookies, API keys, shell state,
pending approvals, processes, MCP connections, memories, or workspace files.
Native validation may use isolated test-only credential copies when a target
technically accepts the same account/provider schema; that is not a migration
feature.

There is no redaction, encryption, or secret scanning. A secret embedded in a
supported message, tool argument/result, or image is copied into the target.
Treat sources, targets, manifests, catalog metadata, and CLI JSON as sensitive
according to their contents.

## Adding a format

A new adapter needs:

1. a sanitized native-shaped fixture;
2. strict bounded parsing and generated-byte validation;
3. explicit loss counters for every unsupported semantic class;
4. conversion, detection, discovery, catalog, and CLI integration;
5. all-routes semantic and loss-accounting tests; and
6. an actual native load/resume oracle at an exact pinned version.

Private-format work must be clean-room and publish only independently observed
descriptions and synthetic generators—not vendor code, binaries, descriptors,
credentials, or real transcripts.
