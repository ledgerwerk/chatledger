import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from chatledger import store as store_module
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
        second["id"],
        first["id"],
    ]
    with pytest.raises(KeyError, match="candidates"):
        store.resolve_chat_id("blind spot")


def test_body_search_ranks_title_matches_before_recent_body_matches(
    tmp_path: Path,
) -> None:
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
    assert (cfg.data_root / str(artifact["payload"])).read_text(
        encoding="utf-8"
    ) == "result\n"
    _, updated_turn = store.resolve_turn(str(turn["id"]))
    assert artifact["id"] in updated_turn["artifacts"]


def test_title_derivation_does_not_read_subsequent_messages(tmp_path: Path) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat = store.create_chat()
    chat_id = str(chat["id"])
    store.start_turn(chat_id, "  First\n question  ")
    second = store.start_turn(chat_id, "Second question")
    later_message = (
        store.chat_root(chat_id) / "messages" / f"{second['user_message']}.md"
    )
    later_message.write_text("invalid front matter", encoding="utf-8")

    store._touch_chat(chat_id, title_from_first_question=True)

    assert store.get_chat(chat_id)["title"] == "First question"


def test_store_rejects_path_shaped_lookups(tmp_path: Path) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat = store.create_chat(title="Safe chat")

    with pytest.raises(ValueError, match="Unsafe chat lookup"):
        store.resolve_chat_id("../outside")
    with pytest.raises(ValueError, match="Unsafe chat lookup"):
        store.resolve_chat_id(str(tmp_path))
    with pytest.raises(ValueError, match="Invalid chat ID"):
        store.chat_root("../outside")
    with pytest.raises(ValueError, match="Unsafe turn lookup"):
        store.resolve_turn("../outside")

    assert store.resolve_chat_id(str(chat["id"])) == chat["id"]


def test_turn_prefix_resolution_is_global_and_rejects_duplicate_ids(
    tmp_path: Path,
) -> None:
    store = ChatStore(initialize_project(tmp_path))
    first_chat = store.create_chat()
    second_chat = store.create_chat()
    first_turn = store.start_turn(str(first_chat["id"]), "First")
    second_turn = store.start_turn(str(second_chat["id"]), "Second")

    prefix = str(first_turn["id"])[:-4]
    assert store.resolve_turn(prefix) == (str(first_chat["id"]), first_turn)

    second_path = store._turn_path(str(second_chat["id"]), str(second_turn["id"]))
    duplicate_path = store._turn_path(str(second_chat["id"]), str(first_turn["id"]))
    duplicate = json.loads(second_path.read_text(encoding="utf-8"))
    duplicate["id"] = first_turn["id"]
    duplicate_path.write_text(json.dumps(duplicate), encoding="utf-8")

    with pytest.raises(KeyError, match="Ambiguous turn prefix"):
        store.resolve_turn(str(first_turn["id"]))


def test_store_rejects_invalid_stored_ids_and_ownership(tmp_path: Path) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat = store.create_chat()
    chat_path = store.chat_root(str(chat["id"])) / "chat.json"
    invalid_chat = json.loads(chat_path.read_text(encoding="utf-8"))
    invalid_chat["id"] = "../outside"
    chat_path.write_text(json.dumps(invalid_chat), encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid chat ID"):
        store.list_chats()

    invalid_chat["id"] = chat["id"]
    chat_path.write_text(json.dumps(invalid_chat), encoding="utf-8")
    other = store.create_chat()
    turn = store.start_turn(str(other["id"]), "Question")
    turn_path = store._turn_path(str(other["id"]), str(turn["id"]))
    payload = json.loads(turn_path.read_text(encoding="utf-8"))
    payload["chat"] = str(chat["id"])
    turn_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="different chat"):
        store.resolve_turn(str(turn["id"]))


def test_store_rejects_symlinked_chat_directory(tmp_path: Path) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat = store.create_chat()
    chat_id = str(chat["id"])
    chat_path = store.chat_root(chat_id)
    outside = tmp_path / "outside-chat"
    chat_path.rename(outside)
    try:
        chat_path.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"directory symlinks are unavailable: {exc}")

    with pytest.raises(ValueError, match="symlink"):
        store.get_chat(chat_id)


def test_artifact_payload_and_external_source_symlinks_are_rejected(
    tmp_path: Path,
) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat_id = str(store.create_chat()["id"])
    source = tmp_path / "source.txt"
    source.write_text("payload", encoding="utf-8")
    source_link = tmp_path / "source-link.txt"
    try:
        source_link.symlink_to(source)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"file symlinks are unavailable: {exc}")

    with pytest.raises(ValueError, match="must not be a symlink"):
        store.add_artifact(source_link, chat_id=chat_id)

    artifact = store.add_artifact(source, chat_id=chat_id)
    payload = store.data_root / str(artifact["payload"])
    payload.unlink()
    payload.symlink_to(source)

    with pytest.raises(ValueError, match="symlink"):
        store.list_artifacts(chat_id)


