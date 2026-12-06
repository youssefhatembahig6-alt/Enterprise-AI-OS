#!/usr/bin/env python3
"""Write sample report PDFs from the synthetic test results, for layout review.

Uses the same renderer and fonts as the backend image; run it there (or anywhere with
the backend requirements, Pango and the Noto fonts installed):

    docker run --rm -v "$PWD:/repo" -w /repo/backend eaios-backend-tests:<tag> \\
        python ../scripts/report_pdf_samples.py ../docs/evidence/m6/report-pdf

The amounts are made up (backend/tests/unit/report_pdf_samples.py); they are not
NileTech figures.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.actions.pdf import render_report_pdf  # noqa: E402
from tests.unit.report_pdf_samples import sample  # noqa: E402


def main(argv: list[str]) -> int:
    out = Path(argv[0] if argv else ".").resolve()
    out.mkdir(parents=True, exist_ok=True)
    for name in ("single", "comparison", "arabic", "zero"):
        pdf = render_report_pdf(sample(name), "Finance Reader (test data)")
        target = out / f"sample-{name}.pdf"
        target.write_bytes(pdf.content)
        print(f"{target.name}: {pdf.size} bytes, sha256 {pdf.sha256}")
        print(f"  figure labels: {', '.join(pdf.figure_labels)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
