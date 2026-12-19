from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TypeVar, cast

from filelock import FileLock
from ledgercore import (
    load_json_object,
    read_front_matter_document,
    sha256_bytes,
    uuid7,
    write_front_matter_document,
    write_json,
)

from chatledger.config import ChatledgerConfig

_ID_SUFFIX = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
R = TypeVar("R")


def _project_locked(method: Callable[..., R]) -> Callable[..., R]:
    @wraps(method)
    def wrapper(self: ChatStore, *args: object, **kwargs: object) -> R:
        with self._project_lock():
            return method(self, *args, **kwargs)

    return wrapper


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


@dataclass(slots=True)
class _IntegrityScan:
    diagnostics: list[str] = dataclass_field(default_factory=list)
    chat_ids: set[str] = dataclass_field(default_factory=set)
    turns: dict[str, tuple[str, dict[str, object], Path]] = dataclass_field(
        default_factory=dict
    )
    message_references: dict[str, list[tuple[str, str, str, Path]]] = dataclass_field(
        default_factory=dict
    )
    messages: dict[str, tuple[str, str, str, Path]] = dataclass_field(
        default_factory=dict
    )
    artifact_references: dict[str, list[tuple[str, str, Path]]] = dataclass_field(
        default_factory=dict
    )
    artifacts: dict[str, tuple[dict[str, object], Path]] = dataclass_field(
        default_factory=dict
    )


