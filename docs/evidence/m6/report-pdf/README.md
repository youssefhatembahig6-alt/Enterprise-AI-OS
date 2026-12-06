# Report email PDF samples (test data)

Rendered by `scripts/report_pdf_samples.py` in the backend test image (WeasyPrint 70.0,
Matplotlib 3.11.2, Noto Sans / Noto Sans Arabic) from the synthetic results in
`backend/tests/unit/report_pdf_samples.py`. **The amounts are made up for layout review;
they are not NileTech figures.** The `FAKE INFERENCE` badge is part of the fixture.

| File | Case |
|---|---|
| `sample-single.pdf` | One period: stacked net + tax bar, gross printed as the total |
| `sample-comparison.pdf` | Two periods: grouped net and gross bars, calculated narrative |
| `sample-arabic.pdf` | Arabic title, column labels, period labels and narrative with EGP amounts (RTL) |
| `sample-zero.pdf` | One period where every amount is zero |

`preview-*.png` are first-page previews (`pdftoppm -r 80`).
