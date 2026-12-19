from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ledgercore import atomic_write_text

from chatledger import __version__
from chatledger.config import initialize_project, load_config
from chatledger.store import ChatStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chatledger",
        description="Agent-driven durable conversations and artifacts.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser(
        "init", help="Initialize Chatledger in the current Ledger project."
    )
    init.add_argument("--name")
    init.add_argument("--external-root", default="../ledger")

    chat = sub.add_parser("chat", help="Manage chats.")
    chat_sub = chat.add_subparsers(dest="chat_command", required=True)
    chat_new = chat_sub.add_parser("new", help="Create a titled chat.")
    chat_new.add_argument("--title", required=True)

    chat_list = sub.add_parser("list", help="List chats, sorted by a selected field.")
    chat_list.add_argument(
        "--sort", choices=("created", "updated", "title"), default="updated"
    )
    chat_list.add_argument("--reverse", action="store_true")

    chats = sub.add_parser(
        "chats", help="List chats, searching titles and message bodies."
    )
    chats.add_argument("--find")

    sub.add_parser("doctor", help="Inspect running turns and storage integrity.")
    show = sub.add_parser("show", help="Show a transcript.")
    show.add_argument("chat_id")
    show.add_argument("--tail", type=int)

    view = sub.add_parser("view", help="Show the most recently updated chat.")
    view.add_argument("--tail", type=int)

    artifacts = sub.add_parser("artifacts", help="List chat artifacts.")
    artifacts.add_argument("chat_id")

    artifact = sub.add_parser("artifact", help="Register an artifact file.")
    artifact_sub = artifact.add_subparsers(dest="artifact_command", required=True)
    artifact_add = artifact_sub.add_parser("add")
    artifact_add.add_argument("path", type=Path)
    artifact_add.add_argument("--chat", dest="chat_id", required=True)
    artifact_add.add_argument("--turn", dest="turn_id")
    artifact_add.add_argument("--json", action="store_true")

    export = sub.add_parser("export", help="Export a chat to Markdown.")
    export.add_argument("chat_id")
    export.add_argument("--output", type=Path)

    turn = sub.add_parser("turn", help="Record a conversation turn.")
    turn_sub = turn.add_subparsers(dest="turn_command", required=True)
    turn_start = turn_sub.add_parser("start")
    turn_start.add_argument("--chat", dest="chat_id", required=True)
    turn_start.add_argument("--question")
    turn_start.add_argument("--question-stdin", action="store_true")
    turn_start.add_argument("--json", action="store_true")

    turn_finish = turn_sub.add_parser("finish")
    turn_finish.add_argument("turn_id")
    turn_finish.add_argument("--answer")
    turn_finish.add_argument("--answer-stdin", action="store_true")
    turn_finish.add_argument("--model")
    turn_finish.add_argument("--json", action="store_true")

    turn_fail = turn_sub.add_parser("fail")
    turn_fail.add_argument("turn_id")
    turn_fail.add_argument("error", nargs="*")
    turn_fail.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            return _cmd_init(args)
        store = ChatStore(load_config())
        if args.command == "chat":
            chat = store.create_chat(title=args.title)
            print(chat["id"])
            return 0
        if args.command == "list":
            return _cmd_list(store, args.sort, args.reverse)
        if args.command == "chats":
            return _cmd_chats(store, args.find)
        if args.command == "doctor":
            return _cmd_doctor(store)
        if args.command == "view":
            return _cmd_view(store, args.tail)
        if args.command == "show":
            return _cmd_show(store, args.chat_id, args.tail)
        if args.command == "artifacts":
            return _cmd_artifacts(store, args.chat_id)
        if args.command == "artifact":
            return _cmd_artifact(store, args)
        if args.command == "export":
            return _cmd_export(store, args)
        if args.command == "turn":
            return _cmd_turn(store, args)
    except (FileNotFoundError, KeyError, ValueError, RuntimeError) as exc:
        print(f"chatledger: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
    parser.error("unknown command")
    return 2


def _cmd_init(args: argparse.Namespace) -> int:
    cfg = initialize_project(
        Path.cwd(), project_name=args.name, external_root=args.external_root
    )
    print(f"Initialized Chatledger at {cfg.project_root}")
    print(f"Data: {cfg.data_root}")
    return 0


def _cmd_list(store: ChatStore, sort: str, reverse: bool) -> int:
    chats = store.list_chats(sort=sort)
    if reverse:
        chats.reverse()
    for chat in chats:
        print(f"{chat['id']}  {chat.get('updated_at', '')}  {chat.get('title', '')}")
    return 0


def _cmd_view(store: ChatStore, tail: int | None) -> int:
    chats = store.list_chats()
    if not chats:
        raise ValueError("No chats available to view")
    return _cmd_show(store, str(chats[0]["id"]), tail)


def _cmd_chats(store: ChatStore, find: str | None) -> int:
    for chat in store.list_chats(find=find):
        print(f"{chat['id']}  {chat.get('updated_at', '')}  {chat.get('title', '')}")
    return 0


def _cmd_doctor(store: ChatStore) -> int:
    diagnostics = store.integrity_diagnostics()
    try:
        turns = store.list_running_turns()
    except (OSError, KeyError, TypeError, ValueError) as exc:
        turns = []
        diagnostics.append(f"{store.chats_root}: cannot list running turns: {exc}")
    if not turns:
        print("No running turns.")
    else:
        for turn in turns:
            print(
                f"{turn['id']}  chat_id={turn['chat']}  age={turn['age_seconds']}s  "
                f"question={turn['question']!r}"
            )
    if diagnostics:
        print("Integrity findings:")
        for diagnostic in diagnostics:
            print(f"- {diagnostic}")
    else:
        print("No integrity issues found.")
    return 0


def _cmd_show(store: ChatStore, chat_id: str, tail: int | None) -> int:
    resolved = store.resolve_chat_id(chat_id)
    chat = store.get_chat(resolved)
    messages = store.get_messages(resolved)
    turns = {str(turn["id"]): turn for turn in store.get_turns(resolved)}
    if tail is not None:
        if tail < 0:
            raise ValueError("--tail must be non-negative")
        messages = messages[-tail:] if tail else []
    print(f"# {chat.get('title') or resolved}\n")
    for message in messages:
        label = "YOU" if message.role == "user" else "ASSISTANT"
        turn = turns.get(message.turn_id, {})
        status = turn.get("status")
        if status == "running":
            status_label = " (running)"
        elif status == "failed":
            status_label = f" (failed: {turn.get('error') or 'failed'})"
        else:
            status_label = ""
        model = turn.get("model")
        suffix = f" · {model}" if message.role == "assistant" and model else ""
        print(f"## {label}{status_label}{suffix}\n")
        print(message.body)
        print()
    return 0


def _cmd_artifacts(store: ChatStore, chat_id: str) -> int:
    for artifact in store.list_artifacts(chat_id):
        print(
            f"{artifact['id']}  {artifact['size']} B  {artifact['name']}  "
            f"turn={artifact.get('turn') or '-'}"
        )
    return 0


def _cmd_artifact(store: ChatStore, args: argparse.Namespace) -> int:
    payload = store.add_artifact(args.path, chat_id=args.chat_id, turn_id=args.turn_id)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(f"{payload['id']}  {payload['name']}")
    return 0


def _cmd_export(store: ChatStore, args: argparse.Namespace) -> int:
    content = store.export_markdown(args.chat_id)
    if args.output:
        atomic_write_text(args.output, content)
        print(args.output)
    else:
        sys.stdout.write(content)
    return 0


def _cmd_turn(store: ChatStore, args: argparse.Namespace) -> int:
    if args.turn_command == "start":
        question = sys.stdin.read() if args.question_stdin else args.question
        if not question or not question.strip():
            raise ValueError("Question is empty")
        payload = store.start_turn(args.chat_id, question.strip())
    elif args.turn_command == "finish":
        answer = sys.stdin.read() if args.answer_stdin else args.answer
        if not answer or not answer.strip():
            raise ValueError("Answer is empty")
        payload = store.finish_turn(args.turn_id, answer.strip(), model=args.model)
    elif args.turn_command == "fail":
        error = " ".join(args.error).strip() or "failed"
        payload = store.fail_turn(args.turn_id, error)
    else:
        raise ValueError("Unsupported turn command")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(payload["id"])
    return 0
