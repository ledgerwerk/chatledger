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

`init` registers an external `data` mount rooted at `../ledger` by default. Override the root with `chatledger init --external-root ../shared-ledger`. Data resolves under `<external-root>/chatledger/<project-uuid>/data/`, scoped by the Ledger project UUID. Chat records and copied artifact payloads are stored there. The project config contains `config_version` only.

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

## Artifacts

Only create a file when the user explicitly requests one. Write it to the requested location, then register it with `chatledger artifact add PATH --chat CHAT_ID --turn TURN_ID`. Chatledger copies the file and records its SHA-256 digest.

## Commands

- `chatledger init [--external-root ROOT]`
- `chatledger chat new --title TITLE`
- `chatledger chats [--find TEXT]`
- `chatledger show CHAT_ID [--tail N]`
- `chatledger turn start|finish|fail ...`
- `chatledger artifacts CHAT_ID`
- `chatledger artifact add PATH --chat CHAT_ID [--turn TURN_ID]`
- `chatledger export CHAT_ID [--output PATH]`

See `skills/chatledger/SKILL.md` for the agent workflow and `README.md` for development and storage details. Existing MVP data under `.ledger/chatledger/data` is not migrated and remains untouched.
