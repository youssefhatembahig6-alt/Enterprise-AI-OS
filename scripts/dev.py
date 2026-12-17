#!/usr/bin/env python3
"""Portable developer commands (Debian and Windows). Standard library only.

    python scripts/dev.py init-env            create .env with random secrets (won't overwrite)
    python scripts/dev.py up                  docker compose up --build -d
    python scripts/dev.py seed                explicit, idempotent development seed
    python scripts/dev.py import-business-data  explicit NileTech sales import (verifies source first)
    python scripts/dev.py business-data-report  verify source; print fingerprint, counts, anomalies
    python scripts/dev.py add-report-role     existing volumes only: add EAIOS_REPORT_DB_PASSWORD to
                                              .env if missing and create/update the M2 report role
    python scripts/dev.py model-connect --url https://<gateway>
                                              connect the running app to the Colab model
    python scripts/dev.py model-status        is the model connected?
    python scripts/dev.py model-reindex       first connection only: re-embed the demo documents
    python scripts/dev.py model-disconnect    forget the gateway; the app keeps running
    python scripts/dev.py desktop-install     build the desktop app and add it to the app menu
                                              (Linux); on Windows it builds the app folder
    python scripts/dev.py desktop-build       build the app folder only (apps/desktop/release)
    python scripts/dev.py status              docker compose ps
    python scripts/dev.py down                stop containers (data volumes are kept)
    python scripts/dev.py test-backend [pytest args]
                                              backend suite in Compose (real PostgreSQL/Redis),
                                              built from a staged context (scripts/test_context.py)
    python scripts/dev.py check               local Ruff, Mypy, unit tests, frontend lint/typecheck/build
    python scripts/dev.py lock                regenerate Python lockfiles (hashes)
    python scripts/dev.py openapi             regenerate docs/openapi.json
    python scripts/dev.py google-key          create token.key in the Google secrets folder
                                              (GOOGLE_SECRETS_DIR, default var/secrets/google;
                                              the token-encryption key; never overwrites one)
    python scripts/dev.py google-fake-client  write the fake Google's client file (development
                                              only; no real credentials)
    python scripts/dev.py google-status       is the Google setup complete? (no secret values)
    python scripts/dev.py integrations-status consultant integrations readiness in the api
                                              container (no secret values)
    python scripts/dev.py google-allow        let the containers read the client file and key
    python scripts/dev.py DESTROY-LOCAL-DATA --yes-delete-my-local-eaios-data
                                              DESTRUCTIVE: removes this project's containers
                                              AND volumes (all local users, tenants, sessions)

Set DOCKER_COMPOSE to override the compose command (default "docker compose").
On Debian without an active docker-group login, wrap the whole call:
    sg docker -c "python3 scripts/dev.py up"
"""

from __future__ import annotations

import os
import secrets
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
VENV_BIN = BACKEND / ".venv" / ("Scripts" if os.name == "nt" else "bin")


