"""Review Dec 10 2026 (F11): the desktop smoke runner expects the amount the Electron
smoke writes last, so the two never drift apart again."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_the_runner_waits_for_the_last_amount_the_electron_smoke_writes() -> None:
    electron = (ROOT / "apps/desktop/src/smoke.ts").read_text()
    last = re.findall(r"Train tickets above (\d+ USD) need approval", electron)[-1]
    runner = (ROOT / "scripts/m5_desktop_smoke.py").read_text()
    expected = re.search(r'^FINAL_AMOUNT = "([^"]+)"$', runner, re.M)
    assert expected is not None and expected.group(1) == last == "60 USD"
