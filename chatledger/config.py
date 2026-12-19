from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

try:
    import tomllib  # type: ignore[import-not-found]
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    import tomli as tomllib

from ledgercore import atomic_write_text, read_ledger_manifest, write_ledger_manifest
from ledgercore.manifest import (
    LedgerProjectManifest,
    LedgerRegistration,
    MountDefinition,
)
from ledgercore.storage_paths import derive_external_mount_path, derive_tool_config_path

TOOL_NAME = "chatledger"
CONFIG_VERSION = 1
DEFAULT_EXTERNAL_ROOT = "../ledger"


@dataclass(slots=True, frozen=True)
class ChatledgerConfig:
    project_root: Path
    data_root: Path


def find_project_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / ".ledger" / "ledger.toml").is_file():
            return candidate
    raise FileNotFoundError(
        "No .ledger/ledger.toml found. Run `chatledger init` in the project root first."
    )


def initialize_project(
    project_root: Path,
    *,
    project_name: str | None = None,
    external_root: str = DEFAULT_EXTERNAL_ROOT,
) -> ChatledgerConfig:
    root = project_root.resolve()
    manifest_path = root / ".ledger" / "ledger.toml"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    if manifest_path.is_file():
        manifest = read_ledger_manifest(manifest_path)
        if not isinstance(manifest, LedgerProjectManifest):
            raise ValueError(f"Unsupported Ledger manifest at {manifest_path}")
    else:
        manifest = LedgerProjectManifest(
            schema_version=3,
            project_uuid=str(uuid.uuid4()),
            project_name=project_name or root.name,
            ledgers={},
        )

    ledgers = dict(manifest.ledgers)
    ledgers[TOOL_NAME] = LedgerRegistration(
        name=TOOL_NAME,
        mounts={
            "data": MountDefinition(
                name="data", storage="external", external_root=external_root
            )
        },
    )
    updated = LedgerProjectManifest(
        schema_version=manifest.schema_version,
        project_uuid=manifest.project_uuid,
        project_name=manifest.project_name,
        ledgers=ledgers,
    )
    write_ledger_manifest(manifest_path, updated, preserve_comments=True)

    config_path = derive_tool_config_path(root, TOOL_NAME)
    atomic_write_text(config_path, f"config_version = {CONFIG_VERSION}\n")
    cfg = load_config(root)
    cfg.data_root.mkdir(parents=True, exist_ok=True)
    (cfg.data_root / "chats").mkdir(parents=True, exist_ok=True)
    (cfg.data_root / "artifacts").mkdir(parents=True, exist_ok=True)
    return cfg


def load_config(project_root: Path | None = None) -> ChatledgerConfig:
    root = project_root.resolve() if project_root else find_project_root()
    config_path = derive_tool_config_path(root, TOOL_NAME)
    if not config_path.is_file():
        raise FileNotFoundError(
            f"Missing {config_path}. Run `chatledger init` in the project root first."
        )

    raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    if raw != {"config_version": CONFIG_VERSION}:
        raise ValueError(f"Unsupported Chatledger config in {config_path}")
    manifest = read_ledger_manifest(root / ".ledger" / "ledger.toml")
    if not isinstance(manifest, LedgerProjectManifest):
        raise TypeError(
            f"Unsupported Ledger manifest at {root / '.ledger' / 'ledger.toml'}"
        )
    registration = manifest.ledgers.get(TOOL_NAME)
    if registration is None or set(registration.mounts) != {"data"}:
        raise ValueError("Chatledger data mount is not registered")
    data_mount = registration.mounts["data"]
    if data_mount.storage != "external" or data_mount.external_root is None:
        raise ValueError("Chatledger data mount must use external storage")
    data_root = derive_external_mount_path(
        data_mount.external_root,
        TOOL_NAME,
        manifest.project_uuid,
        "data",
        project_root=root,
    )
    return ChatledgerConfig(project_root=root, data_root=data_root)
