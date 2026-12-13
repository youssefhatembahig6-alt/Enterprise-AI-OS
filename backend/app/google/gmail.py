"""Gmail API delivery of one approved message (ADR 0604 item 4).

``users.messages.send`` with ``userId=me`` and the base64url-encoded RFC 5322 bytes
built by ``app.actions.mail.build_message`` (stable Message-ID, Unicode headers, the
reviewed PDF bytes unchanged). One POST per attempt: httpx performs no automatic
retries and every phase has a bounded timeout. The outcome is classified so the outbox
never resends a message Google may have accepted:

* the request never left (connect error or connect timeout), or ``429`` -> ``NotSent``
* ``401`` / ``403``                        -> ``AuthFailed`` (definitive; reconnect)
* other ``4xx``                            -> ``Rejected`` (permanent)
* write/read timeout, broken connection, ``5xx`` or a ``200`` without an id
                                           -> ``Ambiguous`` (uncertain; never resent)
* ``200`` with ``id``                      -> accepted ("Accepted by Gmail")

Inbox receipt is a separate fact: ``gmail.send`` cannot read the mailbox, so there is no
reconciliation lookup for Gmail rows.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from typing import Protocol

import httpx

from app.actions.mail import Ambiguous, NotSent, Rejected


class AuthFailed(Exception):
    """Google refused the credentials or scope: nothing was sent; reconnect needed."""


_MESSAGE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)


@dataclass(frozen=True, slots=True)
class GmailAccepted:
    message_id: str


class GmailSender(Protocol):
    def send(self, message: EmailMessage, access_token: str) -> GmailAccepted: ...


def raw_message(message: EmailMessage) -> bytes:
    """The exact bytes sent (CRLF line endings, as for SMTP)."""

    return message.as_bytes(policy=SMTP_POLICY)


class HttpGmailSender:
    def __init__(
        self, endpoint: str, timeout: float = 15.0, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._endpoint = endpoint
        self._timeout = httpx.Timeout(timeout, connect=min(5.0, timeout))
        self._transport = transport

    def send(self, message: EmailMessage, access_token: str) -> GmailAccepted:
        raw = base64.urlsafe_b64encode(raw_message(message)).decode("ascii")
        try:
            with httpx.Client(
                timeout=self._timeout, transport=self._transport, follow_redirects=False
            ) as http:
                response = http.post(
                    self._endpoint,
                    json={"raw": raw},
                    headers={"Authorization": f"Bearer {access_token}"},
                )
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise NotSent(f"connect: {type(exc).__name__}") from exc
        except httpx.HTTPError as exc:
            # Bytes may have reached Google (write/read timeout, reset, protocol error).
            raise Ambiguous(type(exc).__name__) from exc
        status = response.status_code
        if status == 200:
            # Accepted only with a real Gmail id: a nonempty ASCII string. Anything else (no
            # body, null, a number, a list, other characters) may still mean Google took the
            # message, so it is ambiguous: the outbox marks it uncertain and never resends.
            try:
                body = response.json()
            except ValueError as exc:
                raise Ambiguous("200 without a JSON body") from exc
            message_id = body.get("id") if isinstance(body, dict) else None
            if not isinstance(message_id, str) or not _MESSAGE_ID.fullmatch(message_id):
                raise Ambiguous("200 without a valid message id")
            return GmailAccepted(message_id)
        if status == 429:
            raise NotSent("429 rate limited")
        if status in (401, 403):
            raise AuthFailed(str(status))
        if 400 <= status < 500:
            raise Rejected(f"gmail {status}")
        raise Ambiguous(f"gmail {status}")
