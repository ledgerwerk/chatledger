import json
from pathlib import Path

from chatledger.cli import main
from chatledger.config import load_config
from chatledger.store import ChatStore


def test_skill_facing_cli_workflow(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["init", "--external-root", "ledger-data"]) == 0
    chat_output = capsys.readouterr().out
    assert str(tmp_path / "ledger-data" / "chatledger") in chat_output

    assert main(["chat", "new", "--title", "Blind spots"]) == 0
    chat_id = capsys.readouterr().out.strip()
    assert chat_id.startswith("chat-")

    assert (
        main(["turn", "start", "--chat", chat_id, "--question", "A question", "--json"])
        == 0
    )
    turn = json.loads(capsys.readouterr().out)
    assert turn["status"] == "running"

    assert (
        main(
            [
                "turn",
                "finish",
                turn["id"],
                "--answer",
                "An answer",
                "--model",
                "ambient/model",
                "--json",
            ]
        )
        == 0
    )
    finished = json.loads(capsys.readouterr().out)
    assert finished["model"] == "ambient/model"

    assert main(["chats", "--find", "blind spot"]) == 0
    assert chat_id in capsys.readouterr().out

    assert main(["show", chat_id, "--tail", "1"]) == 0
    transcript = capsys.readouterr().out
    assert "## ASSISTANT · ambient/model" in transcript
    assert "An answer" in transcript
    assert "A question" not in transcript

    artifact_path = tmp_path / "answer.txt"
    artifact_path.write_text("artifact body\n", encoding="utf-8")
    assert (
        main(
            [
                "artifact",
                "add",
                str(artifact_path),
                "--chat",
                chat_id,
                "--turn",
                turn["id"],
                "--json",
            ]
        )
        == 0
    )
    artifact = json.loads(capsys.readouterr().out)
    assert len(artifact["sha256"]) == 64
    assert main(["artifacts", chat_id]) == 0
    assert artifact["id"] in capsys.readouterr().out


def test_turn_fail_leaves_question_in_transcript(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["chat", "new", "--title", "Durable question"]) == 0
    chat_id = capsys.readouterr().out.strip()
    assert (
        main(["turn", "start", "--chat", chat_id, "--question", "Keep this question"])
        == 0
    )
    turn_id = capsys.readouterr().out.strip()
    assert main(["turn", "fail", turn_id, "agent stopped"]) == 0
    assert capsys.readouterr().out.strip() == turn_id
    assert main(["show", chat_id]) == 0
    assert "Keep this question" in capsys.readouterr().out


def test_show_labels_running_and_failed_turns(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["chat", "new", "--title", "Turn statuses"]) == 0
    chat_id = capsys.readouterr().out.strip()

    assert (
        main(["turn", "start", "--chat", chat_id, "--question", "Running question"])
        == 0
    )
    running_turn_id = capsys.readouterr().out.strip()
    assert main(["show", chat_id]) == 0
    assert "## YOU (running)\n" in capsys.readouterr().out

    assert main(["turn", "fail", running_turn_id, "agent stopped"]) == 0
    capsys.readouterr()
    assert (
        main(["turn", "start", "--chat", chat_id, "--question", "Another question"])
        == 0
    )
    capsys.readouterr()

    assert main(["show", chat_id]) == 0
    transcript = capsys.readouterr().out
    assert "## YOU (failed: agent stopped)\n" in transcript
    assert "## YOU (running)\n" in transcript


def test_doctor_lists_running_turns_without_repair(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["chat", "new", "--title", "Doctor recovery"]) == 0
    chat_id = capsys.readouterr().out.strip()
    assert (
        main(["turn", "start", "--chat", chat_id, "--question", "A stale question"])
        == 0
    )
    turn_id = capsys.readouterr().out.strip()
    store = ChatStore(load_config(tmp_path))
    _, turn = store.resolve_turn(turn_id)
    orphan_id = "msg-00000000-0000-7000-8000-000000000001"
    store._write_message(
        chat_id,
        orphan_id,
        metadata={
            "schema": "chatledger.message.v1",
            "id": orphan_id,
            "chat": chat_id,
            "turn": turn_id,
            "role": "user",
            "created_at": str(turn["created_at"]),
        },
        body="orphan body",
    )
    orphan_path = store.chat_root(chat_id) / "messages" / f"{orphan_id}.md"
    orphan_before = orphan_path.read_bytes()

    assert main(["doctor"]) == 0
    output = capsys.readouterr().out
    assert turn_id in output
    assert f"chat_id={chat_id}" in output
    assert "age=" in output
    assert "question='A stale question'" in output
    assert "Integrity findings:" in output
    assert "orphan message" in output
    assert str(orphan_path) in output
    assert orphan_path.read_bytes() == orphan_before

    assert main(["show", chat_id]) == 0
    assert "## YOU (running)" in capsys.readouterr().out


