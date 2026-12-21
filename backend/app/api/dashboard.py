"""The sales dashboard (docs/contracts/dashboard.md): read-only aggregates of the sales
dataset for callers who hold ``dataset.query``. Identity comes from the session; every
request, also details, evidence and export, is authorized and read again."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.admin import capability_disabled
from app.api.deps import CurrentContext
from app.api.errors import ApiError
from app.reporting.dashboard import (
    PAGE_SIZE,
    DashboardRestricted,
    DashboardUnavailable,
    Filters,
    InvalidFilter,
    SalesDashboardService,
)
from app.reporting.dashboard_scope import MAX_DAYS
from app.schemas.auth import ErrorResponse
from app.schemas.boards import BoardCatalog
from app.schemas.dashboard import DashboardDetails, DashboardEvidence, SalesDashboard
from app.tenancy.config import CapabilityDisabled

router = APIRouter(prefix="/api/v1/dashboard", tags=["dashboard"])
_ERRORS: dict[int | str, dict[str, Any]] = {
    code: {"model": ErrorResponse} for code in (401, 403, 422, 503)
}


def get_dashboard(request: Request) -> SalesDashboardService:
    service: SalesDashboardService = request.app.state.dashboard
    return service


Service = Annotated[SalesDashboardService, Depends(get_dashboard)]


def get_filters(
    start: Annotated[date | None, Query(description="First day, with end")] = None,
    end: Annotated[date | None, Query(description="Last day, included")] = None,
    region: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
    currency: Annotated[str | None, Query(pattern=r"^[A-Z]{3}$")] = None,
) -> Filters:
    """Without dates: the latest calendar month the data covers in full for the caller."""

    if (start is None) != (end is None):
        raise _invalid("Give both the first and the last day.")
    if start is not None and end is not None:
        if start > end:
            raise _invalid("The first day is after the last day.")
        if (end - start).days >= MAX_DAYS:
            raise _invalid(f"A period can have at most {MAX_DAYS} days.")
        if start.year < 2000 or end.year > 2100:
            raise _invalid("That period is outside the supported years.")
    return Filters(start=start, end=end, region=region, currency=currency)


FilterQuery = Annotated[Filters, Depends(get_filters)]


def _invalid(message: str) -> ApiError:
    return ApiError(422, "invalid_filter", message)


def _answer[T](make: Callable[[], T]) -> T:
    try:
        return make()
    except DashboardRestricted as exc:
        raise ApiError(
            403, "dashboard_restricted", "Your account does not have access to sales figures."
        ) from exc
    except CapabilityDisabled as exc:
        raise capability_disabled(exc) from exc
    except InvalidFilter as exc:
        raise _invalid(exc.message) from exc
    except DashboardUnavailable as exc:
        if exc.code == "reports_unavailable":
            raise ApiError(
                503, "reports_unavailable", "Reporting is not configured on this server."
            ) from exc
        raise ApiError(
            503,
            "dashboard_unavailable",
            "The sales figures could not be read just now. Try again shortly.",
            {"Retry-After": "2"},
        ) from exc


@router.get("/sales", response_model=SalesDashboard, responses=_ERRORS)
def sales_overview(ctx: CurrentContext, service: Service, filters: FilterQuery) -> SalesDashboard:
    """Headline figures, the net sales series, the breakdown, the top rows and one finding,
    all from one snapshot, with the filters, bounds and source that produced them."""

    return _answer(lambda: service.overview(ctx, filters))


@router.get("/sales/details", response_model=DashboardDetails, responses=_ERRORS)
def sales_details(
    ctx: CurrentContext,
    service: Service,
    filters: FilterQuery,
    kind: Literal["products", "days"],
    sort: Literal[
        "net_sales", "units", "product", "change", "orders", "day", "average"
    ] = "net_sales",
    order: Literal["asc", "desc"] = "desc",
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = PAGE_SIZE,
) -> DashboardDetails:
    """Every product or sales day of the same view, sorted and in pages."""

    return _answer(
        lambda: service.details(
            ctx, filters, kind=kind, sort=sort, order=order, page=page, size=page_size
        )
    )


@router.get("/sales/evidence", response_model=DashboardEvidence, responses=_ERRORS)
def sales_evidence(
    ctx: CurrentContext, service: Service, filters: FilterQuery
) -> DashboardEvidence:
    """How the figures were made: definitions, checks, source, coverage and the queries."""

    return _answer(lambda: service.evidence(ctx, filters))


@router.get(
    "/sales/export.csv",
    response_class=Response,
    responses={**_ERRORS, 200: {"content": {"text/csv": {}}, "description": "The shown view."}},
)
def sales_export(
    ctx: CurrentContext,
    service: Service,
    filters: FilterQuery,
    partial: Annotated[
        bool, Query(description="The days shown are only part of the period asked for")
    ] = False,
) -> Response:
    name, content = _answer(lambda: service.export(ctx, filters, partial=partial))
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/views", response_model=BoardCatalog, responses=_ERRORS)
def dashboard_views(ctx: CurrentContext, service: Service, response: Response) -> BoardCatalog:
    """Authorized department summaries and ledger snapshots for the signed-in user."""
    response.headers["Cache-Control"] = "private, no-store"
    return _answer(lambda: service.boards(ctx))