class ChatStore:
    def __init__(self, config: ChatledgerConfig) -> None:
        self.config = config
        self.data_root = config.data_root.resolve()
        self.chats_root = self.data_root / "chats"
        self.artifacts_root = self.data_root / "artifacts"
        self.data_root.mkdir(parents=True, exist_ok=True)
        self._make_managed_directory(self.chats_root)
        self._make_managed_directory(self.artifacts_root)

    def _project_lock(self) -> FileLock:
        lock_path = self._managed_path(self.data_root / ".chatledger.lock")
        return FileLock(lock_path)

    @staticmethod
    def _validate_id(value: object, kind: str) -> str:
        if not isinstance(value, str) or not re.fullmatch(
            rf"{re.escape(kind)}-{_ID_SUFFIX}", value
        ):
            raise ValueError(f"Invalid {kind} ID: {value!r}")
        return value

    @staticmethod
    def _validate_lookup(value: str, kind: str) -> None:
        if (
            Path(value).is_absolute()
            or PureWindowsPath(value).is_absolute()
            or "/" in value
            or "\\" in value
        ):
            raise ValueError(f"Unsafe {kind} lookup: {value!r}")

    def _managed_path(self, path: Path) -> Path:
        if self.data_root.is_symlink():
            raise ValueError(f"Managed data root is a symlink: {self.data_root}")
        try:
            relative = path.relative_to(self.data_root)
        except ValueError as exc:
            raise ValueError(f"Path is outside the managed data root: {path}") from exc
        if any(part in {".", ".."} for part in relative.parts):
            raise ValueError(f"Unsafe managed path: {path}")
        current = self.data_root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError(f"Managed path contains a symlink: {current}")
        return path

    def _make_managed_directory(self, path: Path) -> None:
        self._managed_path(path)
        path.mkdir(parents=True, exist_ok=True)
        self._managed_path(path)
        if not path.is_dir():
            raise ValueError(f"Managed directory is not a directory: {path}")

    def _read_chat_record(self, chat_id: str) -> dict[str, object]:
        chat_id = self._validate_id(chat_id, "chat")
        root = self.chat_root(chat_id)
        if not root.is_dir():
            raise KeyError(f"Unknown chat: {chat_id}")
        path = self._managed_path(root / "chat.json")
        if not path.is_file():
            raise KeyError(f"Unknown chat: {chat_id}")
        payload = load_json_object(path)
        stored_id = self._validate_id(payload.get("id"), "chat")
        if stored_id != chat_id:
            raise ValueError(f"Chat record ID does not match its directory: {path}")
        return payload

    def _chat_records(self) -> list[dict[str, object]]:
        self._managed_path(self.chats_root)
        rows: list[dict[str, object]] = []
        for path in sorted(self.chats_root.iterdir()):
            self._managed_path(path)
            if not path.is_dir():
                continue
            record_path = self._managed_path(path / "chat.json")
            if not record_path.is_file():
                continue
            rows.append(self._read_chat_record(path.name))
        return rows

    def _read_turn_records(self, chat_id: str) -> list[dict[str, object]]:
        chat_id = self._validate_id(chat_id, "chat")
        turns_root = self._managed_path(self.chat_root(chat_id) / "turns")
        if not turns_root.exists():
            return []
        if not turns_root.is_dir():
            raise ValueError(f"Turns path is not a directory: {turns_root}")
        rows: list[dict[str, object]] = []
        for path in sorted(turns_root.iterdir()):
            self._managed_path(path)
            if path.suffix != ".json" or not path.is_file():
                continue
            turn_id = self._validate_id(path.stem, "turn")
            payload = load_json_object(path)
            if self._validate_id(payload.get("id"), "turn") != turn_id:
                raise ValueError(f"Turn record ID does not match its filename: {path}")
            owner = self._validate_id(payload.get("chat"), "chat")
            if owner != chat_id:
                raise ValueError(f"Turn record belongs to a different chat: {path}")
            rows.append(payload)
        return rows

    def _artifact_payload_path(self, payload: dict[str, object]) -> Path:
        artifact_id = self._validate_id(payload.get("id"), "artifact")
        name = payload.get("name")
        raw_path = payload.get("payload")
        if (
            not isinstance(name, str)
            or not name
            or "/" in name
            or "\\" in name
            or ":" in name
            or not isinstance(raw_path, str)
            or "\\" in raw_path
        ):
            raise ValueError(f"Invalid artifact payload reference: {payload!r}")
        relative = PurePosixPath(raw_path)
        if relative.is_absolute() or any(
            part in {"", ".", ".."} for part in raw_path.split("/")
        ):
            raise ValueError(f"Invalid artifact payload path: {raw_path!r}")
        expected = PurePosixPath("artifacts") / artifact_id / "payload" / name
        if relative != expected:
            raise ValueError(
                f"Artifact payload path does not match its record: {raw_path!r}"
            )
        return self._managed_path(self.data_root.joinpath(*relative.parts))

    def _artifact_records(self) -> list[dict[str, object]]:
        self._managed_path(self.artifacts_root)
        rows: list[dict[str, object]] = []
        for directory in sorted(self.artifacts_root.iterdir()):
            self._managed_path(directory)
            if not directory.is_dir():
                continue
            record_path = self._managed_path(directory / "artifact.json")
            if not record_path.is_file():
                continue
            artifact_id = self._validate_id(directory.name, "artifact")
            payload = load_json_object(record_path)
            if self._validate_id(payload.get("id"), "artifact") != artifact_id:
                raise ValueError(
                    f"Artifact record ID does not match its directory: {record_path}"
                )
            self._validate_id(payload.get("chat"), "chat")
            self._artifact_payload_path(payload)
            rows.append(payload)
        return rows

    @_project_locked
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
        self._make_managed_directory(root)
        self._make_managed_directory(root / "messages")
        self._make_managed_directory(root / "turns")
        write_json(self._managed_path(root / "chat.json"), payload)
        return payload

    def resolve_chat_id(self, value: str) -> str:
        self._validate_lookup(value, "chat")
        if not value:
            raise KeyError("Unknown chat: empty query")
        chats = self._chat_records()
        id_prefix = (
            value.startswith("chat-")
            and re.fullmatch(r"chat-[0-9a-f-]+", value) is not None
        )
        if id_prefix:
            id_matches = [
                str(chat["id"]) for chat in chats if str(chat["id"]).startswith(value)
            ]
            if len(id_matches) == 1:
                return id_matches[0]
            if len(id_matches) > 1:
                raise KeyError(self._ambiguous_chats(value, chats, id_matches))
        exact_titles = [
            chat
            for chat in chats
            if str(chat.get("title", "")).casefold() == value.casefold()
        ]
        if len(exact_titles) == 1:
            return str(exact_titles[0]["id"])
        if len(exact_titles) > 1:
            candidates = [str(chat["id"]) for chat in exact_titles]
            raise KeyError(self._ambiguous_chats(value, chats, candidates))
        title_matches = [
            chat
            for chat in chats
            if value.casefold() in str(chat.get("title", "")).casefold()
        ]
        if not title_matches:
            raise KeyError(f"Unknown chat: {value}")
        if len(title_matches) > 1:
            candidates = [str(chat["id"]) for chat in title_matches]
            raise KeyError(self._ambiguous_chats(value, chats, candidates))
        return str(title_matches[0]["id"])

    @staticmethod
    def _ambiguous_chats(
        value: str, chats: list[dict[str, object]], candidates: list[str]
    ) -> str:
        details = [
            f"{chat_id} ({title})"
            for chat_id in candidates
            for title in [
                next(
                    str(row.get("title") or "") for row in chats if row["id"] == chat_id
                )
            ]
        ]
        return f"Ambiguous chat {value!r}; candidates: {', '.join(details)}"

    def resolve_turn(self, value: str) -> tuple[str, dict[str, object]]:
        self._validate_lookup(value, "turn")
        if (
            not value.startswith("turn-")
            or re.fullmatch(r"turn-[0-9a-f-]+", value) is None
        ):
            raise KeyError(f"Unknown turn: {value}")
        matches = [
            (str(chat["id"]), turn)
            for chat in self._chat_records()
            for turn in self._read_turn_records(str(chat["id"]))
            if str(turn["id"]).startswith(value)
        ]
        if len(matches) > 1:
            raise KeyError(f"Ambiguous turn prefix {value!r}")
        if not matches:
            raise KeyError(f"Unknown turn: {value}")
        return matches[0]

    def chat_root(self, chat_id: str) -> Path:
        chat_id = self._validate_id(chat_id, "chat")
        return self._managed_path(self.chats_root / chat_id)

    def get_chat(self, chat_id: str) -> dict[str, object]:
        resolved = self.resolve_chat_id(chat_id)
        return self._read_chat_record(resolved)

    def list_chats(
        self, *, find: str | None = None, sort: str = "updated"
    ) -> list[dict[str, object]]:
        rows = self._chat_records()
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

    @_project_locked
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

    @_project_locked
    def finish_turn(
        self,
        turn_id: str,
        answer: str,
        *,
        model: str | None = None,
    ) -> dict[str, object]:
        chat_id, turn = self.resolve_turn(turn_id)
        if turn.get("status") == "completed":
            assistant_message_id = self._validate_id(
                turn.get("assistant_message"), "msg"
            )
            saved_answer = next(
                (
                    message
                    for message in self.get_messages(chat_id)
                    if message.id == assistant_message_id
                ),
                None,
            )
            if (
                saved_answer is None
                or saved_answer.role != "assistant"
                or saved_answer.turn_id != str(turn["id"])
            ):
                raise ValueError(f"Cannot verify completed turn retry: {turn_id}")
            if saved_answer.body != answer or turn.get("model") != model:
                raise ValueError(
                    "Finish retry does not match the recorded answer and model"
                )
            return turn
        if turn.get("status") != "running":
            raise ValueError(
                f"Cannot finish turn in status {turn.get('status')!r}: {turn_id}"
            )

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
        self._write_message(
            chat_id, assistant_message_id, metadata=message_meta, body=answer
        )
        turn["status"] = "completed"
        turn["finished_at"] = finished_at
        turn["assistant_message"] = assistant_message_id
        if model is not None:
            turn["model"] = model
        write_json(self._turn_path(chat_id, str(turn["id"])), turn)
        self._touch_chat(chat_id, title_from_first_question=True)
        return turn

    @_project_locked
    def fail_turn(self, turn_id: str, error: str) -> dict[str, object]:
        chat_id, turn = self.resolve_turn(turn_id)
        if turn.get("status") == "failed":
            saved_error = turn.get("error")
            if not isinstance(saved_error, str):
                raise ValueError(f"Cannot verify failed turn retry: {turn_id}")
            if saved_error != error:
                raise ValueError("Fail retry does not match the recorded error")
            return turn
        if turn.get("status") != "running":
            raise ValueError(
                f"Cannot fail turn in status {turn.get('status')!r}: {turn_id}"
            )

        turn["status"] = "failed"
        turn["finished_at"] = now_iso()
        turn["error"] = error
        write_json(self._turn_path(chat_id, str(turn["id"])), turn)
        self._touch_chat(chat_id, title_from_first_question=True)
        return turn

    def get_messages(self, chat_id: str) -> list[Message]:
        resolved = self.resolve_chat_id(chat_id)
        committed_refs: dict[str, tuple[str, str]] = {}
        for turn in self._read_turn_records(resolved):
            if turn.get("status") not in ("running", "completed", "failed"):
                continue
            turn_id = str(turn["id"])
            for field, role in (
                ("user_message", "user"),
                ("assistant_message", "assistant"),
            ):
                raw_message_id = turn.get(field)
                if raw_message_id is None:
                    continue
                message_id = self._validate_id(raw_message_id, "msg")
                if message_id in committed_refs:
                    raise ValueError(
                        f"Message is referenced by multiple turns: {message_id}"
                    )
                committed_refs[message_id] = (turn_id, role)

        messages_root = self._managed_path(self.chat_root(resolved) / "messages")
        if not messages_root.exists():
            return []
        if not messages_root.is_dir():
            raise ValueError(f"Messages path is not a directory: {messages_root}")
        rows: list[Message] = []
        for path in sorted(messages_root.iterdir()):
            self._managed_path(path)
            if path.suffix != ".md" or not path.is_file():
                continue
            if path.stem not in committed_refs:
                continue
            message_id = self._validate_id(path.stem, "msg")
            metadata, body = read_front_matter_document(path)
            if self._validate_id(metadata.get("id"), "msg") != message_id:
                raise ValueError(f"Message ID does not match its filename: {path}")
            owner = self._validate_id(metadata.get("chat"), "chat")
            if owner != resolved:
                raise ValueError(f"Message belongs to a different chat: {path}")
            turn_id = self._validate_id(metadata.get("turn"), "turn")
            role = str(metadata["role"])
            if committed_refs[message_id] != (turn_id, role):
                raise ValueError(f"Message and turn references disagree: {path}")
            rows.append(
                Message(
                    id=message_id,
                    chat_id=owner,
                    turn_id=turn_id,
                    role=role,
                    created_at=str(metadata["created_at"]),
                    body=body.rstrip("\n"),
                    metadata=metadata,
                )
            )
        return sorted(rows, key=lambda row: (row.created_at, row.id))

    def get_turns(self, chat_id: str) -> list[dict[str, object]]:
        resolved = self.resolve_chat_id(chat_id)
        rows = self._read_turn_records(resolved)
        return sorted(
            rows,
            key=lambda row: (
                str(row.get("created_at") or ""),
                str(row.get("id") or ""),
            ),
        )

    def list_running_turns(self) -> list[dict[str, object]]:
        now = datetime.now(timezone.utc)
        rows: list[dict[str, object]] = []
        for chat in self._chat_records():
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
                age_seconds = int(
                    (now - datetime.fromisoformat(created_at)).total_seconds()
                )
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

    def integrity_diagnostics(self) -> list[str]:
        """Return integrity findings without mutating managed data.

        post: __return__ == sorted(set(__return__))
        """
        scan = _IntegrityScan()
        self._scan_chat_tree(scan)
        self._report_missing_messages(scan)
        self._scan_artifact_tree(scan)
        self._report_missing_artifact_references(scan)
        self._report_artifact_turn_links(scan)
        return sorted(set(scan.diagnostics))

    def _scan_chat_tree(self, scan: _IntegrityScan) -> None:
        try:
            self._managed_path(self.chats_root)
            chat_directories = sorted(self.chats_root.iterdir())
        except (OSError, ValueError) as exc:
            scan.diagnostics.append(f"{self.chats_root}: cannot inspect chats: {exc}")
            return

        for directory in chat_directories:
            self._scan_chat_directory(directory, scan)

    def _scan_chat_directory(self, directory: Path, scan: _IntegrityScan) -> None:
        try:
            self._managed_path(directory)
        except ValueError as exc:
            scan.diagnostics.append(f"{directory}: {exc}")
            return
        if not directory.is_dir():
            return

        chat_path = directory / "chat.json"
        try:
            self._managed_path(chat_path)
            if not chat_path.is_file():
                scan.diagnostics.append(
                    f"{directory}: orphan chat directory (chat.json is missing)"
                )
                return
            chat = load_json_object(chat_path)
            chat_id = self._validate_id(chat.get("id"), "chat")
            if chat_id != directory.name:
                raise ValueError("record ID does not match its directory")
            scan.chat_ids.add(chat_id)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            scan.diagnostics.append(f"{chat_path}: malformed chat record: {exc}")
            return

        self._scan_turns(directory, chat_id, scan)
        self._scan_messages(directory, chat_id, scan)

    def _scan_turns(self, directory: Path, chat_id: str, scan: _IntegrityScan) -> None:
        turns_root = directory / "turns"
        try:
            self._managed_path(turns_root)
            if not turns_root.exists():
                scan.diagnostics.append(f"{turns_root}: missing turns directory")
                turn_paths: list[Path] = []
            elif not turns_root.is_dir():
                scan.diagnostics.append(f"{turns_root}: turns path is not a directory")
                turn_paths = []
            else:
                turn_paths = sorted(turns_root.iterdir())
        except (OSError, ValueError) as exc:
            scan.diagnostics.append(f"{turns_root}: cannot inspect turns: {exc}")
            turn_paths = []

        for turn_path in turn_paths:
            self._scan_turn(turn_path, chat_id, scan)

    def _scan_turn(self, turn_path: Path, chat_id: str, scan: _IntegrityScan) -> None:
        try:
            self._managed_path(turn_path)
            if turn_path.suffix != ".json" or not turn_path.is_file():
                return
            turn_id = self._validate_id(turn_path.stem, "turn")
            turn = load_json_object(turn_path)
            if self._validate_id(turn.get("id"), "turn") != turn_id:
                raise ValueError("record ID does not match its filename")
            if self._validate_id(turn.get("chat"), "chat") != chat_id:
                raise ValueError("record belongs to a different chat")
            if turn_id in scan.turns:
                scan.diagnostics.append(
                    f"{turn_path}: duplicate global turn ID {turn_id}"
                )
            scan.turns[turn_id] = (chat_id, turn, turn_path)
            status = turn.get("status")
            if status not in {"running", "completed", "failed"}:
                scan.diagnostics.append(f"{turn_path}: invalid turn status {status!r}")
            self._collect_turn_message_references(
                turn, turn_id, chat_id, turn_path, scan
            )
            self._collect_turn_artifact_references(
                turn, turn_id, chat_id, turn_path, scan
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            scan.diagnostics.append(f"{turn_path}: malformed turn record: {exc}")

    def _collect_turn_message_references(
        self,
        turn: dict[str, object],
        turn_id: str,
        chat_id: str,
        turn_path: Path,
        scan: _IntegrityScan,
    ) -> None:
        status = turn.get("status")
        for field_name, role in (
            ("user_message", "user"),
            ("assistant_message", "assistant"),
        ):
            raw_message_id = turn.get(field_name)
            if raw_message_id is None:
                if field_name == "user_message" or (
                    field_name == "assistant_message" and status == "completed"
                ):
                    scan.diagnostics.append(
                        f"{turn_path}: missing {field_name} reference"
                    )
                continue
            message_id = self._validate_id(raw_message_id, "msg")
            scan.message_references.setdefault(message_id, []).append(
                (chat_id, turn_id, role, turn_path)
            )

    def _collect_turn_artifact_references(
        self,
        turn: dict[str, object],
        turn_id: str,
        chat_id: str,
        turn_path: Path,
        scan: _IntegrityScan,
    ) -> None:
        raw_artifacts = turn.get("artifacts", [])
        if not isinstance(raw_artifacts, list):
            scan.diagnostics.append(f"{turn_path}: artifacts field is not a list")
            return
        for raw_artifact_id in raw_artifacts:
            artifact_id = self._validate_id(raw_artifact_id, "artifact")
            scan.artifact_references.setdefault(artifact_id, []).append(
                (chat_id, turn_id, turn_path)
            )

    def _scan_messages(
        self, directory: Path, chat_id: str, scan: _IntegrityScan
    ) -> None:
        messages_root = directory / "messages"
        try:
            self._managed_path(messages_root)
            if messages_root.exists() and not messages_root.is_dir():
                scan.diagnostics.append(
                    f"{messages_root}: messages path is not a directory"
                )
                message_paths: list[Path] = []
            elif messages_root.exists():
                message_paths = sorted(messages_root.iterdir())
            else:
                message_paths = []
        except (OSError, ValueError) as exc:
            scan.diagnostics.append(f"{messages_root}: cannot inspect messages: {exc}")
            message_paths = []

        for message_path in message_paths:
            self._scan_message(message_path, chat_id, scan)

    def _scan_message(
        self, message_path: Path, chat_id: str, scan: _IntegrityScan
    ) -> None:
        try:
            self._managed_path(message_path)
            if message_path.suffix != ".md" or not message_path.is_file():
                return
            message_id = self._validate_id(message_path.stem, "msg")
            metadata, _ = read_front_matter_document(message_path)
            if self._validate_id(metadata.get("id"), "msg") != message_id:
                raise ValueError("record ID does not match its filename")
            owner = self._validate_id(metadata.get("chat"), "chat")
            turn_id = self._validate_id(metadata.get("turn"), "turn")
            role = str(metadata["role"])
            if owner != chat_id:
                raise ValueError("message belongs to a different chat")
            if message_id in scan.messages:
                scan.diagnostics.append(
                    f"{message_path}: duplicate message ID {message_id}"
                )
            scan.messages[message_id] = (owner, turn_id, role, message_path)
            references = scan.message_references.get(message_id, [])
            if not references:
                scan.diagnostics.append(
                    f"{message_path}: orphan message (not referenced by a turn)"
                )
            elif len(references) != 1 or references[0][:3] != (owner, turn_id, role):
                scan.diagnostics.append(
                    f"{message_path}: message and turn references disagree"
                )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            scan.diagnostics.append(f"{message_path}: malformed message record: {exc}")

    def _report_missing_messages(self, scan: _IntegrityScan) -> None:
        for message_id, references in scan.message_references.items():
            if message_id not in scan.messages:
                for chat_id, turn_id, role, turn_path in references:
                    expected = self.chat_root(chat_id) / "messages" / f"{message_id}.md"
                    scan.diagnostics.append(
                        f"{turn_path}: missing {role} message for turn "
                        f"{turn_id}: {expected}"
                    )

    def _scan_artifact_tree(self, scan: _IntegrityScan) -> None:
        try:
            self._managed_path(self.artifacts_root)
            artifact_directories = sorted(self.artifacts_root.iterdir())
        except (OSError, ValueError) as exc:
            scan.diagnostics.append(
                f"{self.artifacts_root}: cannot inspect artifacts: {exc}"
            )
            return

        for directory in artifact_directories:
            self._scan_artifact_directory(directory, scan)

    def _scan_artifact_directory(self, directory: Path, scan: _IntegrityScan) -> None:
        try:
            self._managed_path(directory)
        except ValueError as exc:
            scan.diagnostics.append(f"{directory}: {exc}")
            return
        if not directory.is_dir():
            return

        record_path = directory / "artifact.json"
        try:
            self._managed_path(record_path)
            if not record_path.is_file():
                scan.diagnostics.append(
                    f"{directory}: orphan artifact directory (artifact.json is missing)"
                )
                return
            artifact = load_json_object(record_path)
            artifact_id = self._validate_id(artifact.get("id"), "artifact")
            if artifact_id != directory.name:
                raise ValueError("record ID does not match its directory")
            owner = self._validate_id(artifact.get("chat"), "chat")
            if owner not in scan.chat_ids:
                scan.diagnostics.append(
                    f"{record_path}: artifact references missing chat {owner}"
                )
            payload_path = self._artifact_payload_path(artifact)
            if not payload_path.is_file():
                scan.diagnostics.append(f"{payload_path}: artifact payload is missing")
            scan.artifacts[artifact_id] = (artifact, record_path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            scan.diagnostics.append(f"{record_path}: malformed artifact record: {exc}")

    def _report_missing_artifact_references(self, scan: _IntegrityScan) -> None:
        for artifact_id, artifact_links in scan.artifact_references.items():
            artifact_entry = scan.artifacts.get(artifact_id)
            if artifact_entry is None:
                for _chat_id, turn_id, turn_path in artifact_links:
                    scan.diagnostics.append(
                        f"{turn_path}: turn {turn_id} references missing "
                        f"artifact {artifact_id}"
                    )
                continue
            artifact, record_path = artifact_entry
            for chat_id, turn_id, turn_path in artifact_links:
                if artifact.get("chat") != chat_id or artifact.get("turn") != turn_id:
                    scan.diagnostics.append(
                        f"{record_path}: artifact and turn link diverge "
                        f"from {turn_path}"
                    )

    def _report_artifact_turn_links(self, scan: _IntegrityScan) -> None:
        for artifact_id, (artifact, record_path) in scan.artifacts.items():
            raw_turn_id = artifact.get("turn")
            if raw_turn_id is None:
                continue
            try:
                turn_id = self._validate_id(raw_turn_id, "turn")
            except ValueError as exc:
                scan.diagnostics.append(f"{record_path}: invalid linked turn: {exc}")
                continue
            turn_entry = scan.turns.get(turn_id)
            if turn_entry is None:
                scan.diagnostics.append(
                    f"{record_path}: artifact references missing turn {turn_id}"
                )
                continue
            chat_id, turn, turn_path = turn_entry
            turn_artifacts = turn.get("artifacts", [])
            if (
                artifact.get("chat") != chat_id
                or not isinstance(turn_artifacts, list)
                or artifact_id not in turn_artifacts
            ):
                scan.diagnostics.append(
                    f"{record_path}: artifact and turn link diverge from {turn_path}"
                )

    @_project_locked
    def add_artifact(
        self,
        source: Path,
        *,
        chat_id: str,
        turn_id: str | None = None,
    ) -> dict[str, object]:
        source = Path(source)
        if source.is_symlink():
            raise ValueError(f"Artifact source must not be a symlink: {source}")
        if not source.is_file():
            raise FileNotFoundError(source)
        source = source.resolve()
        if ":" in source.name:
            raise ValueError(
                f"Artifact filename is not portable to Windows: {source.name!r}"
            )
        resolved_chat = self.resolve_chat_id(chat_id)
        resolved_turn_id: str | None = None
        if turn_id is not None:
            turn_chat, turn = self.resolve_turn(turn_id)
            if turn_chat != resolved_chat:
                raise ValueError("Artifact turn does not belong to the selected chat")
            resolved_turn_id = str(turn["id"])

        artifact_id = new_id("artifact")
        root = self._managed_path(self.artifacts_root / artifact_id)
        self._make_managed_directory(root)
        payload_root = self._managed_path(root / "payload")
        self._make_managed_directory(payload_root)
        destination = self._managed_path(payload_root / source.name)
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
        write_json(self._managed_path(root / "artifact.json"), payload)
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
        rows = [row for row in self._artifact_records() if row.get("chat") == resolved]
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
        path = self._managed_path(
            self.chat_root(chat_id)
            / "messages"
            / f"{self._validate_id(message_id, 'msg')}.md"
        )
        write_front_matter_document(
            path,
            metadata,
            body,
            body_mode="ensure-single-final-newline",
            key_order=("schema", "id", "chat", "turn", "role", "created_at"),
        )

    def _turn_path(self, chat_id: str, turn_id: str) -> Path:
        turn_id = self._validate_id(turn_id, "turn")
        return self._managed_path(self.chat_root(chat_id) / "turns" / f"{turn_id}.json")

    def _touch_chat(
        self, chat_id: str, *, title_from_first_question: bool = False
    ) -> None:
        payload = self.get_chat(chat_id)
        payload["updated_at"] = now_iso()
        if title_from_first_question and payload.get("title") == "New chat":
            turns = self.get_turns(chat_id)
            if turns:
                user_message = turns[0].get("user_message")
                if user_message:
                    message_path = self._managed_path(
                        self.chat_root(chat_id)
                        / "messages"
                        / f"{self._validate_id(user_message, 'msg')}.md"
                    )
                    _, body = read_front_matter_document(message_path)
                    compact = " ".join(body.split())
                    payload["title"] = compact[:80] + ("…" if len(compact) > 80 else "")
        write_json(self._managed_path(self.chat_root(chat_id) / "chat.json"), payload)