def run(cmd: list[str], cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    print("+", " ".join(shlex.quote(c) for c in cmd), flush=True)
    result = subprocess.run(cmd, cwd=cwd, env={**os.environ, **(env or {})}, check=False)
    if result.returncode != 0:
        sys.exit(result.returncode)


def compose(*args: str) -> None:
    base = shlex.split(os.environ.get("DOCKER_COMPOSE", "docker compose"))
    run([*base, *args])


def test_backend(pytest_args: list[str]) -> None:
    """Backend suite in Compose, built from a staged context (scripts/test_context.py):
    only git-indexed files, no labels, no access to the checkout's .git."""

    sys.path.insert(0, str(ROOT / "scripts"))
    from test_context import staged

    base = shlex.split(os.environ.get("DOCKER_COMPOSE", "docker compose"))
    with staged(ROOT) as context:
        cmd = [*base, "--profile", "test", "run", "--rm", "--build", "backend-tests"]
        if pytest_args:
            cmd += ["pytest", *pytest_args]
        print("+", " ".join(shlex.quote(c) for c in cmd), flush=True)
        code = subprocess.run(  # noqa: S603
            cmd, cwd=ROOT, env={**os.environ, "EAIOS_TEST_CONTEXT": str(context)}, check=False
        ).returncode
    if code:
        sys.exit(code)


def tool(name: str) -> str:
    candidate = VENV_BIN / (name + (".exe" if os.name == "nt" else ""))
    return str(candidate) if candidate.exists() else name


def npm() -> str:
    return shutil.which("npm") or "npm"


def init_env() -> None:
    target = ROOT / ".env"
    if target.exists():
        print(".env already exists; leaving it unchanged")
        return
    values = {
        "POSTGRES_SUPERUSER_PASSWORD": secrets.token_urlsafe(24),
        "EAIOS_OWNER_DB_PASSWORD": secrets.token_urlsafe(24),
        "EAIOS_APP_DB_PASSWORD": secrets.token_urlsafe(24),
        "EAIOS_REPORT_DB_PASSWORD": secrets.token_urlsafe(24),
        "REDIS_PASSWORD": secrets.token_urlsafe(24),
        "JWT_SECRET": secrets.token_urlsafe(48),
    }
    lines = []
    for line in (ROOT / ".env.example").read_text().splitlines():
        key = line.split("=", 1)[0]
        lines.append(f"{key}={values[key]}" if key in values else line)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write("\n".join(lines) + "\n")
    print("wrote .env with random secrets (owner-only permissions)")


def add_report_role() -> None:
    """Existing data volumes predate M2: create the report query role in place.

    Idempotent. Appends a random EAIOS_REPORT_DB_PASSWORD to .env if it is missing,
    then runs infra/postgres/report-role.sql as the superuser inside the postgres
    container (password passed as a psql variable, never on the command line).
    """

    target = ROOT / ".env"
    if not target.exists():
        sys.exit(".env is missing; run init-env first")
    lines = target.read_text().splitlines()
    values = dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    password = values.get("EAIOS_REPORT_DB_PASSWORD", "")
    if not password or password == "change-me":
        password = secrets.token_urlsafe(24)
        lines = [line for line in lines if not line.startswith("EAIOS_REPORT_DB_PASSWORD=")]
        lines.append(f"EAIOS_REPORT_DB_PASSWORD={password}")
        target.write_text("\n".join(lines) + "\n")
        os.chmod(target, 0o600)
        print("added EAIOS_REPORT_DB_PASSWORD to .env")
    base = shlex.split(os.environ.get("DOCKER_COMPOSE", "docker compose"))
    sql = (ROOT / "infra" / "postgres" / "report-role.sql").read_text()
    cmd = [*base, "exec", "-T", "-e", "REPORT_PW", "postgres", "sh", "-c",
           'psql -v ON_ERROR_STOP=1 -U postgres -d postgres -v report_pw="$REPORT_PW"']
    print("+", " ".join(cmd[:-1]), "<psql script>", flush=True)
    result = subprocess.run(cmd, input=sql, text=True, cwd=ROOT,
                            env={**os.environ, "REPORT_PW": password}, check=False)
    if result.returncode != 0:
        sys.exit(result.returncode)
    print("report role ready; now run: python3 scripts/dev.py up")


CONTAINER_UID = 10001  # the backend image's user (backend/Dockerfile)
DEFAULT_GOOGLE_SECRETS = ROOT / "var" / "secrets" / "google"


def _env_values() -> dict[str, str]:
    values: dict[str, str] = {}
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip()
    return values


def google_secrets() -> Path:
    """The host folder Compose mounts read-only at /run/secrets/eaios-google:
    GOOGLE_SECRETS_DIR from .env (for example a folder outside the checkout that already
    holds the downloaded client file), else ./var/secrets/google."""

    configured = _env_values().get("GOOGLE_SECRETS_DIR", "")
    if not configured:
        return DEFAULT_GOOGLE_SECRETS
    path = Path(os.path.expanduser(configured))
    return path if path.is_absolute() else (ROOT / path)


def _container_can_read(path: Path, directory: bool = False) -> None:
    """Let the container user read a secret file without making it world-readable."""

    if os.name == "nt" or not shutil.which("setfacl"):
        print(f"note: give uid {CONTAINER_UID} read access to {path} (no setfacl here)")
        return
    mode = "rx" if directory else "r"
    run(["setfacl", "-m", f"u:{CONTAINER_UID}:{mode}", str(path)])


def google_dir() -> Path:
    folder = google_secrets()
    if not folder.exists():
        folder.mkdir(parents=True, mode=0o750)
    _container_can_read(folder, directory=True)
    return folder


def google_key() -> None:
    """32 random bytes, base64, mode 0640. Refuses to replace an existing key: that would
    make every stored Google token unreadable (the connection would need reconnecting)."""

    import base64

    target = google_dir() / "token.key"
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    except FileExistsError:
        print(f"{target} already exists; leaving it unchanged")
        return
    with os.fdopen(fd, "w") as handle:
        handle.write(base64.b64encode(secrets.token_bytes(32)).decode() + "\n")
    _container_can_read(target)
    print(f"wrote {target} (value not shown)")
    print("set in .env: GOOGLE_TOKEN_KEY_FILE=/run/secrets/eaios-google/token.key")


def google_fake_client() -> None:
    """The fake Google's own client file (fake id and secret, development only)."""

    import json

    target = google_dir() / "fake-client.json"
    if target.exists():
        print(f"{target} already exists; leaving it unchanged")
        return
    web = {
        "client_id": "fake-client.apps.googleusercontent.com",
        "client_secret": "fake-client-secret",
        "redirect_uris": ["http://localhost:8000/connectors/google/callback"],
    }
    target.write_text(json.dumps({"web": web}, indent=2) + "\n")
    os.chmod(target, 0o640)
    _container_can_read(target)
    print(f"wrote {target} (fake values only)")


def _client_name(values: dict[str, str]) -> str:
    """The client file's name inside the secrets folder (from GOOGLE_OAUTH_CLIENT_FILE)."""

    configured = values.get("GOOGLE_OAUTH_CLIENT_FILE", "")
    return Path(configured).name if configured else "client.json"


def _acl_allows_container(path: Path) -> bool | None:
    if os.name == "nt" or not shutil.which("getfacl"):
        return None
    out = subprocess.run(["getfacl", "-p", str(path)], capture_output=True, text=True, check=False)
    return f"user:{CONTAINER_UID}:r" in out.stdout


def google_status() -> None:
    """Which Google pieces are in place, without printing any secret value."""

    import json

    values = _env_values()
    folder = google_secrets()
    client = folder / _client_name(values)
    key = folder / "token.key"
    redirect = values.get("GOOGLE_REDIRECT_URI") or "http://localhost:8000/connectors/google/callback"
    print(f"Google secrets folder: {folder} (mounted read-only at /run/secrets/eaios-google)")
    checks: dict[str, bool | None] = {
        f"token key {key.name}": key.is_file(),
        f"client file {client.name}": client.is_file(),
    }
    if client.is_file():
        try:
            web = json.loads(client.read_text()).get("web") or {}
            checks["client is a Web application client"] = bool(web.get("client_id")) and bool(
                web.get("client_secret")
            )
            checks[f"client lists the redirect URI {redirect}"] = redirect in (
                web.get("redirect_uris") or []
            )
        except (OSError, ValueError):
            checks["client file is readable JSON"] = False
    for path in (folder, client, key):
        if path.exists():
            allowed = _acl_allows_container(path)
            if allowed is not None:
                checks[f"container user {CONTAINER_UID} can read {path.name}"] = allowed
    for name in (
        "GOOGLE_OAUTH_CLIENT_FILE", "GOOGLE_TOKEN_KEY_FILE", "GOOGLE_DEMO_TENANT",
        "GOOGLE_DEMO_ACCOUNT", "GOOGLE_DRIVE_ALLOWED_ROOT",
    ):
        checks[f".env {name} set"] = bool(values.get(name))
    if values.get("GOOGLE_SIGNIN_DIR"):
        checks["personal Gmail mapping present"] = (Path(values["GOOGLE_SIGNIN_DIR"]) / "accounts.json").is_file()
    else:
        checks[".env GMAIL_DEMO_RECIPIENTS set"] = bool(values.get("GMAIL_DEMO_RECIPIENTS"))
    for name, ok in checks.items():
        print(f"{'ok     ' if ok else 'MISSING'} {name}")
    live = values.get("GMAIL_LIVE_SEND_ENABLED", "false").lower() == "true"
    print(f"GMAIL_LIVE_SEND_ENABLED={'true (real Gmail sends allowed)' if live else 'false'}")
    if values.get("GOOGLE_FAKE_BASE_URL"):
        print("GOOGLE_FAKE_BASE_URL is set: the app talks to the FAKE Google")


def integrations_status() -> None:
    """Consultant integrations readiness, from inside the api container (redacted)."""

    compose("exec", "-T", "api", "python", "-m", "app.cli", "integrations-status")


def google_allow() -> None:
    """Give the container user read access to the secrets folder, client file and key
    (an ACL entry for uid 10001 only; the files stay private to everyone else)."""

    folder = google_dir()
    for name in (_client_name(_env_values()), "token.key"):
        if (folder / name).is_file():
            _container_can_read(folder / name)
            print(f"uid {CONTAINER_UID} may read {folder / name}")


def up() -> None:
    # compose.yaml mounts ./var/connectors and ./var/secrets/google. If one is missing,
    # Docker creates it (and var/) as root, and `seed` then cannot write the credentials file.
    (ROOT / "var" / "connectors").mkdir(parents=True, exist_ok=True)
    google_dir()
    compose("up", "--build", "-d", "--wait")
    print("web app: http://localhost:3000 (no model needed; see model-connect)")


def seed() -> None:
    (ROOT / "var").mkdir(exist_ok=True)
    user = []
    if hasattr(os, "getuid"):
        user = ["--user", f"{os.getuid()}:{os.getgid()}"]
    compose(
        "run", "--rm", *user,
        "-v", f"{ROOT / 'var'}:/app/var",
        "migrate", "python", "-m", "app.cli", "seed-dev",
        "--credentials-file", "/app/var/dev-credentials.json",
    )
    print(f"development credentials (if any were created): {ROOT / 'var' / 'dev-credentials.json'}")


def check() -> None:
    run([tool("ruff"), "check", "."], cwd=BACKEND)
    run([tool("ruff"), "format", "--check", "."], cwd=BACKEND)
    run([tool("mypy"), "app", "tests"], cwd=BACKEND)
    run([tool("pytest"), "-q", "tests/unit"], cwd=BACKEND)
    run([npm(), "run", "lint"])
    run([npm(), "run", "typecheck"])
    run([npm(), "run", "build"])
    compose("config", "--quiet")


def lock() -> None:
    for src, out in (("requirements.in", "requirements.lock"),
                     ("requirements-dev.in", "requirements-dev.lock")):
        run([tool("pip-compile"), "-q", "--generate-hashes", "--strip-extras", "--allow-unsafe",
             "-o", out, src], cwd=BACKEND)


def model(command: str, args: list[str]) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import m8_connect_gateway

    m8_connect_gateway.main(["--stack", "main", command, *args])


def desktop(install: bool) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import package_desktop

    folder = package_desktop.build()
    if install:
        package_desktop.install(folder)


def destroy(args: list[str]) -> None:
    if "--yes-delete-my-local-eaios-data" not in args:
        sys.exit("refused: this deletes all local EAIOS data volumes. Re-run with "
                 "--yes-delete-my-local-eaios-data if you really mean it.")
    compose("down", "--volumes", "--remove-orphans")


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    command, rest = sys.argv[1], sys.argv[2:]
    actions = {
        "init-env": init_env,
        "up": up,
        "seed": seed,
        "status": lambda: compose("ps"),
        "add-report-role": add_report_role,
        "import-business-data": lambda: compose(
            "run", "--rm", "migrate", "python", "-m", "app.cli", "import-business-data"
        ),
        "business-data-report": lambda: compose(
            "run", "--rm", "migrate", "python", "-m", "app.cli", "business-data-report"
        ),
        "model-connect": lambda: model("connect", rest),
        "model-status": lambda: model("status", rest),
        "model-reindex": lambda: model("reindex", rest),
        "model-disconnect": lambda: model("disconnect", rest),
        "desktop-build": lambda: desktop(install=False),
        "desktop-install": lambda: desktop(install=True),
        "down": lambda: compose("down"),
        "test-backend": lambda: test_backend(rest),
        "check": check,
        "lock": lock,
        "openapi": lambda: run([tool("python"), "-m", "app.cli", "export-openapi"], cwd=BACKEND),
        "google-key": google_key,
        "google-fake-client": google_fake_client,
        "google-status": google_status,
        "integrations-status": integrations_status,
        "google-allow": google_allow,
    }
    if command == "DESTROY-LOCAL-DATA":
        destroy(rest)
    elif command in actions:
        actions[command]()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
