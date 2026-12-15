# Changelog

All notable changes to `session-migrate` are recorded
here. Native format compatibility is documented separately in
[`docs/format-compatibility.md`](docs/format-compatibility.md).

## Unreleased

- Add ZCode 0.18.4, Z.ai's OpenCode-derived coding CLI, as a readable and
  writable native session format with one shared `~/.zcode/cli/db/db.sqlite`
  store per home (`ZCODE_HOME` relocates it) and a desktop task index at
  `~/.zcode/v2/tasks-index.sqlite`.
- Expand the symmetric matrix from 324 to 361 ordered routes. Preserve ordered
  messages, linked tools/results, supported images, and compaction summaries
  while reporting model-only messages, step parts, private reasoning, and
  tool-result images as counted omissions.
- Discover ZCode sessions by native ID and bounded title through its shared
  database inventory, with `ZCODE_HOME`/default automatic roots, repeatable
  `--zcode-root` registration, project-local discovery, and incremental
  per-identity fingerprints.
- Install each generated `session-migrate.zcode.v1` bundle into the
  already-initialized session database and task index without overwriting any
  existing identity: collisions are refused first, the task row is upserted
  with the official restore plugin's conflict handling, user images are
  published under `cli/artifacts`, and partial writes are compensated.
- Support same-format portable rewrites into new `sess_<uuid>` identities,
  add regression coverage for bundle round trips, collisions, dry runs,
  compensation, schema drift, and bounded-history limits, and prove installed
  stores with the pinned CLI's credential-free `storage-migrate` CI gate.

## 0.13.0 - 2026-11-16

- Support the exact Linux x86_64 Antigravity CLI 1.4.12 build while retaining
  1.1.16 support. Detect the authenticated target version for manifests, emit
  native tool-call linkage for provider replay, and register the imported
  conversation in the current summary database and protobuf discovery cache.
  Test both builds through independent credential-free native CI jobs.

## 0.12.0 - 2026-10-19

- Fix atomic writes on Windows in `write_private_atomic`: skip the Unix-only
  `os.fchmod` call and the directory `fsync` where the platform cannot
  perform them, and make temporary-file cleanup best-effort so a cleanup
  failure cannot mask the original error. On Windows this means file data is
  flushed but directory-entry crash durability is left to the platform, and
  the file inherits the destination directory's ACL rather than receiving a
  POSIX mode-0600 equivalent, so confidentiality depends on that ACL.
- Add version-aware OpenCode 2.0 public session transfer support, retaining the
  legacy 1.17.20 adapter and native no-overwrite/dry-run controls. Preserve
  portable tools, inline media, and completed compaction summaries, and account
  for incomplete tools and provider-private state.
- Discover OpenCode v2 sessions by title and UUID alongside legacy sessions.
  Validate native fields before projection, preserve ordered tool captions and
  images, and report omitted structured-error fields without copying private
  diagnostic response bodies.
- Document contributor eligibility and the core-harness adoption policy.

## 0.11.0 - 2026-09-11

- Read root Codex rollouts written with `history_mode: "paginated"` by using
  canonical completed user and agent turn items while keeping provider
  envelopes out of the portable transcript.
- Reject paginated history bases, subagent projections, mixed or conflicting
  history modes, unknown modes, and non-contiguous ordinals instead of
  guessing at a resumable conversation.
- Add a sanitized real-structure Codex 0.153.4 paginated fixture and regressions
  across all 18 target writers, including checks that synthetic provider
  context cannot leak into migrated sessions.
- Promote the 18-harness native corpus to the default release gate: every
  native source is parsed and checked across all 324 ordered routes, with
  pinned credential-free client continuations and explicit modality evidence.
- Harden corpus capture and sanitization for Claude Code, Codex, Pi, Oh My Pi,
  OpenCode, Copilot, Antigravity, Cursor, Mistral Vibe, Muse, Qwen Code, Kimi
  Code, Grok, Kilo Code, OpenHands, Hermes Agent, MastraCode, and Devin CLI.

## 0.10.0 - 2026-08-31

- Add Hermes Agent 0.20.6, MastraCode 0.37.1, and Devin CLI 3000.6.7 as
  readable, writable, discoverable, inspectable, and title-searchable native
  session formats.
- Index every logical session inside each agent's shared SQLite/LibSQL store
  without storing transcript bodies, and support explicit roots, automatic
  environment roots, bounded project discovery, incremental refresh, and
  missing-session detection.
