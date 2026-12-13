#!/usr/bin/env python3
"""Move the application to the NileTech data without changing the original data.

Run from the application checkout (the folder with compose.yaml and .env), with the
Docker context that holds the application (DOCKER_CONTEXT=default on the laptop).
See docs/runbooks/niletech-unified-migration.md for the order and the checks.

    python3 scripts/niletech_unify.py status
    python3 scripts/niletech_unify.py backup          # app stopped: dump, volume archives, .env
    python3 scripts/niletech_unify.py clone           # copy eaios_* volumes to eaios-nt_*
    python3 scripts/niletech_unify.py use-niletech    # .env: run on the copies
    python3 scripts/niletech_unify.py checkpoint --dir PATH  # stopped copies, before checkout
    python3 scripts/niletech_unify.py use-original --checkpoint PATH
    python3 scripts/niletech_unify.py inventory --out FILE
    python3 scripts/niletech_unify.py compare BEFORE.json AFTER.json
    python3 scripts/niletech_unify.py restore-volumes --dir BACKUP --prefix NAME

The original volumes are only ever mounted read-only. Nothing here deletes a volume,
replaces an existing one or overwrites a backup. Standard library only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import BinaryIO

VOLUMES = ("postgres-data", "redis-data", "qdrant-data", "storage-data", "mailpit-data")
APP_SERVICES = ("api", "worker", "worker-background", "scheduler", "frontend")
TOOL_IMAGE = "postgres:17.6-bookworm"  # already pulled for the database; has tar and cp
OVERRIDE = "infra/niletech/compose.unified.yaml"
BEGIN, END = "# niletech-unify: begin", "# niletech-unify: end"
DATABASE = "eaios"


def project() -> str:
    return os.environ.get("NILETECH_PROJECT", "eaios")


def prefix() -> str:
    return os.environ.get("NILETECH_VOLUME_PREFIX", f"{project()}-nt")


def original(volume: str) -> str:
    return f"{project()}_{volume}"


def copy(volume: str, name: str | None = None) -> str:
    return f"{name or prefix()}_{volume}"


def _run(cmd: list[str], out: BinaryIO | None = None) -> str:
    """Run a command; its output is returned as text, or written to ``out``."""

    if out is not None:
        done = subprocess.run(cmd, check=False, stdout=out, stderr=subprocess.PIPE)
        error = done.stderr.decode(errors="replace")
        if done.returncode != 0:
            raise SystemExit(f"failed: {shlex.join(cmd)}\n{error.strip()}")
        return ""
    result = subprocess.run(cmd, check=False, text=True, capture_output=True)
    if result.returncode != 0:
        raise SystemExit(f"failed: {shlex.join(cmd)}\n{result.stderr.strip()}")
    return result.stdout


def compose(*args: str, out: BinaryIO | None = None) -> str:
    base = shlex.split(os.environ.get("DOCKER_COMPOSE", "docker compose"))
    return _run([*base, *args], out)


def docker(*args: str) -> str:
    return _run(["docker", *args])


def volume_exists(name: str) -> bool:
    return name in docker("volume", "ls", "-q").split()


def running() -> set[str]:
    return set(compose("ps", "--status", "running", "--services").split())


def psql(sql: str) -> list[list[str]]:
    out = compose(
        "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", DATABASE, "-AtF", "\t", "-c", sql
    )
    return [line.split("\t") for line in out.splitlines() if line]


# -- inventory --------------------------------------------------------------------------


def inventory() -> dict[str, object]:
    """What the running database holds: enough to tell an unchanged original from a
    changed one. Needs postgres running; run with the application services stopped."""

    if "postgres" not in running():
        raise SystemExit("start the database first: docker compose up -d --wait postgres")
    tables = [
        r[0]
        for r in psql(
            "select table_name from information_schema.tables "
            "where table_schema = 'public' and table_type = 'BASE TABLE' order by 1"
        )
    ]
    counts = {t: int(psql(f'select count(*) from "{t}"')[0][0]) for t in tables}
    documents = psql(
        "select t.slug, d.title, coalesce(d.deleted_at::text, ''), d.current_version, "
        "v.byte_sha256 from documents d join tenants t on t.id = d.tenant_id "
        "join document_versions v on v.document_id = d.id and v.version = d.current_version "
        "order by 1, 2, 5, 3"
    )
    active = [r for r in documents if not r[2]]
    users = psql(
        "select t.slug, u.email, u.status, u.clearance, coalesce(u.country, '') "
        "from users u join tenants t on t.id = u.tenant_id order by 1, 2"
    )
    return {
        "revision": psql("select version_num from alembic_version")[0][0],
        "tables": counts,
        "documents_active": len(active),
        "documents_by_tenant": {
            slug: sum(1 for r in active if r[0] == slug) for slug in sorted({r[0] for r in active})
        },
        "documents_digest": _digest(documents),
        "users_digest": _digest(users),
    }


def _digest(rows: list[list[str]]) -> str:
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def differences(before: dict[str, object], after: dict[str, object]) -> list[str]:
    found = []
    for key in sorted(set(before) | set(after)):
        a, b = before.get(key), after.get(key)
        if isinstance(a, dict) and isinstance(b, dict):
            found += [
                f"{key}.{k}: {a.get(k)} -> {b.get(k)}"
                for k in sorted(set(a) | set(b))
                if a.get(k) != b.get(k)
            ]
        elif a != b:
            found.append(f"{key}: {a} -> {b}")
    return found


# -- backup -------------------------------------------------------------------------------


def archive_volumes(folder: Path, root: Path, volumes: dict[str, str]) -> None:
    owner = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "0:0"
    for volume, name in volumes.items():
        if not volume_exists(name):
            raise SystemExit(f"volume {name} is missing")
        docker(
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{name}:/from:ro",
            "-v",
            f"{folder.resolve()}:/backup",
            TOOL_IMAGE,
            "sh",
            "-c",
            # Private and owned by whoever runs the backup, like the rest of the folder
            # (a native Docker engine would otherwise leave it to root).
            f"umask 077 && tar -C /from -czf /backup/{volume}.tgz . "
            f"&& chown {owner} /backup/{volume}.tgz",
        )
    for name in (".env", "compose.override.yaml"):
        if (root / name).is_file():
            (folder / f"config{name if name.startswith('.') else '.' + name}").write_bytes(
                (root / name).read_bytes()
            )


def file_hash(path: Path) -> str:
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def write_sums(folder: Path) -> None:
    sums = [
        f"{file_hash(p)}  {p.name}"
        for p in sorted(folder.iterdir())
        if p.is_file()
    ]
    (folder / "SHA256SUMS").write_text("\n".join(sums) + "\n")


def copy_volumes(root: Path) -> dict[str, str]:
    lines = (root / ".env").read_text().splitlines()
    if BEGIN not in lines or END not in lines:
        raise SystemExit("no unified configuration block")
    block = lines[lines.index(BEGIN) + 1 : lines.index(END)]
    names = [line.partition("=")[2] for line in block if line.startswith("NILETECH_VOLUME_PREFIX=")]
    if len(names) != 1 or not names[0] or names[0] == project():
        raise SystemExit("invalid copy prefix")
    return {v: copy(v, names[0]) for v in VOLUMES}


def stopped_digests(volumes: dict[str, str]) -> dict[str, str]:
    for name in volumes.values():
        if not volume_exists(name):
            raise SystemExit(f"volume {name} is missing")
        if docker("ps", "-q", "--filter", f"volume={name}").strip():
            raise SystemExit("stop every service on the copies first")
    return {name: tree_digest(name) for name in volumes.values()}


def checkpoint(folder: Path, root: Path) -> None:
    """Capture post-switch writes without starting any database or touching originals."""
    volumes = copy_volumes(root)
    if folder.exists():
        raise SystemExit("checkpoints are never overwritten")
    if running():
        raise SystemExit("stop every service first")
    config = json.loads(compose("config", "--format", "json"))
    if any(config["volumes"][v].get("name") != name for v, name in volumes.items()):
        raise SystemExit("Compose volume mapping differs from the unified configuration")
    digests = stopped_digests(volumes)
    os.umask(0o077)
    folder.mkdir(parents=True)
    archive_volumes(folder, root, volumes)
    (folder / "checkpoint.json").write_text(json.dumps(digests, indent=1))
    write_sums(folder)
    verify_checkpoint(folder, root)
    print(f"verified unified checkpoint: {folder}")


def verify_checkpoint(folder: Path, root: Path) -> None:
    # Runs even after checkout of the original commit, without its Compose override.
    volumes = copy_volumes(root)
    expected = {f"{v}.tgz" for v in VOLUMES} | {"checkpoint.json", "config.env"}
    sums = (folder / "SHA256SUMS").read_text().splitlines()
    hashes = {line[66:]: line[:64] for line in sums}
    if any(hashes.get(name) != file_hash(folder / name) for name in expected):
        raise SystemExit("checkpoint checksums do not match")
    if json.loads((folder / "checkpoint.json").read_text()) != stopped_digests(volumes):
        raise SystemExit("copies changed after checkpoint; take a fresh checkpoint")


def backup(folder: Path, root: Path) -> None:
    """A complete, private copy of the original: database dump and roles, every volume,
    the configuration and the images. Refuses to write into an existing folder."""

    if BEGIN in ((root / ".env").read_text() if (root / ".env").is_file() else ""):
        raise SystemExit("the configuration points at the copies: run use-original first")
    busy = running() & set(APP_SERVICES)
    if busy:
        raise SystemExit(
            "stop the application first (writes must be paused): docker compose stop "
            + " ".join(sorted(busy))
        )
    if folder.exists():
        raise SystemExit(f"{folder} exists: backups are never overwritten")
    os.umask(0o077)
    folder.mkdir(parents=True)
    compose("up", "-d", "--wait", "postgres")
    (folder / "inventory.json").write_text(json.dumps(inventory(), indent=1))
    with (folder / "database.dump").open("wb") as out:
        compose("exec", "-T", "postgres", "pg_dump", "-U", "postgres", "-Fc", DATABASE, out=out)
    with (folder / "roles.sql").open("wb") as out:
        compose("exec", "-T", "postgres", "pg_dumpall", "-U", "postgres", "--globals-only", out=out)
    compose("stop")  # every service: the volume archives are taken at rest
    archive_volumes(folder, root, {v: original(v) for v in VOLUMES})
    images = {}
    stamp = folder.name
    for image in os.environ.get("NILETECH_IMAGES", "eaios-backend:m4 eaios-web:m4").split():
        kept = f"{image.split(':')[0]}:before-{stamp}"
        try:
            docker("tag", image, kept)
            images[image] = kept
        except SystemExit:
            images[image] = "not present"
    head = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True, capture_output=True, check=False
    ).stdout.strip()
    # The rollback runs on the previous commit, which does not have this script.
    (folder / "niletech_unify.py").write_bytes(Path(__file__).read_bytes())
    manifest = {"project": project(), "checkout": head, "images": images, "volumes": VOLUMES}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1))
    write_sums(folder)
    print(f"backup written to {folder}; verify with: (cd {folder} && sha256sum -c SHA256SUMS)")


# -- copies -------------------------------------------------------------------------------


def tree_digest(volume: str) -> str:
    """Every file's path and content, read-only."""

    script = "cd /v && find . -type f -print0 | sort -z | xargs -0r sha256sum | sha256sum"
    return docker(
        "run", "--rm", "--network", "none", "-v", f"{volume}:/v:ro", TOOL_IMAGE, "sh", "-c", script
    ).split()[0]


