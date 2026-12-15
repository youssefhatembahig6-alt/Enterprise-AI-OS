#!/usr/bin/env python3
"""Build the installable desktop app. Standard library only; used by scripts/dev.py.

``build`` follows Electron's documented manual packaging: the pinned Electron runtime from
``node_modules`` plus ``resources/app`` (the compiled main process) and ``resources/web``
(the same React build the web app uses). It needs no packaging dependency. The result is a
self-contained folder in ``apps/desktop/release/`` for the OS it is built on.

``install`` (Linux) copies that folder to ``~/.local/share/enterprise-ai-os`` and adds an
application-menu entry. No root is needed. On Windows, start the .exe from the folder.

The app talks to the local API (http://localhost:8000). It keeps the session and local-folder
state of the development shell: same app name, so the same user-data folder.
"""

from __future__ import annotations

import filecmp
import json
import re
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "apps" / "desktop"
WEB_DIST = ROOT / "apps" / "web" / "dist"
APP_ID = "enterprise-ai-os"
EXE = APP_ID + (".exe" if os.name == "nt" else "")


def _npm(*args: str) -> None:
    npm = shutil.which("npm") or sys.exit("npm is not installed (Node 22.12+ is needed)")
    print("+ npm", *args, flush=True)
    code = subprocess.run([npm, *args], cwd=ROOT, check=False).returncode  # noqa: S603
    if code:
        sys.exit(code)


def _electron() -> Path:
    """The pinned Electron executable (Electron downloads it on first use)."""

    node = shutil.which("node") or sys.exit("node is not installed (Node 22.12+ is needed)")
    done = subprocess.run(  # noqa: S603
        [node, "-e", "console.log('path:' + require('electron'))"],
        cwd=DESKTOP, check=False, stdout=subprocess.PIPE, text=True,
    )
    lines = [line for line in done.stdout.splitlines() if line.startswith("path:")]
    if done.returncode or not lines:
        sys.exit("the Electron runtime is not available (see the message above)")
    return Path(lines[-1].removeprefix("path:"))


def package_manifest() -> dict[str, str]:
    source = json.loads((DESKTOP / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((ROOT / "package-lock.json").read_text(encoding="utf-8"))
    if source["version"] != lock["packages"]["apps/desktop"]["version"]:
        sys.exit("desktop version disagrees with package-lock.json")
    git = shutil.which("git") or sys.exit("git is required for desktop build metadata")
    revision = subprocess.check_output([git, "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        sys.exit("missing build revision")
    manifest = {key: source[key] for key in ("name", "version", "description", "main", "type")}
    manifest.update(desktopName=f"{APP_ID}.desktop", buildRevision=revision)
    return manifest


def verify_assets(resources: Path) -> None:
    index = (resources / "web" / "index.html").read_text(encoding="utf-8")
    assets = re.findall(r'(?:src|href)="(/?assets/[^"]+)"', index)
    if not assets:
        sys.exit("desktop web build contains no bundled assets")
    for asset in ["index.html", *assets]:
        relative = asset.lstrip("/")
        target = resources / "web" / relative
        if not target.is_file() or not filecmp.cmp(WEB_DIST / relative, target, shallow=False):
            sys.exit(f"desktop web asset missing or stale: {relative}")


def build() -> Path:
    if platform.system() not in ("Linux", "Windows"):
        sys.exit("packaging is supported on Linux and Windows; use `npm start -w @eaios/desktop`")
    manifest = package_manifest()
    if not (ROOT / "node_modules").exists():
        _npm("ci", "--no-audit", "--no-fund")
    _npm("run", "build", "-w", "@eaios/web")
    _npm("run", "build", "-w", "@eaios/desktop")
    electron = _electron()
    target = DESKTOP / "release" / f"{APP_ID}-{platform.system().lower()}"
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(electron.parent, target, symlinks=True)
    (target / electron.name).rename(target / EXE)
    resources = target / "resources"
    (resources / "default_app.asar").unlink(missing_ok=True)
    shutil.copytree(DESKTOP / "dist" / "src", resources / "app" / "dist" / "src")
    shutil.copytree(WEB_DIST, resources / "web")
    verify_assets(resources)
    (resources / "app" / "package.json").write_text(json.dumps(manifest, indent=2) + "\n")
    shutil.copy2(DESKTOP / "assets" / "icon.svg", resources / "icon.svg")
    print(f"built {target / EXE}")
    return target


def menu_entry(folder: Path) -> str:
    def quoted(path: Path) -> str:
        text = str(path)
        for char in ("\\", '"', "`", "$"):
            text = text.replace(char, "\\" + char)
        # The value is unescaped twice: as a desktop-entry string, then as a quoted argument.
        return '"' + text.replace("\\", "\\\\").replace("%", "%%") + '"'

    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Name=Enterprise AI OS",
        "Comment=NileTech Assistant",
        f"Exec={quoted(folder / EXE)}",
        f"Icon={folder / 'resources' / 'icon.svg'}",
        f"StartupWMClass={APP_ID}",
        "Terminal=false",
        "Categories=Office;",
        "",
    ])


def install(folder: Path) -> None:
    if platform.system() != "Linux":
        print(f"start the app from {folder / EXE} (pin it to Start or the taskbar if you like)")
        return
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    target = data / APP_ID
    staged = data / f".{APP_ID}.new"
    shutil.rmtree(staged, ignore_errors=True)
    shutil.copytree(folder, staged, symlinks=True)
    shutil.rmtree(target, ignore_errors=True)
    staged.rename(target)
    entry = data / "applications" / f"{APP_ID}.desktop"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(menu_entry(target))
    print(f"installed: open 'Enterprise AI OS' from the application menu, or run {target / EXE}")
