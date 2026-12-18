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
chatledger init --external-root ../shared-ledger
```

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

A chat can be resolved by exact id, unique id prefix, or unique title substring. Ambiguous queries report candidate ids and titles. Review candidates rather than guessing. Omit `--tail` to show the full transcript.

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

See `skills/chatledger/SKILL.md` for the agent workflow. Use `chatledger --help` for the full command list.

## Development

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
ruff check .
mypy chatledger
```

Chatledger stores ordinary local files and does not encrypt them. Writes are atomic per file, not transactional across the full turn. It does not provide model execution, cloud sync, authentication, semantic search, branching, or cross-file transactions.
