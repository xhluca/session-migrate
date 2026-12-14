# Native session catalog

The catalog finds and searches native Claude Code, Codex CLI, Pi, Oh My Pi, OpenCode,
GitHub Copilot CLI, Antigravity CLI, Cursor Agent, Mistral Vibe, Muse Code,
Qwen Code, Kimi Code, Grok, Kilo Code, OpenHands, Hermes Agent, MastraCode,
Devin CLI, and ZCode sessions across more than one agent home. Native JSON/JSONL,
per-session stores, or shared databases remain authoritative; OpenCode, Kilo,
Hermes, MastraCode, Devin, and ZCode expose virtual catalog identities. The catalog is a private,
disposable SQLite index and never changes an agent session store.

## What “all sessions” means

An exhaustive refresh means **every recognized native session below every
enabled catalog root**: every expected JSONL or per-session database, including
declared Copilot/Cursor directories with missing native state, plus every
OpenCode `session_v2`/legacy `session` row, Kilo `session` row and every
Hermes/MastraCode/Devin/ZCode shared-database
identity. It does not mean an implicit whole-disk crawl. Agent
homes can have arbitrary names and locations, so discovering all of them still
requires either a known root or an explicit search boundary.

The catalog adds these roots automatically when they exist:

- `~/.claude`, `~/.codex`, `~/.pi/agent`, `~/.omp/agent`, `~/.copilot`,
  `~/.gemini/antigravity-cli`, `~/.vibe`, `~/.qwen`, `~/.kimi-code`, `~/.grok`,
  `~/.openhands/conversations`, `~/.hermes`, `~/.zcode`, MastraCode's platform
  data path,
  Devin's platform data path, Muse's resolved XDG data home, and Cursor's
  resolved config home;
- `$XDG_DATA_HOME/opencode` and `$XDG_DATA_HOME/kilo`, or their
  `~/.local/share` fallbacks when `XDG_DATA_HOME` is unset;
