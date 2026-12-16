"""Review a server-owned event, then claim it once. Repeated approvals only reconcile."""

import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.google.service import GoogleError
from app.google.workspace import Workspace

CAIRO = ZoneInfo("Africa/Cairo")
EVENTS = "/calendars/primary/events"


class Meeting(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    summary: str = Field(min_length=1, max_length=150)
    description: str = Field(default="", max_length=1000)
    guests: list[str] = Field(max_length=20)
    day: date
    earliest: time
    minutes: int = Field(ge=15, le=180, multiple_of=15)


def free(
    ws: Workspace, guests: list[str], start: datetime, end: datetime
) -> list[tuple[datetime, datetime]]:
    if len(set(guests)) != len(guests) or not set(guests) <= set(ws.guests):
        raise GoogleError(403, "guest_denied", "Select distinct workspace guests.")
    ids = ["primary", *guests]
    result = ws.request(
        "/freeBusy",
        {
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "items": [{"id": i} for i in ids],
        },
    )
    try:
        busy = []
        for calendar in ids:
            info = result["calendars"][calendar]
            if info.get("errors") or not isinstance(info["busy"], list):
                raise ValueError
            for item in info["busy"]:
                a, b = datetime.fromisoformat(item["start"]), datetime.fromisoformat(item["end"])
                if not a.tzinfo or not b.tzinfo or a >= b:
                    raise ValueError
                busy.append((a, b))
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise GoogleError(
            409, "unknown_availability", "Cannot verify every calendar. Check free/busy sharing."
        ) from exc
    return busy


def propose(ws: Workspace, meeting: Meeting) -> dict[str, Any]:
    if not 2000 <= meeting.day.year <= 2100:
        raise GoogleError(422, "bad_time", "Choose a date between 2000 and 2100.")
    local = datetime.combine(meeting.day, meeting.earliest)
    start = local.replace(tzinfo=CAIRO).astimezone(UTC)
    if (
        meeting.earliest.tzinfo
        or start <= datetime.now(UTC)
        or start.astimezone(CAIRO).replace(tzinfo=None) != local
        or local.replace(tzinfo=CAIRO, fold=1).utcoffset()
        != local.replace(tzinfo=CAIRO).utcoffset()
    ):
        raise GoogleError(422, "bad_time", "Choose a future, unambiguous Cairo time.")
    stop = min(
        start + timedelta(hours=8),
        datetime.combine(meeting.day + timedelta(days=1), time(), CAIRO).astimezone(UTC),
    )
    with ws.transaction() as conn:
        ws.check(conn, "availability")
    blocks = free(ws, meeting.guests, start, stop)
    duration = timedelta(minutes=meeting.minutes)
    while start + duration <= stop and any(start < b and start + duration > a for a, b in blocks):
        start += timedelta(minutes=15)
    if start + duration > stop:
        raise GoogleError(409, "busy", "No shared slot in the next eight hours today.")
    draft = uuid4()
    event = {
        "id": draft.hex,
        "summary": meeting.summary,
        "description": meeting.description,
        "attendees": [{"email": g} for g in meeting.guests],
        "start": {"dateTime": start.astimezone(CAIRO).isoformat(), "timeZone": CAIRO.key},
        "end": {
            "dateTime": (start + duration).astimezone(CAIRO).isoformat(),
            "timeZone": CAIRO.key,
        },
    }
    with ws.transaction() as conn:
        ws.check(conn, "draft_created")
        conn.execute(
            text("""INSERT INTO calendar_drafts
            (id,tenant_id,owner_id,session_id,generation,event)
            VALUES (:id,:tenant,:owner,:session,:gen,CAST(:event AS jsonb))"""),
            {
                "id": draft,
                "tenant": ws.ctx.tenant_id,
                "owner": ws.ctx.user_id,
                "session": ws.ctx.session_id,
                "gen": ws.access.generation,
                "event": json.dumps(event),
            },
        )
    return {"draft_id": str(draft), "organizer": ws.access.email, "event": event}


def approve(ws: Workspace, draft: UUID, *, check_only: bool = False) -> dict[str, str]:
    params = {"id": draft, "session": ws.ctx.session_id, "gen": ws.access.generation}
    with ws.transaction() as conn:
        ws.check(conn, "delivery_check" if check_only else "approval")
        row = conn.execute(
            text("""SELECT state,event FROM calendar_drafts
            WHERE id=:id AND session_id=:session AND generation=:gen
            AND (expires_at>now() OR state IN ('sending','sent'))"""),
            params,
        ).one_or_none()
    if not row or row.state == "failed":
        raise GoogleError(409, "invalid_draft", "Review a new proposal.")
    if row.state == "sent":
        return {"state": "sent", "id": draft.hex}
    event = row.event
    if row.state == "draft" and check_only:
        raise GoogleError(409, "not_sent", "Approval was not received. Review before approving.")
    if row.state == "draft":
        start = datetime.fromisoformat(event["start"]["dateTime"])
        end = datetime.fromisoformat(event["end"]["dateTime"])
        guests = [a["email"] for a in event["attendees"]]
        if start <= datetime.now(UTC) or any(
            a < end and b > start for a, b in free(ws, guests, start, end)
        ):
            raise GoogleError(409, "busy", "Availability changed. Review a new time.")
        with ws.transaction() as conn:
            ws.check(conn, "approved")
            claimed = conn.execute(
                text("""UPDATE calendar_drafts SET state='sending'
                WHERE id=:id AND session_id=:session AND generation=:gen AND state='draft'
                AND expires_at>now() RETURNING id"""),
                params,
            ).scalar()
            if not claimed:
                raise GoogleError(409, "draft_changed", "Draft expired or already processed.")
    try:
        result = (
            ws.request(EVENTS, event, sendUpdates="all")
            if row.state == "draft"
            else ws.request(EVENTS + "/" + draft.hex, distinguish_not_found=True)
        )
        if result.get("id") != draft.hex or result.get("status") == "cancelled":
            raise GoogleError(502, "unconfirmed", "Event unconfirmed.")
    except GoogleError as e:
        if row.state == "sending" and e.code == "not_found":
            # Keep the claim so retries can only look up the event, never insert it again.
            raise GoogleError(
                409,
                "not_created",
                "Google has no record of this event yet. Check again in a moment, or start over.",
            ) from e
        raise GoogleError(
            502, "unconfirmed", "Delivery unconfirmed. Check status before scheduling again."
        ) from e
    with ws.transaction() as conn:
        ws.check(conn, "event_confirmed")
        conn.execute(text("UPDATE calendar_drafts SET state='sent' WHERE id=:id"), params)
    return {"state": "sent", "id": draft.hex}
