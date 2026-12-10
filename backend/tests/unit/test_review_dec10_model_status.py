"""Review Dec 10 2026 (F5): a revision mismatch says which pinned value differs, so a
Colab setting change (GPU share 0.65 instead of 0.75) is not a guessing game."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.api.model import check_status
from app.reporting.model_client import GatewayRevisionMismatch, GatewayUnavailable
from tests.unit.test_model_client import HEALTH, _json_handler, client_with


def _health(**engine: Any) -> dict[str, Any]:
    health: dict[str, Any] = json.loads(json.dumps(HEALTH))
    health["engine"].update(engine)
    return health


def test_the_engine_mismatch_names_the_served_and_expected_values() -> None:
    with pytest.raises(GatewayRevisionMismatch) as caught:
        client_with(_json_handler(_health(gpu_memory_utilization=0.65))).served_models()
    assert caught.value.detail == "gpu_memory_utilization 0.65, expected 0.75"
    with pytest.raises(GatewayRevisionMismatch) as caught:
        client_with(_json_handler(_health(max_model_len=8192))).served_models()
    assert caught.value.detail == "max_model_len 8192, expected 4096"


def test_model_status_carries_the_mismatch_detail_only() -> None:
    status = check_status(client_with(_json_handler(_health(gpu_memory_utilization=0.65))))
    assert status.error == "revision_mismatch"
    assert status.detail == "gpu_memory_utilization 0.65, expected 0.75"

    class Down:
        mode = client_with(_json_handler(HEALTH)).mode

        def served_models(self) -> Any:
            raise GatewayUnavailable("https://secret-tunnel.example refused")

    down = check_status(Down())  # type: ignore[arg-type]
    assert down.error == "unavailable" and down.detail is None  # never a URL