- Expand the symmetric matrix from 225 to 324 ordered routes. Preserve ordered
  messages, linked tools/results, supported images, and marked compaction while
  reporting format-specific transformations and private/runtime omissions.
- Prove Hermes and MastraCode imports through exact pinned native loopback
  continuations, including resumed model-visible history and appended turns.
  Prove Devin imports through its exact pinned binary's native inventory and
  resume/login boundary; an authenticated Devin model continuation remains an
  explicit opt-in gap because no Devin credential was available.
- Add malformed-data, collision, dry-run, multiple-session, active-branch,
  two-generation compaction, catalog/search, CLI-wiring, and full 18×18 route
  regression tests.

## 0.9.0 - 2026-08-26

- Add Grok 1.0.5, Kilo Code 7.5.0, and OpenHands 1.16.0 as readable,
  writable, discoverable, inspectable, searchable native session formats.
- Expand the symmetric matrix from 144 to 225 ordered routes, including
  same-format portable rewrites for all three formats.
- Preserve ordered text, linked tools/results, and supported images; preserve
  OpenHands condensations and flatten Grok summaries with explicit loss
  accounting. Keep private thinking and native runtime state out of migrated
  history.
- Prove all three generated sessions through their exact pinned Linux x64
  binaries and a credential-free loopback model: each runtime loaded imported
  context, continued the session, and retained the imported native prefix.
- Use only Kilo's official import/export commands and run import from the target
  workspace to preserve its CWD. Work around Kilo 7.5.0's broken JSON list path
  with a body-discarding official per-ID export collision probe.
- Add a website-hosted 15-agent logo grid to the README and landing page; no
  third-party agent logo assets are added to the MIT Python repository.

- Add Oh My Pi (OMP) 18.0.5 as a readable, writable, discoverable,
  inspectable, searchable native session format, including title-based lookup
  and same-format portable rewrites.
- Preserve OMP's active v3 history, linked tools/results, supported images,
  and compaction while honoring reset boundaries and reporting private/runtime
  entries, inactive branches, and pre-reset history.
- Expand the symmetric matrix from 121 to 144 ordered routes and add an exact
  OMP 18.0.5 binary gate that loads imported history, exposes it to a loopback
  model request, appends a native turn, and updates the native session title.

## 0.8.0 - 2026-08-25

- Add Muse Code 0.2.1, Qwen Code 0.22.1, and Kimi Code 0.38.0 as readable,
  writable, discoverable, inspectable, searchable native session formats.
- Expand the symmetric migration matrix from 64 to 121 ordered routes,
  including same-format portable rewrites for all three new harnesses.
- Preserve ordered text and linked tools/results across the new adapters;
  support Qwen/Kimi images and Kimi compaction summaries while reporting every
  unsupported private-thinking, runtime, media, and metadata class.
- Prove all three imports with opt-in real OpenRouter continuations against
  their exact native binaries: each target preserved the imported byte prefix,
  appended a turn, reparsed, and recalled `README.md` from imported tool
  history. Keep the default test suite credential-free and network-free.
- Add native title/UUID catalog indexing, project-aware Qwen/Kimi lookup,
  private multi-file Kimi installation, strict Muse turn-lifecycle linkage,
  and a versioned format/release test guide.

