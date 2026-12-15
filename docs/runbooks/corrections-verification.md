# Corrections verification

The [CI workflow](../../.github/workflows/ci.yml) runs on pull requests and pushes to main. The desktop job exercises source and packaged startup on Linux and Windows using a mock service. It does not install or deploy a release.

## Reproduce locally

Use Node 22.12 or later in the 22.x series and Python 3.13 with the locked backend requirements. Use a disposable integration environment with the test database, Redis, Qdrant and Mailpit variables described in the workflow. Keep the live database and installed desktop profile separate.

- In the repository root run `npm run check`, `npm run test:web`, and `npm run test:desktop`.
- Run `python scripts/dev.py desktop-build` to build a folder without installing it. The desktop manifest and lock must agree. The package records the checked-out Git revision. Press F1 or right-click empty space in the app to check the version, revision and API origin. For the packaged smoke command set `EAIOS_DESKTOP_APP` as in CI.
- In `backend`, run `ruff check .`, `ruff format --check .` and `mypy app tests`. Run `python -m pytest -q tests/integration/test_google_signin.py tests/integration/test_signed_answer_safeguards.py tests/integration/test_m5_legal.py tests/integration/test_m8_chat_history.py`. These tests use synthetic credentials and model doubles. A missing private source archive can cause skips in corpus tests. Set `EAIOS_REFERENCE_ZIP` to a read-only copy when available and report skipped cases separately.
- For a future approved rollout, follow the [Google sign-in runbook](google-signin.md) before switching the API or desktop app.

## Interpretation

Published answers use server run time in live and replayed streams. Refusal frames omit precise timestamps so unavailable sources remain indistinguishable. The UI can show local elapsed time when server timing is absent. The navigator follows question boundaries and uses the question language or browser locale for Arabic labels.

The optional `app.evaluation.outcomes_v1` module accepts new, caller-supplied observations. It separates explicit permission refusals, technical failures, missing citations and disclosure. Reviewed decisions override strict answer judgements only when provided. Coverage and reopening count source occurrences across observations. Empty denominators are undefined. It does not read frozen datasets, rescore historical work or modify release thresholds.