def test_finish_retries_match_saved_answer_and_model_without_writes(
    tmp_path: Path,
) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat_id = str(store.create_chat()["id"])
    turn = store.start_turn(chat_id, "Question")
    finished = store.finish_turn(str(turn["id"]), "Answer", model="test-model")
    turn_path = store._turn_path(chat_id, str(turn["id"]))
    original_turn = turn_path.read_bytes()
    original_messages = [message.id for message in store.get_messages(chat_id)]

    assert store.finish_turn(str(turn["id"]), "Answer", model="test-model") == finished
    with pytest.raises(ValueError, match="does not match"):
        store.finish_turn(str(turn["id"]), "Different answer", model="test-model")
    with pytest.raises(ValueError, match="does not match"):
        store.finish_turn(str(turn["id"]), "Answer", model="other-model")
    with pytest.raises(ValueError, match="Cannot fail turn"):
        store.fail_turn(str(turn["id"]), "different error")
    assert turn_path.read_bytes() == original_turn
    assert [message.id for message in store.get_messages(chat_id)] == original_messages

    no_model_turn = store.start_turn(chat_id, "No model")
    no_model = store.finish_turn(str(no_model_turn["id"]), "Answer")
    assert store.finish_turn(str(no_model_turn["id"]), "Answer", model=None) == no_model

    empty_model_turn = store.start_turn(chat_id, "Empty model")
    empty_model = store.finish_turn(str(empty_model_turn["id"]), "Answer", model="")
    assert empty_model["model"] == ""
    assert (
        store.finish_turn(str(empty_model_turn["id"]), "Answer", model="")
        == empty_model
    )

    legacy_path = store._turn_path(chat_id, str(no_model_turn["id"]))
    legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
    legacy.pop("assistant_message")
    legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
    unverifiable = legacy_path.read_bytes()
    with pytest.raises(ValueError):
        store.finish_turn(str(no_model_turn["id"]), "Answer")
    assert legacy_path.read_bytes() == unverifiable


def test_fail_retries_match_saved_error_and_reject_unverifiable_records(
    tmp_path: Path,
) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat_id = str(store.create_chat()["id"])
    turn = store.start_turn(chat_id, "Question")
    failed = store.fail_turn(str(turn["id"]), "agent stopped")
    turn_path = store._turn_path(chat_id, str(turn["id"]))
    original_turn = turn_path.read_bytes()

    assert store.fail_turn(str(turn["id"]), "agent stopped") == failed
    with pytest.raises(ValueError, match="does not match"):
        store.fail_turn(str(turn["id"]), "different error")
    with pytest.raises(ValueError, match="Cannot finish turn"):
        store.finish_turn(str(turn["id"]), "answer")
    assert turn_path.read_bytes() == original_turn

    legacy = json.loads(original_turn)
    legacy.pop("error")
    turn_path.write_text(json.dumps(legacy), encoding="utf-8")
    unverifiable = turn_path.read_bytes()
    with pytest.raises(ValueError, match="Cannot verify"):
        store.fail_turn(str(turn["id"]), "agent stopped")
    assert turn_path.read_bytes() == unverifiable