def clone() -> None:
    """Copy each original volume to a new one, at rest, and check the copy file by file."""

    if running():
        raise SystemExit("stop every service first: docker compose stop")
    targets = [copy(v) for v in VOLUMES]
    taken = [t for t in targets if volume_exists(t)]
    if taken:
        raise SystemExit(f"already exist (never replaced): {', '.join(taken)}")
    for volume in VOLUMES:
        source, target = original(volume), copy(volume)
        if not volume_exists(source):
            raise SystemExit(f"volume {source} is missing")
        docker("volume", "create", "--label", f"niletech.copy-of={source}", target)
        docker(
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{source}:/from:ro",
            "-v",
            f"{target}:/to",
            TOOL_IMAGE,
            "cp",
            "-a",
            "/from/.",
            "/to/",
        )
        if tree_digest(source) != tree_digest(target):
            raise SystemExit(f"copy of {source} differs from the original")
        print(f"{source} -> {target}: identical")


def restore_volumes(folder: Path, name: str) -> None:
    """Rebuild every volume from a backup's archives into new volumes NAME_*. Run the app on
    them with NILETECH_VOLUME_PREFIX=NAME and use-niletech. Never touches existing volumes."""

    check = subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=folder, check=False)
    if check.returncode != 0:
        raise SystemExit("backup checksums do not match")
    targets = [copy(v, name) for v in VOLUMES]
    taken = [t for t in targets if volume_exists(t)]
    if taken:
        raise SystemExit(f"already exist (never replaced): {', '.join(taken)}")
    for volume in VOLUMES:
        target = copy(volume, name)
        docker("volume", "create", "--label", f"niletech.restored-from={folder.name}", target)
        docker(
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{folder.resolve()}:/backup:ro",
            "-v",
            f"{target}:/to",
            TOOL_IMAGE,
            "tar",
            "-C",
            "/to",
            "-xzf",
            f"/backup/{volume}.tgz",
        )
        print(f"{volume}.tgz -> {target}")


