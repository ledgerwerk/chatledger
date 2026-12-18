---
name: chatledger
description: "Use Chatledger as the durable record for user-visible conversations and requested artifacts: start chats, record turns, resume by topic, and register artifacts with the chatledger CLI."
---
# Chatledger skill

Use Chatledger as the durable record for user-visible conversations and requested artifacts. The ambient agent is the model and produces every response. Chatledger does not execute prompts or call a model. Do not record hidden reasoning or private chain-of-thought.

Chats stay conversational. Do not push concepts, plans, or todo lists into the conversation. Create artifacts only when the user explicitly requests one.

## Start a chat

Create a titled chat when beginning a new conversation:

```bash
chatledger chat new --title "<short topic>"
```

Keep the printed `chat-...` id. It is the exact identifier to use for turn recording and artifacts. Titles are also accepted as a convenient resume query.

## Record each exchange

Before answering a user message, persist the visible question and retain the returned turn id:

```bash
printf '%s' "$QUESTION" | chatledger turn start \
  --chat "$CHAT_ID" --question-stdin --json
```

After preparing the final user-visible answer, record it:

```bash
printf '%s' "$FINAL_ANSWER" | chatledger turn finish "$TURN_ID" \
  --answer-stdin --model "$MODEL_NAME" --json
```

`--model` is optional. It is a free-form provenance string, such as `provider/model-name`; omit it if the model is unknown or not useful. Do not use harness or provider-specific execution metadata.

If the agent cannot produce an answer after recording the question, keep the question durable and mark the turn failed:

```bash
chatledger turn fail "$TURN_ID" "<brief user-safe reason>" --json
```


`turn.json` is the turn commit record, written after the question message. A crash can leave a turn with status `running`. Run `chatledger doctor` to list every running turn with its chat id, question excerpt, and age derived from `created_at`. Doctor applies no age threshold and makes no automatic repairs. Inspect each turn, then resolve it manually with `chatledger turn fail "$TURN_ID" "reason"` or `chatledger turn finish "$TURN_ID"` when an answer is available.

## Resume by topic

Search by topic:

```bash
chatledger chats --find "<topic words>"
```



Search is a casefolded substring match over both chat titles and message bodies. Title matches are listed first, followed by body-only matches. Chats within each group are ordered by most recently updated.
If several candidates match, show the candidate list to the user or use context to identify the intended chat. Do not guess. Resume with the exact chat id from the list. A unique id prefix or unique title substring can also identify a chat.

Reload recent conversation and registered artifacts before continuing:

```bash
chatledger show "$CHAT_ID" --tail 20
chatledger artifacts "$CHAT_ID"
```

Omit `--tail` to read the full transcript. Use a smaller or larger non-negative count as appropriate. Do not assume an artifact is available until it appears in the artifact list.

## Project memory

Maintain a project-wide `MEMORY.md` as a short, derived summary of durable decisions and outcomes. It is not a transcript or a source of truth. The transcripts remain authoritative, and no Chatledger CLI command reads or writes this file.

Store it next to the Chatledger `data` directory, at the parent of the `Data:` path printed by `chatledger init`: `<external-root>/chatledger/<project-uuid>/MEMORY.md`. For example, if init prints `Data: /path/to/chatledger-data/chatledger/<project-uuid>/data`, write the memory file at `/path/to/chatledger-data/chatledger/<project-uuid>/MEMORY.md`, not inside `data/`.

Use this format:

```markdown
## Project state

A concise rolling summary of the project's current state and durable decisions.

## Chat entries

### YYYY-MM-DD | `chat-...` | Chat title
- Key outcomes: ...
```

At the end of each chat, after recording its final answer with `chatledger turn finish`, use only the visible conversation in context to append one entry with the date, chat id, title, and key outcomes. Refresh `## Project state` in the same edit pass so it reflects the durable state after this chat. Keep existing entries and do not register `MEMORY.md` as an artifact.

To repair memory after an aborted or interrupted chat:

1. Run `chatledger doctor` and inspect each running turn. Resolve it manually with `chatledger turn fail` or `chatledger turn finish` when an answer is available.
2. Compare the chat ids from `chatledger list` with the ids already in `## Chat entries`.
3. For each missing id, inspect its transcript with `chatledger show CHAT_ID`, then append a dated entry with its title and key outcomes. Refresh `## Project state` once after reconciling the missing chats.

Never infer missing outcomes from hidden reasoning. If a chat's outcome is unclear, record only what its transcript supports. The memory file is an agent-maintained protocol, not an automatic feature of the CLI.

## Artifacts

Only create an artifact when the user explicitly asks for a durable file or output. Write it to the location the user requested, then register that existing file:

```bash
chatledger artifact add ./path/to/output.md \
  --chat "$CHAT_ID" --turn "$TURN_ID" --json
```

The command copies the file into Chatledger storage and records its SHA-256 digest. It does not replace writing the requested file at the requested destination.

## Other useful commands

```bash
chatledger chats
chatledger show "$CHAT_ID"
chatledger doctor
chatledger export "$CHAT_ID" --output ./transcript.md
```


Markdown export labels running and failed turns, includes turn `created_at` and `finished_at` timestamps, and records the model provenance for each assistant answer. Failed turns include the stored error. The status-aware output intentionally has no compatibility mode.

Use `chatledger --help` and `chatledger <command> --help` for the current command options. Do not use obsolete `ask`, interactive chat, harness, or model-execution commands.
