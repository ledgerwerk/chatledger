# Chatledger

Chatledger is an agent-driven durable conversation and artifact store. The ambient agent produces responses; Chatledger stores the visible user question, final answer, optional free-form model provenance, and explicitly requested artifacts. It does not execute prompts or call a model. Hidden reasoning is not recorded.

Chats remain conversational and do not push concepts, plans, or todo lists. Artifacts are created only when explicitly requested by the user.

## Quick start

From the Ledger project where data should live:

```console
python -m pip install .
chatledger init
chatledger chat new --title "Architecture discussion"
```

`init` registers an external `data` mount rooted at `../ledger` by default. Use `chatledger init --external-root ../chatledger-data` to store data in another project-relative root, such as a separate git repository named `chatledger-data`. The default remains `../ledger`. Data resolves under `<external-root>/chatledger/<project-uuid>/data/`, scoped by the Ledger project UUID. Chat records and copied artifact payloads are stored there. The project config contains `config_version` only.

## Record and resume

Start each turn before answering, then persist the final answer:

```console
printf '%s' "$QUESTION" | chatledger turn start --chat "$CHAT_ID" --question-stdin --json
printf '%s' "$ANSWER" | chatledger turn finish "$TURN_ID" --answer-stdin --model "provider/model" --json
```

The `--model` provenance string is optional. If an answer cannot be produced, `chatledger turn fail TURN_ID "brief reason"` keeps the user question durable.

Search chat titles and reload recent context before continuing:

```console
chatledger chats --find "architecture"
chatledger show CHAT_ID --tail 20
chatledger artifacts CHAT_ID
```

Chat lookup accepts an exact id, unique id prefix, or unique title substring. Ambiguous queries report candidates so the agent can ask or disambiguate rather than guessing. Omit `--tail` to show the full transcript.

## List and view chats

Use `list` for a sorted overview and `chats --find` to search titles and message bodies:

```console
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

## Artifacts

Only create a file when the user explicitly requests one. Write it to the requested location, then register it with `chatledger artifact add PATH --chat CHAT_ID --turn TURN_ID`. Chatledger copies the file and records its SHA-256 digest.

## Commands

- `chatledger init [--external-root ROOT]`
- `chatledger chat new --title TITLE`
- `chatledger list [--sort created|updated|title] [--reverse]`
- `chatledger view [--tail N]`
- `chatledger chats [--find TEXT]`
- `chatledger show CHAT_ID [--tail N]`
- `chatledger turn start|finish|fail ...`
- `chatledger artifacts CHAT_ID`
- `chatledger artifact add PATH --chat CHAT_ID [--turn TURN_ID]`
- `chatledger export CHAT_ID [--output PATH]`

See `skills/chatledger/SKILL.md` for the agent workflow and `README.md` for development and storage details. Existing MVP data under `.ledger/chatledger/data` is not migrated and remains untouched.
