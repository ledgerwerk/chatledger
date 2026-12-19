# Chatledger

Chatledger is an agent-driven durable conversation and artifact store. The ambient coding or chat agent produces responses; Chatledger records visible user questions, final answers, optional model provenance, and explicitly requested artifacts. Chatledger does not execute prompts or call a model.

It deliberately does not store hidden reasoning or private chain-of-thought. Chats stay conversational and do not push concepts, plans, or todo lists. Artifacts are created only when the user explicitly requests a durable file or output.

## Install

Install Chatledger in the environment where the agent can run it:

```bash
python -m pip install .
```

The repository includes the workflow skill at `skills/chatledger/SKILL.md`. Skill installation is manual and depends on the agent harness.

## Initialize a project

From the Ledger project where conversations should be stored:

```bash
chatledger init
```

This registers a `data` mount with `storage = "external"` and root `../ledger`. To use another project-relative mount root:

```bash
chatledger init --external-root ../chatledger-data
```

Use a separate git repository named `chatledger-data` as this external root when you want chat data versioned independently. The default remains `../ledger`.
The resolved layout is:

```text
<external-root>/chatledger/<project-uuid>/data/
├── chats/
│   └── chat-<uuid7>/
│       ├── chat.json
│       ├── messages/
│       └── turns/
└── artifacts/
    └── artifact-<uuid7>/
        ├── artifact.json
        └── payload/
```

The project UUID prevents different Ledger projects from sharing the same Chatledger data. `.ledger/chatledger/config.toml` contains only `config_version`. Re-running `init` updates Chatledger's own mount registration and preserves other Ledger registrations. Existing MVP data under `.ledger/chatledger/data` is intentionally left untouched and is not migrated.

## Create and resume chats

Create a chat with a useful topic title:

```bash
chatledger chat new --title "Blind spots in planning"
```

The command prints the chat id. Search titles when resuming:

```bash
chatledger chats --find "blind spot"
chatledger show CHAT_ID --tail 20
chatledger artifacts CHAT_ID
```

`chats --find` casefolds and substring-matches both titles and message bodies. Title matches are listed first, then body-only matches; each group is sorted by most recently updated.

A chat can be resolved by exact id, unique id prefix, or unique title substring. Ambiguous queries report candidate ids and titles. Review candidates rather than guessing. Omit `--tail` to show the full transcript.

## List and view chats

Use `list` for a sorted overview and `chats --find` to search titles and message bodies:

```bash
chatledger list
chatledger list --sort created
chatledger list --sort title --reverse
chatledger view
chatledger view --tail 10
```

`list` sorts by `updated` descending by default. Choose `created`, `updated`, or `title` with `--sort`; `--reverse` flips that order. `view` shows the most recently updated chat using the same transcript format as `show`.

## Project memory

The agent-maintained `MEMORY.md` lives next to the `data` directory, at the parent of the `Data:` path printed by `chatledger init`: `<external-root>/chatledger/<project-uuid>/MEMORY.md`. It contains a rolling `## Project state` summary and a `## Chat entries` section with one dated entry per chat, including the chat id, title, and key outcomes.

At the end of a chat, append its entry and refresh `## Project state` in the same edit, using the visible conversation in context. For an interrupted chat, use `chatledger doctor` and resolve running turns with `chatledger turn fail` or `chatledger turn finish`, then compare `chatledger list` ids with the memory entries. Inspect missing transcripts with `chatledger show CHAT_ID` and add their entries. Transcripts remain the source of truth; no Chatledger CLI command writes `MEMORY.md`.

## Record a turn

Record the visible user message before answering:

```bash
printf '%s' "$QUESTION" | chatledger turn start \
  --chat "$CHAT_ID" --question-stdin --json
```

Keep the returned turn id, then persist the final user-visible answer:

```bash
printf '%s' "$ANSWER" | chatledger turn finish "$TURN_ID" \
  --answer-stdin --model "provider/model" --json
```

`--model` is optional free-form provenance. If the agent cannot produce an answer, record the failure while keeping the question durable:

```bash
chatledger turn fail "$TURN_ID" "brief user-safe reason" --json
```

`turn.json` is the turn commit record, written after the question message. A crash can leave a turn with status `running`. Run `chatledger doctor` to list every running turn with its chat id, question excerpt, and age derived from `created_at`. Doctor does not apply an age threshold or repair turns automatically. Inspect each turn, then use `chatledger turn fail "$TURN_ID" "reason"` or `chatledger turn finish "$TURN_ID"` to resolve it.

## Storage integrity and recovery

Chatledger serializes mutations with a project-scoped interprocess lock on Linux, macOS, and Windows when the data mount is on a local filesystem. Network and synchronized filesystems are unsupported unless separately tested. The lock does not provide cross-file ACID guarantees.

`chatledger doctor` is read-only. It lists running turns and reports orphaned records, malformed records, and artifact or turn-link disagreements with their locations. It does not delete, repair, or silently relink records. Show, export, and search expose only messages referenced by turn records, including the user question for a running turn. Unreferenced messages remain on disk for manual inspection.

Artifact payloads are copied before `artifact.json` is published. Publishing that metadata is the artifact commit point. A failure before publication can leave an orphan payload directory. A failure after publication but before the turn link is updated leaves a committed artifact and a disagreement for doctor to report. Inspect affected files manually; do not infer that a diagnostic authorizes deletion or repair.

Before upgrading, back up the entire data mount. If an upgrade fails, stop all writers, preserve affected data for inspection, restore the pre-upgrade backup, and only then return to the previous version. Changes made after the backup require separate manual assessment. There is no automatic repair command. Inspect running turns, then use `chatledger turn finish` or `chatledger turn fail` as appropriate.

## Artifacts and export

Only create artifacts on explicit user request. Write the file where the user requested, then register it:

```bash
chatledger artifact add ./path/to/output.md \
  --chat "$CHAT_ID" --turn "$TURN_ID" --json
```

Chatledger copies the file into its external data mount and records its SHA-256 digest. It does not replace writing the file to the requested destination.

Export a transcript when requested:

```bash
chatledger export "$CHAT_ID" --output ./transcript.md
```

Markdown export labels running and failed turns, includes each turn's `created_at` and `finished_at`, and includes model provenance for assistant answers. Failed-turn exports include the stored error. This output format change has no compatibility mode.

See `skills/chatledger/SKILL.md` for the agent workflow. Use `chatledger --help` for the full command list.

## Development

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
ruff check .
mypy chatledger
```

Chatledger stores ordinary local files and does not encrypt them. Writes are atomic per file, not transactional across the full turn. It does not provide model execution, cloud sync, authentication, semantic search, branching, or cross-file transactions.
