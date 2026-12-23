"""Transient comparison of a published brief with one selected Google document.

Only the verified constraint of the owner's brief can supply spending authority.
The document is a source of estimates, never policy or instructions.
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.consultant import calc
from app.consultant.understand import MONEY, parse_money
from app.integrations.contracts import DocsReadRequest, Operation
from app.integrations.policy import Denied, authorize
from app.integrations.service import IntegrationError, IntegrationService, denied
from app.reporting import store
from app.reporting.service import content_decision
from app.security.context import AccessContext


class CompareDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: UUID


def _brief(service: IntegrationService, ctx: AccessContext, run_id: UUID) -> dict[str, Any]:
    with service._tx(ctx) as conn:
        prior = store.load_run(conn, run_id, ctx.user_id)
    if prior and prior.kind == "consultant" and prior.owner_user_id == ctx.user_id:
        ids = list((prior.result or {}).get("connector_evidence") or [])
        if ids and service.reverify(ctx, ids) is not None:
            raise IntegrationError(404, "not_found", "Brief unavailable.")
    with service._tx(ctx) as conn:
        run = store.load_run(conn, run_id, ctx.user_id)
        if (
            not run
            or run.kind != "consultant"
            or run.status.value != "published"
            or not content_decision(conn, ctx.user_id, run).allowed
        ):
            raise IntegrationError(404, "not_found", "Brief unavailable.")
        return dict((run.result or {}).get("brief") or {})


def _budget(brief: dict[str, Any]) -> calc.Input | None:
    limits = [c for c in brief.get("constraints", []) if c["role"] == "official"]
    if len(limits) != 1 or not (match := MONEY.fullmatch(limits[0]["shown"])):
        return None
    value, currency = parse_money(match)
    return calc.Input("the brief's approved budget", value, "money", currency, limits[0]["ref"])


# Require currency, a labelled cost column or total, and a known row layout.
# Never guess a currency or treat a component or a reported variance as a total.
_AMOUNT = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d{1,12})(?:\.\d{1,2})?")
_COST = re.compile(r"(?:cost|total cost|cost category|expense category)\s*\(([A-Z]{3})\)", re.I)
_TOTAL = {"total expenditure", "total cost", "total expenses", "total spending", "grand total"}


def _estimates(records: list[dict[str, Any]]) -> list[calc.Estimate]:
    tables: dict[tuple[str, str], list[tuple[str, list[str]]]] = {}
    for record in records:
        loc = record["locator"]["detail"]
        if "table_row" not in loc:
            continue
        key = loc["tab_id"], loc["start_index"]
        cells = [c.strip() for c in record["text"].split("|")]
        tables.setdefault(key, []).append((record["id"], cells))
    estimates = []
    for rows in tables.values():
        _, headers = rows[0]
        for ref, cells in rows[1:]:
            if len(cells) != len(headers) or len(cells) < 2:
                continue
            listed = headers[0].lower() in {"option", "alternative", "plan", "scenario"}
            if listed:
                match = _COST.fullmatch(headers[1])
                pairs = [(cells[0], cells[1])]
            elif cells[0].lower() in _TOTAL:
                match = _COST.fullmatch(headers[0])
                pairs = list(zip(headers[1:], cells[1:], strict=True))
            else:
                continue
            if not match:
                continue
            for label, amount in pairs:
                if not label or len(label) > 120 or not _AMOUNT.fullmatch(amount):
                    continue
                value = calc.dec(amount.replace(",", ""))
                estimates.append(
                    calc.Estimate(
                        label,
                        value,
                        "money",
                        match[1].upper(),
                        ref,
                        compared=listed,
                        explicit=listed and headers[0].lower() != "plan",
                    )
                )
    return estimates


def compare(
    service: IntegrationService, ctx: AccessContext, run_id: UUID, body: CompareDocument
) -> dict[str, Any]:
    brief = _brief(service, ctx, run_id)
    with service._tx(ctx) as conn:
        try:
            grant = authorize(conn, ctx.user_id, Operation.DOCS_READ, (body.source_id,))
        except Denied as exc:
            raise denied(exc.code) from exc
    request = DocsReadRequest(document=next(iter(grant.refs)), source_ids=(body.source_id,))
    result = service.read(ctx, Operation.DOCS_READ, request)
    rows = result["evidence"]
    if result["outcome"] != "ok" or not rows:
        raise IntegrationError(
            409,
            "document_unavailable",
            "A complete document is required. Check its size, content and sharing.",
        )
    limit = _budget(brief)
    estimates = _estimates(rows)
    comparable = bool(
        limit
        and estimates
        and len(estimates) <= 10
        and all(e.currency == limit.currency for e in estimates)
        and len({e.label.casefold() for e in estimates}) == len(estimates)
    )
    calculations = []
    if comparable and limit:
        calculations = [
            calc.variance(f"d{n}", cost, limit).as_dict() for n, cost in enumerate(estimates, 1)
        ]
    # Re-read one citation. Its revision covers the entire document, including
    # other tabs. Re-check the parent after both network requests.
    if service.recheck_evidence(ctx, UUID(rows[0]["id"]))["state"] != "valid":
        raise IntegrationError(409, "document_changed", "The document changed or access ended.")
    _brief(service, ctx, run_id)
    return {
        "budget": limit.money() if limit else None,
        "calculations": calculations,
        "evidence": rows,
        "fake": result["fake"],
        "checked_at": service.clock().isoformat(),
    }
