"""scripts/niletech_unify.py: the configuration switch and its refusals, without Docker."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "niletech_unify.py"
ENV = "EAIOS_ENV=development\nCOMPOSE_PROJECT_NAME_NOTE=kept\n# a comment\nJWT_SECRET=x\n"


@pytest.fixture
def unify(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location("niletech_unify", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["niletech_unify"] = module
    spec.loader.exec_module(module)
    monkeypatch.delenv("NILETECH_PROJECT", raising=False)
    monkeypatch.delenv("NILETECH_VOLUME_PREFIX", raising=False)
    return module


def checkout(tmp_path: Path, override: bool = True) -> Path:
    (tmp_path / "compose.yaml").write_text("name: eaios\n")
    if override:
        (tmp_path / "compose.override.yaml").write_text("services: {}\n")
    (tmp_path / ".env").write_text(ENV)
    return tmp_path


def test_names_keep_the_originals_apart(unify: ModuleType) -> None:
    assert unify.original("postgres-data") == "eaios_postgres-data"
    assert unify.copy("postgres-data") == "eaios-nt_postgres-data"
    assert unify.copy("storage-data", "restored") == "restored_storage-data"


def test_switch_and_switch_back_are_exact(
    unify: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout(tmp_path)
    monkeypatch.setattr(unify, "volume_exists", lambda name: True)
    unify.use_niletech(root)
    text = (root / ".env").read_text()
    files = ["compose.yaml", "compose.override.yaml", "infra/niletech/compose.unified.yaml"]
    assert f"COMPOSE_FILE={os.pathsep.join(files)}" in text
    assert "NILETECH_VOLUME_PREFIX=eaios-nt" in text
    assert text.startswith(ENV)
    assert (root / ".env.before-niletech").read_text() == ENV
    unify.use_niletech(root)  # running it twice changes nothing
    assert (root / ".env").read_text() == text
    unify.use_original(root)
    assert (root / ".env").read_text() == ENV


def test_originals_are_never_started_on_newer_code(
    unify: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout(tmp_path)
    monkeypatch.setattr(unify, "volume_exists", lambda name: True)
    unify.use_niletech(root)
    newer = root / unify.NEWER_SCHEMA
    newer.parent.mkdir(parents=True)
    newer.write_text("")
    with pytest.raises(SystemExit, match="check out the commit"):
        unify.use_original(root)
    assert "niletech-unify: begin" in (root / ".env").read_text()
    newer.unlink()
    unify.use_original(root)
    assert (root / ".env").read_text() == ENV


def test_without_a_local_override_it_is_not_named(unify: ModuleType, tmp_path: Path) -> None:
    lines = unify.unified_lines(checkout(tmp_path, override=False), "eaios-nt")
    assert lines[1] == f"COMPOSE_FILE=compose.yaml{os.pathsep}infra/niletech/compose.unified.yaml"


def test_switch_needs_the_copies_and_an_unclaimed_compose_file(
    unify: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout(tmp_path)
    monkeypatch.setattr(unify, "volume_exists", lambda name: not name.endswith("qdrant-data"))
    with pytest.raises(SystemExit, match="run clone first"):
        unify.use_niletech(root)
    assert (root / ".env").read_text() == ENV
    monkeypatch.setattr(unify, "volume_exists", lambda name: True)
    (root / ".env").write_text(ENV + "COMPOSE_FILE=compose.yaml\n")
    with pytest.raises(SystemExit, match="edit by hand"):
        unify.use_niletech(root)


def test_backup_refuses_the_copies_and_a_running_app(
    unify: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout(tmp_path)
    monkeypatch.setattr(unify, "volume_exists", lambda name: True)
    unify.use_niletech(root)
    with pytest.raises(SystemExit, match="use-original"):
        unify.backup(tmp_path / "b", root)
    unify.use_original(root)
    monkeypatch.setattr(unify, "running", lambda: {"postgres", "api"})
    with pytest.raises(SystemExit, match="stop the application"):
        unify.backup(tmp_path / "b", root)
    monkeypatch.setattr(unify, "running", lambda: {"postgres"})
    (tmp_path / "b").mkdir()
    with pytest.raises(SystemExit, match="never overwritten"):
        unify.backup(tmp_path / "b", root)


def test_clone_never_replaces_a_volume(unify: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unify, "running", lambda: {"postgres"})
    with pytest.raises(SystemExit, match="stop every service"):
        unify.clone()
    monkeypatch.setattr(unify, "running", set)
    monkeypatch.setattr(unify, "volume_exists", lambda name: name == "eaios-nt_redis-data")
    with pytest.raises(SystemExit, match="never replaced"):
        unify.clone()


def test_inventory_differences_name_each_change(unify: ModuleType) -> None:
    before = {"revision": "0027", "tables": {"documents": 144, "users": 27}, "x": "a"}
    after = {"revision": "0028", "tables": {"documents": 493, "users": 27}, "x": "a"}
    assert unify.differences(before, before) == []
    assert unify.differences(before, after) == [
        "revision: 0027 -> 0028",
        "tables.documents: 144 -> 493",
    ]


def test_rollback_requires_a_fresh_checkpoint_of_every_copy(
    unify: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout(tmp_path)
    monkeypatch.setattr(unify, "volume_exists", lambda name: True)
    unify.use_niletech(root)
    volumes = unify.copy_volumes(root)
    assert set(volumes.values()) == {unify.copy(v) for v in unify.VOLUMES}
    monkeypatch.setattr(unify, "docker", lambda *args: "running")
    with pytest.raises(SystemExit, match="stop every service"):
        unify.stopped_digests(volumes)
    monkeypatch.setattr(unify, "docker", lambda *args: "")
    monkeypatch.setattr(unify, "tree_digest", lambda name: "current")
    folder = root / "checkpoint"
    folder.mkdir()
    for volume in volumes:
        (folder / f"{volume}.tgz").write_bytes(b"archive")
    (folder / "config.env").write_bytes((root / ".env").read_bytes())
    (folder / "checkpoint.json").write_text(json.dumps(unify.stopped_digests(volumes)))
    unify.write_sums(folder)
    unify.verify_checkpoint(folder, root)
    monkeypatch.setattr(unify, "tree_digest", lambda name: "new writes")
    with pytest.raises(SystemExit, match="copies changed"):
        unify.verify_checkpoint(folder, root)
    (folder / "postgres-data.tgz").write_bytes(b"damaged")
    with pytest.raises(SystemExit, match="checksums"):
        unify.verify_checkpoint(folder, root)
    assert unify.BEGIN in (root / ".env").read_text()