- Rename the release-demo session to the shell-friendly
  `fix-timeline-merging` slug and regenerate both native handoff videos with
  larger terminal panes and typography, deterministic frame synchronization,
  matching shared-history highlights, right-pane wrapping, and no embedded
  playback-control bar. Replace the synthetic context-window card with Claude
  Code's native red `You've hit your limit · resets …` presentation.

## 0.7.1 - 2026-08-21

- Allow `transfer --title` to select one unique native title/name from the
  existing catalog, with exact-title preference and fail-closed ambiguity.
- Make the landing-page migration terminal a one-shot, replayable animation,
  use a meaningful session title throughout, and hold completed transfers for
  three seconds before revealing the resumed native target.

## 0.7.0 - 2026-08-21

- Add first-class Mistral Vibe 2.24.3 source, target, native install, discovery,
  inspection, catalog, title search, and same-format portable-rewrite support.
- Preserve Vibe text, linked tools/results, supported images, compaction, and
  Vibe's explicit readable reasoning on same-format rewrites, while counting
  injected runtime state and provider-bound reasoning payloads.
- Match Vibe's exact append-boundary fingerprint and prove an imported session
  through the real credential-free `vibe --resume` path with an unchanged byte
  prefix, model-visible migrated history, and a persisted continuation.
- Expand the ordered source/target unit matrix from 49 to 64 routes and add a
  sanitized two-file Vibe fixture plus malformed/collision/catalog regressions.

- Replace transcript-shaped comparison art with browser-rendered native casts
  captured inside the real Claude Code, Pi 0.80.6, and Codex 0.144.4 TUIs.
- Record real-time Claude → Pi and Claude → Codex native trajectories that type
  in Claude, review the migrated history, and continue inside the target; add a
  target toggle to the live website animation and seekable terminal comparison.
- Present portable and intentionally omitted session data as a concise README
  table instead of an unqualified feature list.
- Match every case-insensitive catalog keyword in any order across bounded
  native title/name and ID metadata, with practical discovery examples.
- Add a thread-handoff logo and use one SVG mark across the README, favicon,
  navigation, footer, and landing-page hero.

## 0.6.2 - 2026-08-20

- Replace the long coding-agent handoff with one sentence that delegates the
  detailed procedure to the canonical public `llms.txt`.
- Require the released PyPI CLI, private catalog-output handling, a strict
  structural-field allowlist, and fail-closed behavior instead of manually
  reproducing a native session format.
- Re-run the exact short prompt in isolated Claude Code and Codex sandboxes;
  both produced one CLI-generated native target and manifest, preserved source
  hashes, media, and tool linkage, and exposed no synthetic session body/title.
- Serve `llms.txt` directly from the GitHub Pages site and verify the live copy
  control and public procedure in a browser.

## 0.6.1 - 2026-08-20

- Add a copy-paste, plain-language instruction that delegates discovery,
  dry-run review, migration, and native resume to a coding agent.
- Gate the instruction in isolated Claude Code and Codex sandboxes with
  synthetic native sessions, fixed dry-run/apply UUIDs, source-hash checks, and
  independent target reparsing.
- Add the tested instruction and one-click copy control to the public landing
  page and PyPI README.

## 0.6.0 - 2026-08-20

- Promote OpenCode 1.17.20 and GitHub Copilot CLI 1.0.70 to readable sources,
  and support portable same-format rewrites for every format.
- Add clean-room Antigravity CLI 1.1.16 source, target, catalog, and native
  install support, including linked generic tool trajectories.
- Add experimental text-only Cursor Agent support pinned to
  `2026.03.20-44cb435`, with strict four-artifact binary verification, native
  SQLite/protobuf validation, catalog discovery, and counted omissions.
- Expand the searchable catalog to OpenCode, Copilot, Antigravity, and Cursor,
  including native titles, archives/children where available, SQLite WAL
  fingerprints, and exact catalog-ID transfer.
- Cover all 49 source/target routes and add pinned native/TUI validation for
  Pi, OpenCode, Copilot, Antigravity, and Cursor.
- Publish the independently observed, synthetic-only
  [Antigravity](https://github.com/xhluca/antigravity-session-interoperability)
  and [Cursor](https://github.com/xhluca/cursor-session-interoperability)
  storage notes and fixture generators.
- Rebuild the public demo around an explicit native Claude before-state,
  real-speed conversion/inspection commands, and an equivalent native Codex
  after-state; accelerate only conversation playback to 2.5×.
- Add collapsed, directly comparable before/after terminal screenshots beneath
  the landing-page video.

## 0.5.2 - 2026-08-20

- Move the canonical project website to the anonymous public GitHub Pages
  address at `https://session-migrate.github.io/`.
- Publish the landing page source in the public
  `session-migrate/session-migrate.github.io` repository and update package,
  repository, README, social-card, robots, and sitemap metadata.

## 0.5.1 - 2026-08-20

- Publish `session-migrate` to PyPI with MIT licensing, complete package
  metadata, and verified `uv tool install` and `pipx` entry points.
- Replace the research-heavy README with a concise open-source overview,
  animated real-CLI demo, practical examples, and a compact compatibility map.
- Add a standalone one-line shell installer with isolated-venv fallback and
  no-clobber handling for pre-existing command files.
- Add and deploy a responsive landing page with an animated migration pipeline,
  real trajectory video, social card, copyable installs, and native-target
  matrix.

## 0.5.0 - 2026-08-19

- Rename the project, Python distribution, import package, executable, state
  directory, environment variables, generated metadata, and documentation to
  `session-migrate`; add the collision-checked `smigrate` executable alias.
- Make the rename intentionally breaking: no legacy executable, import,
  manifest path, state lookup, or compatibility shim remains. Manifests now
  use schema version 2 and the `migration_version` key.
- Prepare the repository for public access with a complete current-tree and
  reachable-history credential/content audit.
