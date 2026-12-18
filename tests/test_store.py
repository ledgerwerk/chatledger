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
    assert f"created_at: {turn['created_at']}" in exported
    assert f"finished_at: {completed['finished_at']}" in exported
    assert "model: test/model:v1" in exported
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




def test_body_search_ranks_title_matches_before_recent_body_matches(tmp_path: Path) -> None:
    store = ChatStore(initialize_project(tmp_path))
    older_body = store.create_chat(title="Older body chat")
    store.start_turn(str(older_body["id"]), "Needle phrase in this message")
    newer_body = store.create_chat(title="Newer body chat")
    store.start_turn(str(newer_body["id"]), "Another NEEDLE phrase in this body")
    older_title = store.create_chat(title="Needle phrase in an older title")
    newer_title = store.create_chat(title="NEEDLE PHRASE in a newer title")

    matches = store.list_chats(find="needle phrase")
    assert [row["id"] for row in matches] == [
        newer_title["id"],
        older_title["id"],
        newer_body["id"],
        older_body["id"],
    ]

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

    exported = store.export_markdown(str(chat["id"]))
    assert "## You (failed: agent stopped)" in exported
    assert f"created_at: {failed['created_at']}" in exported
    assert f"finished_at: {failed['finished_at']}" in exported
    assert "error: agent stopped" in exported

    running = store.start_turn(str(chat["id"]), "A running question")
    exported = store.export_markdown(str(chat["id"]))
    assert "## You (running)" in exported
    assert f"created_at: {running['created_at']}" in exported



def test_list_running_turns_includes_question_and_age(tmp_path: Path) -> None:
    store = ChatStore(initialize_project(tmp_path))
    first_chat = store.create_chat()
    second_chat = store.create_chat()
    first = store.start_turn(str(first_chat["id"]), "First running question")
    second = store.start_turn(str(second_chat["id"]), "Second running question")
    store.fail_turn(str(second["id"]), "not running")

    turns = store.list_running_turns()
    assert len(turns) == 1
    assert turns[0]["id"] == first["id"]
    assert turns[0]["chat"] == first_chat["id"]
    assert turns[0]["question"] == "First running question"
    assert turns[0]["created_at"] == first["created_at"]
    assert isinstance(turns[0]["age_seconds"], int)
    assert turns[0]["age_seconds"] >= 0
    assert store.get_turns(str(first_chat["id"]))[0]["status"] == "running"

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



def test_title_derivation_does_not_read_subsequent_messages(tmp_path: Path) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat = store.create_chat()
    chat_id = str(chat["id"])
    store.start_turn(chat_id, "  First\n question  ")
    second = store.start_turn(chat_id, "Second question")
    later_message = store.chat_root(chat_id) / "messages" / f"{second['user_message']}.md"
    later_message.write_text("invalid front matter", encoding="utf-8")

    store._touch_chat(chat_id, title_from_first_question=True)

    assert store.get_chat(chat_id)["title"] == "First question"
