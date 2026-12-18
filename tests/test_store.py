from pathlib import Path

import pytest

from chatledger.config import initialize_project
from chatledger.store import ChatStore


def test_chat_turn_and_export(tmp_path: Path) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat = store.create_chat()
    chat_id = str(chat["id"])
    turn = store.start_turn(chat_id, "Hello")
    completed = store.finish_turn(str(turn["id"]), "Hi there", model="test/model:v1")

    assert completed["status"] == "completed"
    assert completed["model"] == "test/model:v1"
    assert "execution" not in completed
    messages = store.get_messages(chat_id)
    assert [message.role for message in messages] == ["user", "assistant"]
    assert messages[0].body == "Hello"
    assert messages[1].body == "Hi there"
    assert "harness" not in messages[1].metadata
    exported = store.export_markdown(chat_id)
    assert "## You" in exported
    assert "## Assistant" in exported
    assert "Hi there" in exported


def test_title_lookup_and_ambiguity(tmp_path: Path) -> None:
    store = ChatStore(initialize_project(tmp_path))
    first = store.create_chat(title="Blind spots in planning")
    second = store.create_chat(title="Blind spots in review")
    unique = store.create_chat(title="Cooking notes")

    assert store.resolve_chat_id(str(first["id"])[:-1]) == first["id"]
    assert store.resolve_chat_id("COOKING") == unique["id"]
    assert [row["id"] for row in store.list_chats(find="blind spot")] == [
        second["id"], first["id"]
    ]
    with pytest.raises(KeyError, match="candidates"):
        store.resolve_chat_id("blind spot")


def test_first_question_auto_titles_and_failures_keep_question(tmp_path: Path) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat = store.create_chat()
    turn = store.start_turn(str(chat["id"]), "A durable question")
    failed = store.fail_turn(str(turn["id"]), "agent stopped")

    assert failed["status"] == "failed"
    assert [message.body for message in store.get_messages(str(chat["id"]))] == [
        "A durable question"
    ]
    assert store.get_chat(str(chat["id"]))["title"] == "A durable question"


def test_artifact_is_copied_and_linked(tmp_path: Path) -> None:
    cfg = initialize_project(tmp_path)
    store = ChatStore(cfg)
    chat_id = str(store.create_chat()["id"])
    turn = store.start_turn(chat_id, "Make a file")
    source = tmp_path / "result.md"
    source.write_text("result\n", encoding="utf-8")

    artifact = store.add_artifact(source, chat_id=chat_id, turn_id=str(turn["id"]))

    assert artifact["name"] == "result.md"
    assert len(str(artifact["sha256"])) == 64
    assert (cfg.data_root / str(artifact["payload"])).read_text(encoding="utf-8") == "result\n"
    _, updated_turn = store.resolve_turn(str(turn["id"]))
    assert artifact["id"] in updated_turn["artifacts"]
