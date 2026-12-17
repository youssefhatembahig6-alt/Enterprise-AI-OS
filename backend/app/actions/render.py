"""Turn a published, verified report into an email draft, and hash drafts.

A draft is a short, editable message plus a PDF attachment (``app.actions.pdf``) that
carries the exact figures. Both are built only from the run's stored, verified
``result`` (typed table cells, checked narrative, verification label and evidence
references). Nothing from retrieved documents or model output outside that published
result is used, and recipients are never taken from content.

``render_report`` (the long plain-text body with every figure) is what drafts created
before PDF attachments carried; it is kept for reference and tests of that format.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID


class UnsupportedSource(Exception):
    """The run is not a published verified report this version can turn into email."""


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def source_sha256(result: dict[str, Any]) -> str:
    """Hash of the exact published result the draft was built from."""

    return hashlib.sha256(canonical_json(result)).hexdigest()


def draft_sha256(
    *,
    tenant_id: UUID,
    action_id: UUID,
    version: int,
    recipient_user_id: UUID,
    recipient_email: str,
    subject: str,
    body: str,
    source_sha: str,
    attachment_sha: str | None = None,
    attachment_filename: str | None = None,
    provider: str | None = None,
    sender_email: str | None = None,
    connection_generation: int | None = None,
) -> str:
    """Hash binding everything a send depends on. An approval names this value, so a
    change to any field (even by a direct database edit) invalidates it.

    A version with a PDF attachment also binds its file name and SHA-256. A version
    without one (created before attachments existed) hashes exactly as it always did, so
    its stored hash still verifies."""

    fields: dict[str, Any] = {
        "tenant_id": str(tenant_id),
        "action_id": str(action_id),
        "version": version,
        "recipient_user_id": str(recipient_user_id),
        "recipient_email": recipient_email,
        "subject": subject,
        "body": body,
        "source_sha256": source_sha,
    }
    if (attachment_sha is None) != (attachment_filename is None):
        raise ValueError("attachment file name and digest go together")
    if attachment_sha is not None:
        fields["attachment"] = {
            "filename": attachment_filename,
            "sha256": attachment_sha,
            "content_type": "application/pdf",
        }
    # ADR 0604: a Gmail version binds the provider, the connected sender address and the
    # connection generation; an unbound version (None) hashes exactly as before.
    if provider is not None:
        if sender_email is None or connection_generation is None:
            raise ValueError("a provider needs its sender and connection generation")
        fields["delivery"] = {
            "provider": provider,
            "sender_email": sender_email,
            "connection_generation": connection_generation,
        }
    return hashlib.sha256(canonical_json(fields)).hexdigest()


def report_subject(result: dict[str, Any]) -> str:
    try:
        title = str(result["title"])
    except (KeyError, TypeError) as exc:
        raise UnsupportedSource("not a verified report result") from exc
    return f"Verified report: {title}"[:200].replace("\r", " ").replace("\n", " ")


def render_short_email(
    result: dict[str, Any], sender_name: str, attachment_filename: str
) -> tuple[str, str]:
    """Subject and a short, editable body that introduces the attached PDF.

    The body names the report, its period and its verification label, and leaves every
    figure to the attachment, so an edit to the message cannot change a reported number.
    """

    try:
        title = str(result["title"])
        rows = result["table"]["rows"]
        labels = result["table"].get("row_labels") or [
            (result.get("period") or {}).get("label") or "the reported period"
        ]
        currency = str(result["definition"]["currency"])
        verification = str(result["verification"]["label"])
        if not rows:
            raise ValueError("no rows")
    except (KeyError, TypeError, ValueError) as exc:
        raise UnsupportedSource("not a verified report result") from exc
    periods = " compared with ".join(str(x) for x in dict.fromkeys(labels))
    if result.get("analysis"):  # a planned analysis: its rows are groups, not periods
        periods = str((result.get("period") or {}).get("label") or periods)
    lines = [
        "Hello,",
        "",
        f'Attached is the verified sales report "{title}" ({periods}, {currency}).',
        "The PDF holds the exact figures, a chart, the report definition and the evidence"
        " references.",
        "",
        f"Verification: {verification}",
    ]
    if result["verification"].get("inference_label"):
        lines.append(str(result["verification"]["inference_label"]))
    lines += [
        f"Attachment: {attachment_filename}",
        "",
        f"Prepared by Enterprise AI OS for {sender_name}. Sent only after their approval.",
    ]
    return report_subject(result), "\n".join(lines)


def render_report(result: dict[str, Any], sender_name: str) -> tuple[str, str]:
    """Subject and plain-text body for a verified sales report result."""

    try:
        title = str(result["title"])
        columns = result["table"]["columns"]
        rows = result["table"]["rows"]
        periods = result["table"].get("row_labels") or [None] * len(rows)
        definition = result["definition"]
        verification = result["verification"]
        evidence = [result["evidence"], *(result.get("more_evidence") or [])]
        if not rows or len(periods) != len(rows):
            raise ValueError("no rows")
    except (KeyError, TypeError, ValueError) as exc:
        raise UnsupportedSource("not a verified report result") from exc

    labels = {c["key"]: c["label"] for c in columns}
    width = max(len(label) for label in labels.values())
    lines = [f"{title}", "", "Verified figures:"]
    for period, cells in zip(periods, rows, strict=True):
        if period:
            lines.append(f"  {period}")
        for cell in cells:
            lines.append(
                f"  {labels.get(cell['column'], cell['column']).ljust(width)}  {cell['display']}"
            )
    narrative = [s["text"] for s in result.get("narrative") or [] if s.get("text")]
    if narrative:
        lines += ["", "Summary:"]
        lines += [f"  {sentence}" for sentence in narrative]
    lines += [
        "",
        "Definition:",
        f"  Date basis: {definition.get('date_basis')}",
        f"  Included statuses: {', '.join(definition.get('included_statuses') or [])}",
        f"  Currency: {definition.get('currency')}",
        f"  Tax treatment: {definition.get('tax_treatment')}",
        "",
        f"Verification: {verification.get('label')}",
    ]
    if verification.get("inference_label"):
        lines.append(f"  {verification['inference_label']}")
    lines += [
        *(
            f"Evidence: {e.get('evidence_id')} (result sha256 {e.get('result_sha256')})"
            for e in evidence
        ),
        f"Dataset: {evidence[0].get('dataset_fingerprint')}",
        "",
        f"Prepared by Enterprise AI OS for {sender_name}. Sent only after their approval.",
    ]
    subject = f"Verified report: {title}"[:200].replace("\r", " ").replace("\n", " ")
    return subject, "\n".join(lines)


# -- ADR 0604 item 5: a cited Google Drive answer ---------------------------------------

DOCUMENT_ANSWER_NOTICE = (
    "This is a document answer from cited Google Drive PDFs, checked against the quoted"
    " passages. It is not a verified database report."
)


def _one_line(value: str, limit: int) -> str:
    return " ".join(str(value).split())[:limit]


def render_document_email(result: dict[str, Any], sender_name: str) -> tuple[str, str]:
    """Subject and short plain-text body of a cited Drive answer: the cited sentences and
    the file names and pages they come from. No attachment, link or access token."""

    try:
        answer = list(result["answer"])
        citations = {str(c["citation_id"]): c for c in result["citations"]}
    except (KeyError, TypeError) as exc:
        raise UnsupportedSource("not a document answer") from exc
    if not answer or not citations:
        raise UnsupportedSource("an answer without citations")
    titles: list[str] = []
    for c in citations.values():
        title = _one_line(c.get("title") or "Document", 120)
        if title not in titles:
            titles.append(title)
    subject = _one_line("Answer from " + ", ".join(titles), 180) or "Document answer"
    lines = [f"Shared by {_one_line(sender_name, 120)}.", "", DOCUMENT_ANSWER_NOTICE, ""]
    for sentence in answer:
        refs = [f"[{c}]" for c in sentence.get("citations") or [] if c in citations]
        lines.append(f"{_one_line(sentence.get('text') or '', 2000)} {' '.join(refs)}".strip())
    lines += ["", "Sources:"]
    for cid, c in citations.items():
        page = c.get("page")
        where = f", page {int(page)}" if isinstance(page, int) else ""
        lines.append(f"[{cid}] {_one_line(c.get('title') or 'Document', 200)}{where}")
    return subject, "\n".join(lines) + "\n"