def test_show_search_and_export_hide_orphan_messages_and_doctor_reports_them(
    tmp_path: Path,
) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat_id = str(store.create_chat()["id"])
    turn = store.start_turn(chat_id, "Committed question")
    orphan_id = "msg-00000000-0000-7000-8000-000000000001"
    store._write_message(
        chat_id,
        orphan_id,
        metadata={
            "schema": "chatledger.message.v1",
            "id": orphan_id,
            "chat": chat_id,
            "turn": str(turn["id"]),
            "role": "user",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        body="orphan-only-needle",
    )
    orphan_path = store.chat_root(chat_id) / "messages" / f"{orphan_id}.md"
    before = orphan_path.read_bytes()

    assert [message.body for message in store.get_messages(chat_id)] == [
        "Committed question"
    ]
    assert store.list_chats(find="orphan-only-needle") == []
    assert "orphan-only-needle" not in store.export_markdown(chat_id)
    diagnostics = store.integrity_diagnostics()
    assert any(
        "orphan message" in item and str(orphan_path) in item for item in diagnostics
    )
    assert orphan_path.read_bytes() == before


def test_doctor_reports_artifact_turn_link_divergence_without_repair(
    tmp_path: Path,
) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat_id = str(store.create_chat()["id"])
    turn = store.start_turn(chat_id, "Question")
    source = tmp_path / "artifact.txt"
    source.write_text("payload", encoding="utf-8")
    artifact = store.add_artifact(source, chat_id=chat_id, turn_id=str(turn["id"]))
    assert store.list_artifacts(chat_id) == [artifact]

    turn_path = store._turn_path(chat_id, str(turn["id"]))
    payload = json.loads(turn_path.read_text(encoding="utf-8"))
    payload["artifacts"] = []
    turn_path.write_text(json.dumps(payload), encoding="utf-8")
    before = turn_path.read_bytes()

    diagnostics = store.integrity_diagnostics()
    assert any("artifact and turn link diverge" in item for item in diagnostics)
    assert turn_path.read_bytes() == before


@pytest.mark.parametrize("failure_point", ["copy", "metadata", "turn_link"])
def test_artifact_write_failures_preserve_the_metadata_commit_point(
    tmp_path: Path, monkeypatch, failure_point: str
) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat_id = str(store.create_chat()["id"])
    turn = store.start_turn(chat_id, "Question")
    turn_path = store._turn_path(chat_id, str(turn["id"]))
    original_turn = turn_path.read_bytes()
    source = tmp_path / "artifact.txt"
    source.write_text("payload", encoding="utf-8")
    original_write_json = store_module.write_json

    if failure_point == "copy":
        original_copy = store_module.shutil.copy2

        def fail_copy(source_path: Path, destination: Path) -> None:
            original_copy(source_path, destination)
            raise OSError("injected copy failure")

        monkeypatch.setattr(store_module.shutil, "copy2", fail_copy)
    elif failure_point == "metadata":

        def fail_metadata(path: Path, payload: dict[str, object]) -> None:
            if path.name == "artifact.json":
                raise OSError("injected metadata failure")
            original_write_json(path, payload)

        monkeypatch.setattr(store_module, "write_json", fail_metadata)
    else:

        def fail_turn_link(path: Path, payload: dict[str, object]) -> None:
            if path == turn_path:
                raise OSError("injected turn-link failure")
            original_write_json(path, payload)

        monkeypatch.setattr(store_module, "write_json", fail_turn_link)

    with pytest.raises(OSError, match="injected"):
        store.add_artifact(source, chat_id=chat_id, turn_id=str(turn["id"]))

    assert turn_path.read_bytes() == original_turn
    if failure_point == "turn_link":
        assert len(store.list_artifacts(chat_id)) == 1
        assert any(
            "artifact and turn link diverge" in item
            for item in store.integrity_diagnostics()
        )
    else:
        assert store.list_artifacts(chat_id) == []
        assert any(
            "orphan artifact directory" in item
            for item in store.integrity_diagnostics()
        )
    assert turn_path.read_bytes() == original_turn


def test_subprocess_artifact_race_preserves_all_turn_links(tmp_path: Path) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat_id = str(store.create_chat()["id"])
    turn = store.start_turn(chat_id, "Concurrent artifact registration")
    gate = tmp_path / "start-race"
    sources = [tmp_path / "first.txt", tmp_path / "second.txt"]
    for source in sources:
        source.write_text(source.name, encoding="utf-8")
    script = """
import sys
import time
from pathlib import Path
from chatledger.config import load_config
from chatledger.store import ChatStore

gate = Path(sys.argv[1])
while not gate.exists():
    time.sleep(0.01)
store = ChatStore(load_config(Path.cwd()))
store.add_artifact(Path(sys.argv[2]), chat_id=sys.argv[3], turn_id=sys.argv[4])
"""
    environment = os.environ.copy()
    project_root = str(Path(__file__).resolve().parents[1])
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (project_root, environment.get("PYTHONPATH", "")) if item
    )
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                script,
                str(gate),
                str(source),
                chat_id,
                str(turn["id"]),
            ],
            cwd=tmp_path,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for source in sources
    ]
    gate.touch()
    for process in processes:
        stdout, stderr = process.communicate(timeout=30)
        assert process.returncode == 0, f"{stdout}\n{stderr}"

    _, updated_turn = store.resolve_turn(str(turn["id"]))
    artifact_ids = {str(value) for value in updated_turn["artifacts"]}
    listed_artifacts = store.list_artifacts(chat_id)
    assert len(artifact_ids) == 2
    assert artifact_ids == {str(item["id"]) for item in listed_artifacts}
    assert store.integrity_diagnostics() == []