# -- configuration ---------------------------------------------------------------------------


def unified_lines(root: Path, volume_prefix: str) -> list[str]:
    files = ["compose.yaml"]
    if (root / "compose.override.yaml").is_file():
        files.append("compose.override.yaml")  # COMPOSE_FILE turns off its automatic loading
    files.append(OVERRIDE)
    return [
        BEGIN,
        f"COMPOSE_FILE={os.pathsep.join(files)}",
        f"NILETECH_VOLUME_PREFIX={volume_prefix}",
        END,
    ]


def without_block(text: str) -> str:
    out, inside = [], False
    for line in text.splitlines():
        if line.strip() == BEGIN:
            inside = True
        elif line.strip() == END:
            inside = False
        elif not inside:
            out.append(line)
    return "\n".join(out) + ("\n" if out else "")


def use_niletech(root: Path) -> None:
    env = root / ".env"
    text = env.read_text()
    plain = without_block(text)
    if any(
        line.split("=", 1)[0].strip() in ("COMPOSE_FILE", "NILETECH_VOLUME_PREFIX")
        for line in plain.splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    ):
        raise SystemExit(".env already sets COMPOSE_FILE or NILETECH_VOLUME_PREFIX: edit by hand")
    missing = [copy(v) for v in VOLUMES if not volume_exists(copy(v))]
    if missing:
        raise SystemExit(f"run clone first; missing: {', '.join(missing)}")
    saved = root / ".env.before-niletech"
    if not saved.exists():
        saved.write_text(plain)
        saved.chmod(0o600)
    env.write_text(plain.rstrip("\n") + "\n" + "\n".join(unified_lines(root, prefix())) + "\n")
    print("the next `docker compose` or `scripts/dev.py up` runs on the NileTech copies")