- `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `PI_CODING_AGENT_DIR`, `COPILOT_HOME`,
  `CURSOR_CONFIG_DIR`, `VIBE_HOME`, `QWEN_HOME`, `KIMI_CODE_HOME`, `GROK_HOME`,
  `OPENHANDS_CONVERSATIONS_DIR`, `HERMES_HOME`, `MASTRA_DB_PATH`,
  `MASTRA_APP_DATA_DIR`, `ZCODE_HOME`, and the
  XDG fallbacks used by Cursor and Muse;
  and
- `.claude`, `.codex`, `.pi/agent`, `.omp/agent`, `.copilot`, `.gemini/antigravity-cli`,
  `.cursor`, `.vibe`, `.qwen`, `.kimi-code`, `.grok`, `.openhands/conversations`,
  `.hermes`, `mastracode/mastra.db`, `devin/cli/sessions.db`, or
  `.zcode/cli/db/db.sqlite`
  native homes in the current
  directory or one of its ancestors.

Use the repeatable `--claude-root`, `--codex-root`, `--pi-root`, `--omp-root`,
`--opencode-root`, `--copilot-root`, `--antigravity-root`, `--cursor-root`,
`--vibe-root`, `--muse-root`, `--qwen-root`, `--kimi-root`, `--grok-root`,
`--kilo-root`, `--openhands-root`, `--hermes-root`, `--mastracode-root`,
`--devin-root`, or `--zcode-root`
option for arbitrary custom homes. These roots persist for later refreshes. Use
repeatable `--discover-under DIRECTORY` to find project-local homes below a
specific workspace. Discovery does not follow directory symlinks, stops
descending once it finds a native home, and never searches outside the supplied
directory.

Claude enumeration includes both:

```text
HOME/projects/<encoded-cwd>/<session-uuid>.jsonl
HOME/projects/<encoded-cwd>/<parent-uuid>/subagents/agent-<id>.jsonl
```

Codex enumeration includes every JSONL below both:

```text
HOME/sessions/
HOME/archived_sessions/
```

Pi enumeration includes every v3 JSONL below:

```text
HOME/sessions/
```

OMP enumeration uses the same relative `sessions/` layout but recognizes its
current fixed-width `title` head separately. When `PI_CODING_AGENT_DIR` points
at a custom agent directory, the root is classified from a recognized journal
head and registered exactly once as Pi or OMP. The override should represent
one active agent family, as it does in both native clients. Legacy slotless OMP
needs an explicit `--omp-root` and remains structurally ambiguous with Pi until
deep validation.

Copilot enumeration includes every immediate native session directory, even
when its event log is corrupt, missing, or a refused symlink:

```text
HOME/session-state/<session-uuid>/events.jsonl
```

Antigravity enumeration includes every conversation database and reads bounded
picker titles/parent metadata from `conversation_summaries.db`:

```text
HOME/conversations/<session-uuid>.db
```

Cursor enumeration includes every workspace/chat directory. A missing,
symlinked, or non-regular database is retained with a non-transferable status:

```text
HOME/chats/<md5-absolute-workspace>/<session-uuid>/store.db
```

The Cursor metadata name is searchable. The MD5 workspace key is one-way, so
the original CWD cannot be reconstructed from a catalog row.

Vibe enumeration includes every native two-file session directory:

```text
HOME/logs/session/session_YYYYMMDD_HHMMSS_<short-id>/
├── meta.json
└── messages.jsonl
```

The bounded native title, full UUID, CWD, timestamps, and both-file identity are
indexed; message and tool bodies are not.

Muse enumeration covers date-partitioned durable event streams:

```text
HOME/sessions/YYYY/MM/DD/<session-uuid>/session.jsonl
```

Qwen enumeration covers every project chat graph:

```text
HOME/projects/<encoded-cwd>/chats/<session-uuid>.jsonl
```

Kimi enumeration covers every main-agent wire journal whose sibling native
state document is also present:

```text
HOME/sessions/<workdir-key>/session_<uuid>/
├── state.json
└── agents/main/wire.jsonl
```

Grok enumeration covers paired summary and ACP update streams below its
working-directory buckets:

```text
HOME/sessions/<encoded-cwd>/<session-uuid>/
├── summary.json
└── updates.jsonl
```

OpenHands enumeration covers every UUID conversation directory containing an
event stream:

```text
HOME/<session-uuid>/events/event-<ordinal>-<uuid>.json
```

Hermes, MastraCode, Devin, and ZCode enumerate logical identities inside one
shared database instead of treating that database as one conversation:

```text
$HERMES_HOME/state.db
$MASTRA_DB_PATH                 # or the platform mastracode/mastra.db
$XDG_DATA_HOME/devin/cli/sessions.db
$ZCODE_HOME/cli/db/db.sqlite    # or ~/.zcode/cli/db/db.sqlite
```

Inventory reads only bounded identity metadata: native ID, title, CWD,
timestamps/version, and record count. A selected transfer then parses exactly
that identity. The catalog never stores the conversation rows.

OpenCode enumeration opens `HOME/opencode.db` with SQLite `mode=ro` and
`query_only`, then projects only these columns from `session_v2` and legacy
`session` in one read-only transaction:

```text
id, title, directory, version, time_created, time_updated,
parent_id, time_archived
```

Duplicate IDs use v2 metadata, and a null v2 title appears as an untitled
session. Kilo uses the same bounded read-only inventory strategy against the
legacy `session` table in `HOME/kilo.db`.
Neither scan runs a per-row export or inspects `message`/`part` tables.
This keeps refresh work proportional to the small inventory table, not the
total transcript corpus.

Consequently, archived sessions, duplicate UUIDs, nested sidechains/subagents,
malformed files, and absent Copilot/Cursor native stores remain discoverable.
Complete root Codex paginated rollouts are candidates. Claude sidechains,
Codex `history_base` lineage, and paginated subagent projections are listed as
`unsupported`; listing them does not make them convertible. A paginated root
with missing or non-contiguous ordinals is `corrupt`.

## Quick start

The default database is
`$XDG_STATE_HOME/session-migrate/catalog.sqlite3`, or
`~/.local/state/session-migrate/catalog.sqlite3` when `XDG_STATE_HOME` is unset.
`SESSION_MIGRATE_CATALOG` or the global `--catalog PATH` option overrides it.
The current schema is version 4. Opening a v1, v2, or v3 catalog migrates it
transactionally and preserves configured roots, indexed sessions, labels, and
opaque catalog IDs. Schema v4 removes the closed format constraint, supports
all current roots, and adds source fingerprints for virtual and SQLite-backed
inventory without rewriting any native store.

```console
# Index all existing automatic and previously registered roots.
session-migrate catalog refresh

# Add custom homes immediately and persist them.
session-migrate catalog refresh \
  --claude-root /agent-homes/claude-one \
  --claude-root /agent-homes/claude-two \
  --codex-root /agent-homes/codex \
  --pi-root /agent-homes/pi \
  --omp-root /agent-homes/omp \
  --opencode-root /agent-homes/opencode \
  --copilot-root /agent-homes/copilot \
  --antigravity-root /agent-homes/antigravity \
  --cursor-root /agent-homes/cursor \
  --vibe-root /agent-homes/vibe \
  --muse-root /agent-homes/muse \
  --qwen-root /agent-homes/qwen \
  --kimi-root /agent-homes/kimi \
  --grok-root /agent-homes/grok \
  --kilo-root /agent-homes/kilo \
  --openhands-root /agent-homes/openhands \
  --hermes-root /agent-homes/hermes \
  --mastracode-root /agent-homes/mastracode/mastra.db \
  --devin-root /agent-homes/devin/cli \
  --zcode-root /agent-homes/zcode