def test_list_sorts_chats_and_preserves_search_output(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--external-root", "ledger-data"]) == 0
    capsys.readouterr()

    chat_ids: dict[str, str] = {}
    for title in ("zeta", "Beta", "alpha"):
        assert main(["chat", "new", "--title", title]) == 0
        chat_ids[title] = capsys.readouterr().out.strip()

    data_root = next((tmp_path / "ledger-data" / "chatledger").glob("*/data"))
    timestamps = {
        "zeta": ("2024-01-03T00:00:00Z", "2024-01-02T00:00:00Z"),
        "Beta": ("2024-01-01T00:00:00Z", "2024-01-03T00:00:00Z"),
        "alpha": ("2024-01-02T00:00:00Z", "2024-01-01T00:00:00Z"),
    }
    for title, chat_id in chat_ids.items():
        chat_path = data_root / "chats" / chat_id / "chat.json"
        chat = json.loads(chat_path.read_text(encoding="utf-8"))
        chat["created_at"], chat["updated_at"] = timestamps[title]
        chat_path.write_text(json.dumps(chat), encoding="utf-8")

    def expected(titles: list[str]) -> str:
        return "".join(
            f"{chat_ids[title]}  {timestamps[title][1]}  {title}\n" for title in titles
        )

    assert main(["list"]) == 0
    assert capsys.readouterr().out == expected(["Beta", "zeta", "alpha"])
    assert main(["list", "--sort", "created"]) == 0
    assert capsys.readouterr().out == expected(["zeta", "alpha", "Beta"])
    assert main(["list", "--sort", "title"]) == 0
    assert capsys.readouterr().out == expected(["zeta", "Beta", "alpha"])
    assert main(["list", "--sort", "title", "--reverse"]) == 0
    assert capsys.readouterr().out == expected(["alpha", "Beta", "zeta"])
    assert main(["list", "--sort", "created", "--reverse"]) == 0
    assert capsys.readouterr().out == expected(["Beta", "alpha", "zeta"])

    assert main(["chats", "--find", "alpha"]) == 0
    assert capsys.readouterr().out == expected(["alpha"])


def test_view_shows_most_recent_chat_and_supports_tail(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--external-root", "ledger-data"]) == 0
    capsys.readouterr()

    chat_ids: dict[str, str] = {}
    for title, question, answer in (
        ("Older chat", "older question", "older answer"),
        ("Current chat", "current question", "current answer"),
    ):
        assert main(["chat", "new", "--title", title]) == 0
        chat_id = capsys.readouterr().out.strip()
        chat_ids[title] = chat_id
        assert main(["turn", "start", "--chat", chat_id, "--question", question]) == 0
        turn_id = capsys.readouterr().out.strip()
        assert main(["turn", "finish", turn_id, "--answer", answer]) == 0
        capsys.readouterr()

    data_root = next((tmp_path / "ledger-data" / "chatledger").glob("*/data"))
    for title, updated_at in (
        ("Older chat", "2024-01-01T00:00:00Z"),
        ("Current chat", "2024-01-02T00:00:00Z"),
    ):
        chat_path = data_root / "chats" / chat_ids[title] / "chat.json"
        chat = json.loads(chat_path.read_text(encoding="utf-8"))
        chat["updated_at"] = updated_at
        chat_path.write_text(json.dumps(chat), encoding="utf-8")

    assert main(["view"]) == 0
    view_output = capsys.readouterr().out
    assert main(["show", chat_ids["Current chat"]]) == 0
    assert view_output == capsys.readouterr().out

    assert main(["view", "--tail", "1"]) == 0
    tail_output = capsys.readouterr().out
    assert "current answer" in tail_output
    assert "current question" not in tail_output
    assert "older answer" not in tail_output


def test_view_empty_store_exits_with_clear_error(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--external-root", "ledger-data"]) == 0
    capsys.readouterr()

    assert main(["view"]) == 2
    assert "No chats available to view" in capsys.readouterr().err