# Code that would migrate the original database forward if started on the originals.
NEWER_SCHEMA = "backend/app/db/migrations/versions/0028_document_dataset.py"


def use_original(root: Path) -> None:
    if (root / NEWER_SCHEMA).exists():
        raise SystemExit(
            "this checkout would migrate the original database: check out the commit in the "
            "backup's manifest.json first, then run the backup's copy of this script"
        )
    env = root / ".env"
    env.write_text(without_block(env.read_text()))
    print("the next `docker compose` or `scripts/dev.py up` runs on the original volumes")


def status(root: Path) -> None:
    text = (root / ".env").read_text() if (root / ".env").is_file() else ""
    print("configuration:", "NileTech copies" if BEGIN in text else "original volumes")
    for volume in VOLUMES:
        print(
            f"  {original(volume)}: {'present' if volume_exists(original(volume)) else 'MISSING'}"
            f"   {copy(volume)}: {'present' if volume_exists(copy(volume)) else '-'}"
        )
    print("running:", ", ".join(sorted(running())) or "nothing")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    b = sub.add_parser("backup")
    b.add_argument("--dir", type=Path)
    sub.add_parser("clone")
    sub.add_parser("use-niletech")
    sub.add_parser("checkpoint").add_argument("--dir", type=Path, required=True)
    sub.add_parser("use-original").add_argument("--checkpoint", type=Path, required=True)
    i = sub.add_parser("inventory")
    i.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("compare")
    c.add_argument("before", type=Path)
    c.add_argument("after", type=Path)
    r = sub.add_parser("restore-volumes")
    r.add_argument("--dir", type=Path, required=True)
    r.add_argument("--prefix", required=True)
    args = parser.parse_args()
    root = Path.cwd()
    if not (root / "compose.yaml").is_file() and args.command not in ("compare",):
        raise SystemExit("run from the application checkout (the folder with compose.yaml)")
    if args.command == "status":
        status(root)
    elif args.command == "backup":
        stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
        backup(args.dir or root / "var" / "backups" / f"niletech-unify-{stamp}", root)
    elif args.command == "clone":
        clone()
    elif args.command == "use-niletech":
        use_niletech(root)
    elif args.command == "checkpoint":
        checkpoint(args.dir, root)
    elif args.command == "use-original":
        verify_checkpoint(args.checkpoint, root)
        use_original(root)
    elif args.command == "inventory":
        if args.out.exists():
            raise SystemExit(f"{args.out} exists")
        args.out.write_text(json.dumps(inventory(), indent=1))
        print(f"inventory written to {args.out}")
    elif args.command == "compare":
        found = differences(json.loads(args.before.read_text()), json.loads(args.after.read_text()))
        print("\n".join(found) or "identical")
        sys.exit(1 if found else 0)
    elif args.command == "restore-volumes":
        restore_volumes(args.dir, args.prefix)


if __name__ == "__main__":
    main()
