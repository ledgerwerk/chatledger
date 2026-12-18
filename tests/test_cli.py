import json
from pathlib import Path

from chatledger.cli import main


def test_skill_facing_cli_workflow(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["init", "--external-root", "ledger-data"]) == 0
    chat_output = capsys.readouterr().out
    assert str(tmp_path / "ledger-data" / "chatledger") in chat_output

    assert main(["chat", "new", "--title", "Blind spots"]) == 0
    chat_id = capsys.readouterr().out.strip()
    assert chat_id.startswith("chat-")

    assert main(["turn", "start", "--chat", chat_id, "--question", "A question", "--json"]) == 0
    turn = json.loads(capsys.readouterr().out)
    assert turn["status"] == "running"

    assert main(
        ["turn", "finish", turn["id"], "--answer", "An answer", "--model", "ambient/model", "--json"]
    ) == 0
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
    assert main(
        ["artifact", "add", str(artifact_path), "--chat", chat_id, "--turn", turn["id"], "--json"]
    ) == 0
    artifact = json.loads(capsys.readouterr().out)
    assert len(artifact["sha256"]) == 64
    assert main(["artifacts", chat_id]) == 0
    assert artifact["id"] in capsys.readouterr().out


def test_turn_fail_leaves_question_in_transcript(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["chat", "new", "--title", "Durable question"]) == 0
    chat_id = capsys.readouterr().out.strip()
    assert main(["turn", "start", "--chat", chat_id, "--question", "Keep this question"]) == 0
    turn_id = capsys.readouterr().out.strip()
    assert main(["turn", "fail", turn_id, "agent stopped"]) == 0
    assert capsys.readouterr().out.strip() == turn_id
    assert main(["show", chat_id]) == 0
    assert "Keep this question" in capsys.readouterr().out


def test_show_labels_running_and_failed_turns(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["chat", "new", "--title", "Turn statuses"]) == 0
    chat_id = capsys.readouterr().out.strip()

    assert main(["turn", "start", "--chat", chat_id, "--question", "Running question"]) == 0
    running_turn_id = capsys.readouterr().out.strip()
    assert main(["show", chat_id]) == 0
    assert "## YOU (running)\n" in capsys.readouterr().out

    assert main(["turn", "fail", running_turn_id, "agent stopped"]) == 0
    capsys.readouterr()
    assert main(["turn", "start", "--chat", chat_id, "--question", "Another question"]) == 0
    capsys.readouterr()

    assert main(["show", chat_id]) == 0
    transcript = capsys.readouterr().out
    assert "## YOU (failed: agent stopped)\n" in transcript
    assert "## YOU (running)\n" in transcript



def test_doctor_lists_running_turns_without_repair(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["chat", "new", "--title", "Doctor recovery"]) == 0
    chat_id = capsys.readouterr().out.strip()
    assert main(["turn", "start", "--chat", chat_id, "--question", "A stale question"]) == 0
    turn_id = capsys.readouterr().out.strip()

    assert main(["doctor"]) == 0
    output = capsys.readouterr().out
    assert turn_id in output
    assert f"chat_id={chat_id}" in output
    assert "age=" in output
    assert "question='A stale question'" in output

    assert main(["show", chat_id]) == 0
    assert "## YOU (running)" in capsys.readouterr().out
