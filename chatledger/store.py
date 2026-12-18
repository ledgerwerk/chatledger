from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

from ledgercore import (
    load_json_object,
    read_front_matter_document,
    sha256_bytes,
    uuid7,
    write_front_matter_document,
    write_json,
)

from chatledger.config import ChatledgerConfig


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(kind: str) -> str:
    return f"{kind}-{uuid7()}"


@dataclass(slots=True, frozen=True)
class Message:
    id: str
    chat_id: str
    turn_id: str
    role: str
    created_at: str
    body: str
    metadata: dict[str, object]


class ChatStore:
    def __init__(self, config: ChatledgerConfig) -> None:
        self.config = config
        self.data_root = config.data_root
        self.chats_root = self.data_root / "chats"
        self.artifacts_root = self.data_root / "artifacts"
        self.chats_root.mkdir(parents=True, exist_ok=True)
        self.artifacts_root.mkdir(parents=True, exist_ok=True)

    def create_chat(self, *, title: str | None = None) -> dict[str, object]:
        chat_id = new_id("chat")
        timestamp = now_iso()
        payload: dict[str, object] = {
            "schema": "chatledger.chat.v1",
            "id": chat_id,
            "title": title.strip() if title and title.strip() else "New chat",
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        root = self.chat_root(chat_id)
        (root / "messages").mkdir(parents=True, exist_ok=True)
        (root / "turns").mkdir(parents=True, exist_ok=True)
        write_json(root / "chat.json", payload)
        return payload

    def resolve_chat_id(self, value: str) -> str:
        if (self.chats_root / value / "chat.json").is_file():
            return value
        chats = self.list_chats()
        id_matches = [
            str(chat["id"]) for chat in chats if str(chat["id"]).startswith(value)
        ]
        if len(id_matches) == 1:
            return id_matches[0]
        if len(id_matches) > 1:
            raise KeyError(self._ambiguous_chats(value, chats, id_matches))
        if not value:
            raise KeyError("Unknown chat: empty query")
        title_matches = [
            chat for chat in chats if value.casefold() in str(chat.get("title", "")).casefold()
        ]
        if not title_matches:
            raise KeyError(f"Unknown chat: {value}")
        if len(title_matches) > 1:
            candidates = [str(chat["id"]) for chat in title_matches]
            raise KeyError(self._ambiguous_chats(value, chats, candidates))
        return str(title_matches[0]["id"])

    @staticmethod
    def _ambiguous_chats(value: str, chats: list[dict[str, object]], candidates: list[str]) -> str:
        details = [
            f"{chat_id} ({next(str(row.get('title') or '') for row in chats if row['id'] == chat_id)})"
            for chat_id in candidates
        ]
        return f"Ambiguous chat {value!r}; candidates: {', '.join(details)}"

    def resolve_turn(self, value: str) -> tuple[str, dict[str, object]]:
        for chat_dir in self.chats_root.iterdir():
            turns = chat_dir / "turns"
            if not turns.is_dir():
                continue
            exact = turns / f"{value}.json"
            if exact.is_file():
                return chat_dir.name, load_json_object(exact)
            matches = sorted(turns.glob(f"{value}*.json"))
            if len(matches) == 1:
                return chat_dir.name, load_json_object(matches[0])
            if len(matches) > 1:
                raise KeyError(f"Ambiguous turn prefix {value!r}")
        raise KeyError(f"Unknown turn: {value}")

    def chat_root(self, chat_id: str) -> Path:
        return self.chats_root / chat_id

    def get_chat(self, chat_id: str) -> dict[str, object]:
        resolved = self.resolve_chat_id(chat_id)
        return load_json_object(self.chat_root(resolved) / "chat.json")

    def list_chats(
        self, *, find: str | None = None, sort: str = "updated"
    ) -> list[dict[str, object]]:
        rows = [load_json_object(path) for path in self.chats_root.glob("*/chat.json")]
        if find is None:
            if sort == "created":
                return sorted(
                    rows,
                    key=lambda row: str(row.get("created_at") or ""),
                    reverse=True,
                )
            if sort == "title":
                return sorted(
                    rows,
                    key=lambda row: str(row.get("title") or "").casefold(),
                    reverse=True,
                )
            if sort == "updated":
                return sorted(
                    rows,
                    key=lambda row: str(row.get("updated_at") or ""),
                    reverse=True,
                )
            raise ValueError(f"Unsupported chat sort: {sort}")

        query = find.casefold()
        title_matches: list[dict[str, object]] = []
        body_matches: list[dict[str, object]] = []
        for row in rows:
            if query in str(row.get("title", "")).casefold():
                title_matches.append(row)
            elif any(
                query in message.body.casefold()
                for message in self.get_messages(str(row["id"]))
            ):
                body_matches.append(row)
        return sorted(
            title_matches,
            key=lambda row: str(row.get("updated_at") or ""),
            reverse=True,
        ) + sorted(
            body_matches,
            key=lambda row: str(row.get("updated_at") or ""),
            reverse=True,
        )

    def start_turn(self, chat_id: str, question: str) -> dict[str, object]:
        resolved = self.resolve_chat_id(chat_id)
        turn_id = new_id("turn")
        user_message_id = new_id("msg")
        created_at = now_iso()
        self._write_message(
            resolved,
            user_message_id,
            metadata={
                "schema": "chatledger.message.v1",
                "id": user_message_id,
                "chat": resolved,
                "turn": turn_id,
                "role": "user",
                "created_at": created_at,
            },
            body=question,
        )
        turn: dict[str, object] = {
            "schema": "chatledger.turn.v1",
            "id": turn_id,
            "chat": resolved,
            "status": "running",
            "created_at": created_at,
            "finished_at": None,
            "user_message": user_message_id,
            "assistant_message": None,
            "artifacts": [],
        }
        write_json(self._turn_path(resolved, turn_id), turn)
        self._touch_chat(resolved)
        return turn

    def finish_turn(
        self,
        turn_id: str,
        answer: str,
        *,
        model: str | None = None,
    ) -> dict[str, object]:
        chat_id, turn = self.resolve_turn(turn_id)
        assistant_message_id = new_id("msg")
        finished_at = now_iso()
        message_meta: dict[str, object] = {
            "schema": "chatledger.message.v1",
            "id": assistant_message_id,
            "chat": chat_id,
            "turn": str(turn["id"]),
            "role": "assistant",
            "created_at": finished_at,
        }
        self._write_message(chat_id, assistant_message_id, metadata=message_meta, body=answer)
        turn["status"] = "completed"
        turn["finished_at"] = finished_at
        turn["assistant_message"] = assistant_message_id
        if model:
            turn["model"] = model
        write_json(self._turn_path(chat_id, str(turn["id"])), turn)
        self._touch_chat(chat_id, title_from_first_question=True)
        return turn

    def fail_turn(self, turn_id: str, error: str) -> dict[str, object]:
        chat_id, turn = self.resolve_turn(turn_id)
        turn["status"] = "failed"
        turn["finished_at"] = now_iso()
        turn["error"] = error
        write_json(self._turn_path(chat_id, str(turn["id"])), turn)
        self._touch_chat(chat_id, title_from_first_question=True)
        return turn

    def get_messages(self, chat_id: str) -> list[Message]:
        resolved = self.resolve_chat_id(chat_id)
        rows: list[Message] = []
        for path in (self.chat_root(resolved) / "messages").glob("*.md"):
            metadata, body = read_front_matter_document(path)
            rows.append(
                Message(
                    id=str(metadata["id"]),
                    chat_id=str(metadata["chat"]),
                    turn_id=str(metadata["turn"]),
                    role=str(metadata["role"]),
                    created_at=str(metadata["created_at"]),
                    body=body.rstrip("\n"),
                    metadata=metadata,
                )
            )
        return sorted(rows, key=lambda row: (row.created_at, row.id))

    def get_turns(self, chat_id: str) -> list[dict[str, object]]:
        resolved = self.resolve_chat_id(chat_id)
        rows = [
            load_json_object(path)
            for path in (self.chat_root(resolved) / "turns").glob("*.json")
        ]
        return sorted(
            rows, key=lambda row: (str(row.get("created_at") or ""), str(row.get("id") or ""))
        )


    def list_running_turns(self) -> list[dict[str, object]]:
        now = datetime.now(timezone.utc)
        rows: list[dict[str, object]] = []
        for chat_file in self.chats_root.glob("*/chat.json"):
            chat = load_json_object(chat_file)
            chat_id = str(chat["id"])
            questions = {
                message.turn_id: " ".join(message.body.split())
                for message in self.get_messages(chat_id)
                if message.role == "user"
            }
            for turn in self.get_turns(chat_id):
                if turn.get("status") != "running":
                    continue
                created_at = str(turn["created_at"])
                age_seconds = int((now - datetime.fromisoformat(created_at)).total_seconds())
                question = questions.get(str(turn["id"]), "")
                excerpt = question if len(question) <= 80 else question[:77] + "..."
                rows.append(
                    {
                        "id": str(turn["id"]),
                        "chat": chat_id,
                        "created_at": created_at,
                        "age_seconds": age_seconds,
                        "question": excerpt,
                    }
                )
        return sorted(rows, key=lambda row: (str(row["created_at"]), str(row["id"])))

    def add_artifact(
        self,
        source: Path,
        *,
        chat_id: str,
        turn_id: str | None = None,
    ) -> dict[str, object]:
        source = source.resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        resolved_chat = self.resolve_chat_id(chat_id)
        resolved_turn_id: str | None = None
        if turn_id is not None:
            turn_chat, turn = self.resolve_turn(turn_id)
            if turn_chat != resolved_chat:
                raise ValueError("Artifact turn does not belong to the selected chat")
            resolved_turn_id = str(turn["id"])

        artifact_id = new_id("artifact")
        root = self.artifacts_root / artifact_id
        payload_root = root / "payload"
        payload_root.mkdir(parents=True, exist_ok=True)
        destination = payload_root / source.name
        shutil.copy2(source, destination)
        payload: dict[str, object] = {
            "schema": "chatledger.artifact.v1",
            "id": artifact_id,
            "chat": resolved_chat,
            "turn": resolved_turn_id,
            "name": source.name,
            "created_at": now_iso(),
            "sha256": sha256_bytes(destination.read_bytes()),
            "size": destination.stat().st_size,
            "payload": str(destination.relative_to(self.data_root).as_posix()),
        }
        write_json(root / "artifact.json", payload)
        if resolved_turn_id:
            _, turn = self.resolve_turn(resolved_turn_id)
            artifacts = list(cast(list[str], turn.get("artifacts") or []))
            artifacts.append(artifact_id)
            turn["artifacts"] = artifacts
            write_json(self._turn_path(resolved_chat, resolved_turn_id), turn)
        self._touch_chat(resolved_chat)
        return payload

    def list_artifacts(self, chat_id: str) -> list[dict[str, object]]:
        resolved = self.resolve_chat_id(chat_id)
        rows: list[dict[str, object]] = []
        for path in self.artifacts_root.glob("*/artifact.json"):
            payload = load_json_object(path)
            if payload.get("chat") == resolved:
                rows.append(payload)
        return sorted(rows, key=lambda row: str(row.get("created_at") or ""))

    def export_markdown(self, chat_id: str) -> str:
        resolved = self.resolve_chat_id(chat_id)
        chat = self.get_chat(resolved)
        lines = [f"# {chat.get('title') or resolved}", "", f"Chat: `{resolved}`", ""]
        turns = {str(turn["id"]): turn for turn in self.get_turns(resolved)}
        rendered_turns: set[str] = set()
        for message in self.get_messages(resolved):
            turn = turns.get(message.turn_id, {})
            role = "You" if message.role == "user" else "Assistant"
            status = turn.get("status")
            if status == "running":
                status_label = " (running)"
            elif status == "failed":
                status_label = f" (failed: {turn.get('error') or 'failed'})"
            else:
                status_label = ""
            lines.extend([f"## {role}{status_label}", ""])
            if message.turn_id not in rendered_turns:
                turn_metadata = [
                    f"{field}: {turn[field]}"
                    for field in ("created_at", "finished_at")
                    if turn.get(field) is not None
                ]
                if status == "failed" and turn.get("error"):
                    turn_metadata.append(f"error: {turn['error']}")
                if turn_metadata:
                    lines.extend([*turn_metadata, ""])
                rendered_turns.add(message.turn_id)
            model = turn.get("model")
            if message.role == "assistant" and model:
                lines.extend([f"model: {model}", ""])
            lines.extend([message.body, ""])
        artifacts = self.list_artifacts(resolved)
        if artifacts:
            lines.extend(["## Artifacts", ""])
            for artifact in artifacts:
                lines.append(f"- `{artifact['name']}` — `{artifact['id']}`")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def _write_message(
        self,
        chat_id: str,
        message_id: str,
        *,
        metadata: dict[str, object],
        body: str,
    ) -> None:
        path = self.chat_root(chat_id) / "messages" / f"{message_id}.md"
        write_front_matter_document(
            path,
            metadata,
            body,
            body_mode="ensure-single-final-newline",
            key_order=("schema", "id", "chat", "turn", "role", "created_at"),
        )

    def _turn_path(self, chat_id: str, turn_id: str) -> Path:
        return self.chat_root(chat_id) / "turns" / f"{turn_id}.json"

    def _touch_chat(self, chat_id: str, *, title_from_first_question: bool = False) -> None:
        payload = self.get_chat(chat_id)
        payload["updated_at"] = now_iso()
        if title_from_first_question and payload.get("title") == "New chat":
            turns = self.get_turns(chat_id)
            if turns:
                user_message = turns[0].get("user_message")
                if user_message:
                    message_path = (
                        self.chat_root(chat_id)
                        / "messages"
                        / f"{user_message}.md"
                    )
                    _, body = read_front_matter_document(message_path)
                    compact = " ".join(body.split())
                    payload["title"] = compact[:80] + ("…" if len(compact) > 80 else "")
        write_json(self.chat_root(chat_id) / "chat.json", payload)