- Document how Pi 0.80.6 separates thinking-level configuration, visible
  reasoning summaries, and opaque same-provider replay signatures, with
  synthetic transformation and real-store offline-RPC evidence. The migrator
  continues to count rather than transfer private reasoning.

## 0.4.0 - 2026-08-18

- Promote Pi 0.80.6 v3 to a first-class detectable source with active-tree
  parsing, UUID/CWD discovery, direct transfer, catalog indexing/search, and
  exact conversion into Claude, Codex, OpenCode, and Copilot.
- Generalize the bounded real-session matrix to Claude, Codex, and Pi sources
  and every different supported target; preserve same-format rejection and the
  Antigravity/Cursor fail-closed capability boundary.
- Add real-source pinned native Claude/Codex resume oracles, generalized Pi and
  OpenCode native checks, and Codex/Pi-to-Copilot cold-resume/provider replay.
- Add a disposable actual Pi TUI trajectory that translates existing Codex
  OAuth only inside a private temporary home, completes two live turns, checks
  context recall and append-only persistence, and removes copied credentials.
- Fix Unicode JSON line-separator handling, bounded exhaustive-audit memory,
  OpenCode tool-result association accounting, Copilot source-text grouping,
  Copilot excess-result native linkage, and silent Pi nested tool-result and
  parent-lineage omissions.

## 0.3.0 - 2026-08-18

- Add GitHub Copilot CLI 1.0.70 conversion/import using its public local event
  schema, content-addressed images, exact UUID resume, and derived-index rebuild.
- Keep Antigravity CLI 1.1.14 explicitly fail closed after proving that its
  public CLI/SDK has no arbitrary transcript import despite successful actual
  two-turn TUI/runtime checks.
- Add exhaustive 102-session Copilot conversion/reparse/loss validation,
  10-session native cold-resume/provider-replay validation, and actual
  two-turn loopback plus authenticated Copilot TUI checks.
- Document the credential boundary: use target-supported login or BYOK only;
  never copy or reinterpret Codex OAuth as GitHub/Google/OpenAI credentials.

## 0.2.0 - 2026-08-18

- Add a private, incremental, multi-root Claude/Codex session catalog with
  metadata-only title/name and UUID search.
- Inventory Claude nested sidechains, Codex active/archive rollouts,
  duplicates, missing/corrupt files, and known unsupported history modes
  without misrepresenting them as convertible.
- Add bounded project-local root discovery, persistent explicit roots, and
  exact `transfer --catalog-id` selection.
- Add native Pi 0.80.6 conversion/import and OpenCode 1.17.20 public-bundle
  conversion plus official-CLI import. Keep Cursor import explicitly
  unsupported until it exposes a supported import contract.
- Add a separate target-format model and explicit `transfer --to`, while
  preserving legacy Claude-to-Codex and Codex-to-Claude defaults.
- Harden portable image validation, OpenCode native ID/time ordering,
  empty-history rejection, target collision handling, private temporary files,
  and content-free post-import manifests.
- Pass exhaustive 102-session Claude-to-Pi and Claude-to-OpenCode semantic and
  loss-accounting validation, 20-session actual-content review per target, and
  isolated native smoke tests on 10 real conversions per target.

## 0.1.2 - 2026-08-18

- Added complete CLI, troubleshooting, and development/release documentation.
- Clarified sensitive-data handling, manifest semantics, evidence provenance,
  Docker reproducibility, and the v0.1.x support boundary.
- Count non-object and malformed known image/reference blocks in structured
  tool results instead of silently skipping them, in both conversion
  directions.
- Expand quoted `~` consistently in CLI paths and report the actual converted
  output/manifest locations.
- Passed 58 tests, the official two-way pinned native-resume probe, package
  builds, isolated-wheel installation, and a focused 56,758-rollout structured
  output audit.

## 0.1.1 - 2026-08-18

- Completed exhaustive supported-corpus semantic validation and a 60-session
  content-level manual audit.
- Added retained-record warnings for orphan and duplicate tool linkage.
- Added duplicate-call/result regression coverage in both directions.
- Published the sanitized thorough-validation report and pinned native-resume
  evidence.

## 0.1.0 - 2026-08-18

- Released the bidirectional Claude Code/Codex CLI conversion baseline.
- Added `inspect`, `convert`, `import`, and UUID-based `transfer` workflows.
- Added bounded parsing, content-free manifests, atomic no-clobber private
  writes, changing-source detection, and direct native discovery.
- Validated explicit native resume against Claude Code 2.1.209 and Codex CLI
  0.144.4 in the pinned Docker image.