# Find project-local homes within an explicit workspace boundary.
session-migrate catalog refresh --discover-under /workspaces

# Search native names/titles and UUIDs. Every keyword must match; order does not matter.
session-migrate catalog search "investigation release"
session-migrate catalog search 12345678 --format codex --json

# Inspect one exact result, then transfer it.
session-migrate catalog show CATALOG_ID --include-paths
session-migrate transfer --catalog-id CATALOG_ID --to TARGET --dry-run

# Or select one unique native title directly from the existing catalog.
session-migrate transfer --title "investigation release" --from claude --to pi
```

`catalog list`, `catalog search`, and `catalog show` expose an opaque
`catalog_id`. It selects one physical JSONL even when several roots contain the
same native UUID. For OpenCode, Kilo, Hermes, MastraCode, Devin, and ZCode it selects
a virtual `(root, native session ID)` reference instead of pretending a SQLite
database is a single transcript. Transfer invokes the official exporter for
OpenCode and Kilo, or the strict selected-session database reader for the other
four. File-based sources
are reopened and authoritatively parsed before conversion; an index status
never bypasses normal conversion validation.

## Commands and filters

```text
session-migrate catalog refresh
    [--claude-root HOME]... [--codex-root HOME]... [--pi-root HOME]...
    [--omp-root HOME]...
    [--opencode-root HOME]... [--copilot-root HOME]...
    [--antigravity-root HOME]... [--cursor-root HOME]...
    [--vibe-root HOME]... [--muse-root HOME]... [--qwen-root HOME]...
    [--kimi-root HOME]... [--grok-root HOME]... [--kilo-root HOME]...
    [--openhands-root HOME]...
    [--hermes-root HOME]... [--mastracode-root PATH]... [--devin-root HOME]...
    [--zcode-root HOME]...
    [--discover-under DIRECTORY]... [--no-auto-roots] [--validate] [--json]

session-migrate catalog roots list [--json]
session-migrate catalog roots add PATH
    --format claude|codex|pi|omp|opencode|copilot|antigravity|cursor|vibe|muse|qwen|kimi|grok|kilo|openhands|hermes|mastracode|devin|zcode [--json]
session-migrate catalog roots remove ROOT_ID

