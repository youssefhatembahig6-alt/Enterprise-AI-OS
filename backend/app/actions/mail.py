"""Reviewed MIME messages and provider delivery outcomes."""

from __future__ import annotations

from dataclasses import dataclass
from email.message import EmailMessage


class NotSent(Exception):
    """Definitely not accepted; may be retried with the same Message-ID."""


class Rejected(Exception):
    """Permanently refused by the server (5xx before acceptance)."""


class Ambiguous(Exception):
    """The server may have accepted the message; reconciliation is required."""


@dataclass(frozen=True, slots=True)
class MailAttachment:
    """The exact reviewed bytes of a draft's PDF, sent as ``application/pdf``."""

    filename: str
    content: bytes


def build_message(
    *,
    sender: str,
    recipient: str,
    subject: str,
    body: str,
    message_id: str,
    attachment: MailAttachment | None = None,
) -> EmailMessage:
    """The message for one send. With an attachment it is ``multipart/mixed``: the text
    body, then the PDF bytes unchanged (base64 transfer encoding)."""

    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    message["Message-ID"] = message_id
    message["Auto-Submitted"] = "auto-generated"
    message["X-EAIOS-Approved"] = "human-approved"
    message.set_content(body)
    if attachment is not None:
        message.add_attachment(
            attachment.content,
            maintype="application",
            subtype="pdf",
            filename=attachment.filename,
        )
    return message