@pytest.mark.parametrize(
    ("crash_point", "exit_code"),
    [("after_copy", 31), ("after_metadata", 32)],
)
def test_subprocess_crash_preserves_artifact_commit_boundary(
    tmp_path: Path, crash_point: str, exit_code: int
) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat_id = str(store.create_chat()["id"])
    turn = store.start_turn(chat_id, "Crash-boundary artifact")
    turn_path = store._turn_path(chat_id, str(turn["id"]))
    original_turn = turn_path.read_bytes()
    source = tmp_path / "crash-artifact.txt"
    source.write_text("durable payload", encoding="utf-8")
    script = """
import os
import sys
from pathlib import Path
import chatledger.store as store_module
from chatledger.config import load_config
from chatledger.store import ChatStore

if sys.argv[4] == "after_copy":
    copy2 = store_module.shutil.copy2
    def crash_copy(source, destination):
        copy2(source, destination)
        os._exit(31)
    store_module.shutil.copy2 = crash_copy
else:
    write_json = store_module.write_json
    def crash_write(path, payload):
        write_json(path, payload)
        if Path(path).name == "artifact.json":
            os._exit(32)
    store_module.write_json = crash_write
store = ChatStore(load_config(Path.cwd()))
store.add_artifact(Path(sys.argv[1]), chat_id=sys.argv[2], turn_id=sys.argv[3])
"""
    environment = os.environ.copy()
    project_root = str(Path(__file__).resolve().parents[1])
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (project_root, environment.get("PYTHONPATH", "")) if item
    )

    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(source),
            chat_id,
            str(turn["id"]),
            crash_point,
        ],
        check=False,
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == exit_code, completed.stderr
    assert turn_path.read_bytes() == original_turn

    diagnostics = store.integrity_diagnostics()
    if crash_point == "after_copy":
        assert store.list_artifacts(chat_id) == []
        assert any("orphan artifact directory" in item for item in diagnostics)
    else:
        artifacts = store.list_artifacts(chat_id)
        assert len(artifacts) == 1
        assert any("artifact and turn link diverge" in item for item in diagnostics)
    assert turn_path.read_bytes() == original_turn


def test_doctor_reports_malformed_turn_reference_without_mutation(
    tmp_path: Path,
) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat_id = str(store.create_chat()["id"])
    turn = store.start_turn(chat_id, "Question")
    turn_path = store._turn_path(chat_id, str(turn["id"]))
    payload = json.loads(turn_path.read_text(encoding="utf-8"))
    payload["user_message"] = "../outside"
    turn_path.write_text(json.dumps(payload), encoding="utf-8")
    before = turn_path.read_bytes()

    diagnostics = store.integrity_diagnostics()
    assert any(
        "malformed turn record" in item and str(turn_path) in item
        for item in diagnostics
    )
    assert turn_path.read_bytes() == before


def test_integrity_diagnostics_are_sorted_deduplicated_and_read_only(
    tmp_path: Path,
) -> None:
    store = ChatStore(initialize_project(tmp_path))
    chat_id = str(store.create_chat()["id"])
    turn = store.start_turn(chat_id, "Question")
    turn_path = store._turn_path(chat_id, str(turn["id"]))
    payload = json.loads(turn_path.read_text(encoding="utf-8"))
    missing_artifact_id = "artifact-00000000-0000-7000-8000-000000000001"
    payload["artifacts"] = [missing_artifact_id, missing_artifact_id]
    turn_path.write_text(json.dumps(payload), encoding="utf-8")

    orphan_id = "msg-00000000-0000-7000-8000-000000000002"
    store._write_message(
        chat_id,
        orphan_id,
        metadata={
            "schema": "chatledger.message.v1",
            "id": orphan_id,
            "chat": chat_id,
            "turn": str(turn["id"]),
            "role": "user",
            "created_at": str(turn["created_at"]),
        },
        body="orphan body",
    )
    orphan_path = store.chat_root(chat_id) / "messages" / f"{orphan_id}.md"

    def snapshot() -> dict[str, tuple[bool, bytes | None]]:
        return {
            path.relative_to(store.data_root).as_posix(): (
                path.is_dir(),
                path.read_bytes() if path.is_file() else None,
            )
            for path in sorted(store.data_root.rglob("*"))
        }

    before = snapshot()
    diagnostics = store.integrity_diagnostics()

    assert diagnostics == sorted(
        [
            f"{orphan_path}: orphan message (not referenced by a turn)",
            (
                f"{turn_path}: turn {turn['id']} references missing artifact "
                f"{missing_artifact_id}"
            ),
        ]
    )
    assert snapshot() == before


def test_integrity_diagnostics_reject_symlinked_chat_directories(
    tmp_path: Path,
) -> None:
    store = ChatStore(initialize_project(tmp_path))
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_chat = outside / "chat.json"
    outside_chat.write_text("{}", encoding="utf-8")
    symlink = store.chats_root / "chat-00000000-0000-7000-8000-000000000003"
    symlink.symlink_to(outside, target_is_directory=True)
    before = outside_chat.read_bytes()

    assert store.integrity_diagnostics() == [
        f"{symlink}: Managed path contains a symlink: {symlink}"
    ]
    assert symlink.is_symlink()
    assert outside_chat.read_bytes() == before