session-migrate catalog list [FILTERS] [--json]
session-migrate catalog search QUERY [FILTERS] [--json]
session-migrate catalog show CATALOG_ID [--include-paths] [--json]
```

List/search filters are repeatable `--status STATUS` and `--kind KIND`, plus
repeatable `--lifecycle project|active|archived`, a source `--format`,
timezone-aware RFC-3339 `--since`/`--until`, `--include-missing`, `--limit`, and
`--offset`.
Search splits the query on whitespace and performs a case-insensitive substring
match for every keyword. Keyword order does not matter, and every keyword must
match at least one indexed field for the same session. Search covers:

- native metadata UUID and a structurally valid filename UUID (the latter keeps
  a malformed or partially written candidate findable);
- Claude `custom-title` and `ai-title` values;
- Codex `thread_name_updated` names and the native SQLite thread `name` and
  `title` fields; and
- Claude sidechain `agentId` and `agent-<id>` filename keys;
- Pi `session_info.name` values and native session IDs;
- OMP fixed-slot/header/`title_change` values and native session IDs;
- OpenCode native IDs and bounded `session_v2.title`/`session.title` values;
- Kilo native IDs and bounded `session.title` values;
- Copilot session IDs, `session.title_changed` values, and bounded picker names
  from `workspace.yaml`;
- Antigravity UUIDs and bounded native summary titles;
- Cursor UUIDs and bounded metadata names; and
- Vibe UUIDs and bounded `meta.json` titles;
- Muse UUIDs;
- Qwen UUIDs and native custom titles; and
- Kimi native/portable UUIDs and bounded `state.json` titles;
- Grok UUIDs and bounded native summary titles; and
- OpenHands UUIDs and their bounded native picker titles;
- Hermes native IDs and bounded session titles;
- MastraCode thread UUIDs and bounded titles; and
- Devin slugs/UUIDs and bounded session titles;
- ZCode native IDs and bounded session titles.

Each stored native label is bounded to 512 Unicode code points. This prevents a
vendor field containing an unexpectedly long prompt-like title from making the
derived database unbounded; search beyond that prefix is intentionally not
supported.

Search does **not** inspect prompts, responses, first-user-message fields,
previews, tool names, arguments, results, images, or arbitrary message content.
Use `--include-paths` to additionally search and print source paths and working
directories. Paths and CWDs are intentionally omitted without that flag.

`catalog roots remove` removes only the root and its catalog rows. It never
deletes a native agent file. Automatic roots are added again by a future
automatic refresh; use `--no-auto-roots` when refreshing only explicitly
registered roots.

## Status model

| Status | Meaning |
| --- | --- |
| `candidate` | Fast structural metadata scan passed; full conversion has not been requested. OpenCode and Kilo rows remain candidates until their one-session official export is parsed. |
| `validated` | The exact stat identity was fully parsed, dry-converted, and target-validated during `refresh --validate`. |
| `unsupported` | The file is a recognized session type intentionally rejected by conversion, such as a Claude sidechain, Codex `history_base` lineage, or a Codex paginated subagent projection. |
| `corrupt` | JSONL, SQLite/protobuf, native structure, or explicit conversion validation failed. |
| `oversized` | The source exceeds the migrator's bounded input limits. |
| `busy` | The source changed while it was being scanned; retry after the native CLI finishes appending. |
| `unreadable` | The candidate could not be read with current permissions. |
| `missing` | It disappeared after a successful scan, or a Copilot/Cursor session directory lacks its native event/database file. |

Malformed or partially written files retain any safe metadata extracted before
the failure, but are never advertised as validated. A root that is unavailable
does not cause all its entries to become `missing`: the previous rows remain and
the root records a failed scan. Missing rows are hidden unless
`--include-missing` is supplied.

Duplicate UUIDs are preserved as separate physical entries and carry
`duplicate: true`. Missing rows do not make a live row a duplicate. Use the
opaque catalog ID to select deliberately instead of asking UUID discovery to
guess.

## Incremental refresh and validation

JSONL refresh compares device, inode, byte size, and nanosecond modification
time. Vibe fingerprints both `meta.json` and `messages.jsonl`; Kimi fingerprints
both `state.json` and `wire.jsonl`; Grok fingerprints `summary.json` and
`updates.jsonl`; and OpenHands fingerprints its bounded event-file inventory.
OpenHands also includes optional bounded `base_state.json` identity because it
contributes workspace/model metadata. Antigravity and Cursor additionally
fingerprint the main database plus WAL/SHM identities so committed live state
invalidates the row. The OpenCode and Kilo refresh paths fingerprint each
indexed metadata field per session,
so a title, parent, archive state, version, CWD, or timestamp change is detected
even if a third-party writer fails to advance `time_updated`. An unchanged
source reuses its structural result. The JSONL scanner checks the source
snapshot again after reading it so an actively changing transcript becomes
`busy`. A successful root scan marks disappeared sources missing. Failed root
scans retain prior state.

Hermes, MastraCode, Devin, and ZCode likewise fingerprint each logical inventory
row,
not the shared database as a monolith. Adding or updating one session does not
force unrelated sessions to lose their incremental status. A disappeared
native ID becomes `missing` only after a successful inventory scan.

The fast default streams every changed JSONL because title records can occur
late in a transcript. It does not materialize message bodies, but an initial
refresh still performs I/O proportional to the total bytes in all configured
session stores. Native Codex SQLite is used only to add `name`, `title`, and
spawn-lineage metadata; it is not trusted as inventory because it can omit
rollout files. OpenCode and Kilo SQLite are authoritative for their respective
inventories because the official CLIs list and export sessions from those
stores. Hermes, MastraCode, Devin, and ZCode databases are authoritative
inventories
for their strict per-ID readers. If a native database is temporarily absent,
locked, has an unsupported
schema, or is
replaced by a symlink, the root scan fails closed and its previous rows remain
intact.

`--validate` is deliberately explicit. For every changed file/database
`candidate`, it runs the same bounded source adapter and target conversion
validation used by the normal migrator. OpenCode and Kilo inventory refresh
never exports every bundle merely to validate it; transfer exports
and validates the selected native ID. A later file change clears a validation
guarantee. Transfer always performs an authoritative load regardless of
catalog status.

## Privacy and recovery

Names, AI-generated titles, UUIDs, timestamps, CWDs, paths, and version fields
can reveal sensitive project information. In particular, a native picker title
can itself be derived from conversation text even though the migrator does not
read a message body to create one. The database is created with mode
`0600` in a mode-`0700` application directory. It is not encrypted or
secret-scanned. Protect backups and terminal/JSON output accordingly.

The catalog stores no first prompt, preview, `first_user_message`, message/tool
body, or credential material by design. Codex/OpenCode metadata and
Antigravity/Cursor session databases are read through read-only queries or
consistent snapshots; no native index is mutated. Removing the catalog file is safe: it
deletes only the derived search index, and the next refresh rebuilds it from
native stores. Do not remove native sessions to repair the catalog.
