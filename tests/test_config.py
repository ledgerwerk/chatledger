from pathlib import Path

from ledgercore import read_ledger_manifest

from chatledger.config import initialize_project


def test_init_registers_external_chatledger_mount(tmp_path: Path) -> None:
    cfg = initialize_project(tmp_path, project_name="demo")
    manifest = read_ledger_manifest(tmp_path / ".ledger" / "ledger.toml")
    mount = manifest.ledgers["chatledger"].mounts["data"]

    assert mount.storage == "external"
    assert mount.external_root == "../ledger"
    assert (
        cfg.data_root
        == (
            tmp_path.parent / "ledger" / "chatledger" / manifest.project_uuid / "data"
        ).resolve()
    )
    assert (cfg.data_root / "chats").is_dir()
    assert (cfg.data_root / "artifacts").is_dir()
    assert (tmp_path / ".ledger" / "chatledger" / "config.toml").read_text() == (
        "config_version = 1\n"
    )


def test_init_override_idempotency_and_preserves_other_ledgers(tmp_path: Path) -> None:
    from ledgercore import write_ledger_manifest
    from ledgercore.manifest import (
        LedgerProjectManifest,
        LedgerRegistration,
        MountDefinition,
    )

    cfg = initialize_project(tmp_path, external_root="../first-ledger")
    manifest_path = tmp_path / ".ledger" / "ledger.toml"
    manifest = read_ledger_manifest(manifest_path)
    ledgers = dict(manifest.ledgers)
    ledgers["other"] = LedgerRegistration(
        name="other", mounts={"data": MountDefinition(name="data", storage="project")}
    )
    write_ledger_manifest(
        manifest_path,
        LedgerProjectManifest(
            schema_version=manifest.schema_version,
            project_uuid=manifest.project_uuid,
            project_name=manifest.project_name,
            ledgers=ledgers,
        ),
        preserve_comments=True,
    )

    updated = initialize_project(tmp_path, external_root="../second-ledger")
    manifest_after = read_ledger_manifest(manifest_path)
    assert (
        manifest_after.ledgers["chatledger"].mounts["data"].external_root
        == "../second-ledger"
    )
    assert "other" in manifest_after.ledgers
    assert updated.data_root != cfg.data_root
