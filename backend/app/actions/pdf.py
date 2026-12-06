"""The PDF attachment of a verified sales report email (WeasyPrint, local template).

Everything in the PDF comes from the run's stored, published ``result``: title, period,
currency, the exact figures table (the cells' ``display`` strings), any published
narrative, the report definition, the verification label and the evidence references.
The figure is drawn from the same cells (``app.actions.figure``). Rendering runs no
database query, model call or GPU work and fetches nothing: the template and stylesheet
are local files, the fonts are installed in the image, the figure is embedded as a
``data:`` URI, and every other URL is refused.
"""

from __future__ import annotations

import base64
import hashlib
import html
import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from string import Template
from typing import Any

from app.actions.figure import FigureUnavailable, period_labels, render_figure

logger = logging.getLogger("eaios.actions")

TEMPLATES = Path(__file__).with_name("templates")
CONTENT_TYPE = "application/pdf"
MAX_BYTES = 5 * 1024 * 1024
FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,115}\.pdf$")

VERIFICATION_TEXT = {
    "figures_verified_narrative_dev_checked": (
        "Figures verified deterministically against the evidence; narrative sentences "
        "checked by the development checker."
    ),
    "figures_verified_sentences_calculated": (
        "Figures verified deterministically against the evidence; comparison sentences "
        "calculated from those figures by fixed rules."
    ),
    "figures_verified_structured_only": (
        "Figures verified deterministically against the evidence; no narrative is shown."
    ),
}


class PdfRenderError(Exception):
    """The PDF could not be produced from this result."""


@dataclass(frozen=True, slots=True)
class RenderedPdf:
    filename: str
    content: bytes
    sha256: str
    figure_labels: tuple[str, ...]  # every amount printed on the figure, for checks

    @property
    def size(self) -> int:
        return len(self.content)


def text_direction(value: str) -> str:
    """``rtl`` when the first strong character is right-to-left (Arabic, Hebrew)."""

    for ch in value:
        kind = unicodedata.bidirectional(ch)
        if kind in ("R", "AL"):
            return "rtl"
        if kind == "L":
            return "ltr"
    return "ltr"


def _dir(value: str) -> str:
    return 'dir="rtl"' if text_direction(value) == "rtl" else 'dir="ltr"'


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _cell(tag: str, value: str, cls: str = "") -> str:
    klass = f' class="{cls}"' if cls else ""
    return f"<{tag}{klass} {_dir(value)}>{_e(value)}</{tag}>"


def attachment_filename(result: dict[str, Any]) -> str:
    """An ASCII file name from the title, e.g. ``verified-report-q1-2026.pdf``; a title
    that is not in Latin script gets the generic name."""

    title = unicodedata.normalize("NFKD", str(result.get("title") or ""))
    if text_direction(title) == "rtl":
        return "verified-sales-report.pdf"
    ascii_title = title.encode("ascii", "ignore").decode()
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_title).strip("-").lower()[:90].strip("-")
    name = f"verified-report-{slug}.pdf" if slug else "verified-sales-report.pdf"
    return name if FILENAME_PATTERN.match(name) else "verified-sales-report.pdf"


def _isolated(text: str, labels: list[str]) -> str:
    """Escape ``text`` and wrap each period label in ``<bdi>`` so a right-to-left label
    keeps its own order inside an English sentence (and the reverse)."""

    names = sorted({x for x in labels if x}, key=len, reverse=True)
    if not names:
        return _e(text)
    pattern = re.compile("|".join(re.escape(x) for x in names))
    out, last = [], 0
    for match in pattern.finditer(text):
        out.append(_e(text[last : match.start()]))
        out.append(f"<bdi {_dir(match.group())}>{_e(match.group())}</bdi>")
        last = match.end()
    out.append(_e(text[last:]))
    return "".join(out)


def _figures_table(result: dict[str, Any]) -> str:
    columns = result["table"]["columns"]
    rows = result["table"]["rows"]
    periods = period_labels(result)
    by_period = [{c["column"]: str(c["display"]) for c in row} for row in rows]
    if result.get("analysis") and len(rows) > 6:
        # Many groups (products, months): one row each, so the table fits the page.
        head = '<th class="label">Group</th>' + "".join(
            _cell("th", str(c["label"]), "num") for c in columns
        )
        body = [
            "<tr>"
            + _cell("td", label, "metric")
            + "".join(_cell("td", values.get(c["key"], "\u2014"), "num") for c in columns)
            + "</tr>"
            for label, values in zip(periods, by_period, strict=True)
        ]
        return (
            '<table class="figures"><thead><tr>'
            + head
            + "</tr></thead><tbody>"
            + "".join(body)
            + "</tbody></table>"
        )
    head = '<th class="label">Measure</th>' + "".join(_cell("th", p, "num") for p in periods)
    body = []
    for column in columns:
        key, label = column["key"], str(column["label"])
        cells = "".join(_cell("td", values.get(key, "—"), "num") for values in by_period)
        body.append(f"<tr>{_cell('td', label, 'metric')}{cells}</tr>")
    return (
        '<table class="figures"><thead><tr>'
        + head
        + "</tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table>"
    )


def _figure(result: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
    try:
        rendered = render_figure(result, figure_number=1)
    except FigureUnavailable:
        return (
            '<p class="note">No figure: this report has no net, tax and gross sales columns '
            "to plot.</p>",
            (),
        )
    data = base64.b64encode(rendered.png).decode()
    caption = rendered.spec.caption
    alt = f"Chart. {caption}"
    return (
        f'<figure><img src="data:image/png;base64,{data}" alt="{_e(alt)}">'
        f'<figcaption dir="ltr">{_isolated(caption, list(rendered.spec.periods))}'
        "</figcaption></figure>",
        tuple(rendered.spec.labels()),
    )


def _narrative(result: dict[str, Any]) -> str:
    sentences = [str(s["text"]) for s in result.get("narrative") or [] if s.get("text")]
    if not sentences:
        return ""
    paragraphs = "".join(f'<p class="bidi" {_dir(s)}>{_e(s)}</p>' for s in sentences)
    return f'<h2>Summary</h2><div class="narrative">{paragraphs}</div>'


def _rows(pairs: list[tuple[str, str]], cls: str) -> str:
    body = "".join(f"<tr><th>{_e(k)}</th>{_cell('td', v)}</tr>" for k, v in pairs if v)
    return f'<table class="{cls}"><tbody>{body}</tbody></table>'


def _definition(result: dict[str, Any]) -> str:
    d = result["definition"]
    return _rows(
        [
            ("Date basis", str(d.get("date_basis") or "")),
            ("Included statuses", ", ".join(d.get("included_statuses") or [])),
            ("Excluded statuses", ", ".join(d.get("excluded_statuses") or []) or "none"),
            ("Currency", str(d.get("currency") or "")),
            ("Tax treatment", str(d.get("tax_treatment") or "")),
            ("Grain", str(d.get("grain") or "")),
        ],
        "definition",
    )


def _verification(result: dict[str, Any]) -> str:
    v = result["verification"]
    label = str(v.get("label") or "")
    pairs = [
        ("Label", label),
        ("Meaning", VERIFICATION_TEXT.get(label, "")),
        ("Figures", str(v.get("figures") or "")),
        ("Query semantics", str(v.get("query_semantics") or "")),
        ("Join multiplicity", str(v.get("join_multiplicity") or "")),
        ("Narrative", str(v.get("narrative") or "")),
        ("Inference mode", str(v.get("inference_mode") or "")),
    ]
    checker = v.get("checker")
    if isinstance(checker, dict):
        pairs.append(
            (
                "Checker",
                f"{checker.get('model')} ({checker.get('status')}, threshold "
                f"{checker.get('threshold')}, {checker.get('threshold_status')})",
            )
        )
    if v.get("inference_label"):
        pairs.append(("Inference label", str(v["inference_label"])))
    return _rows(pairs, "definition")


def _evidence(result: dict[str, Any]) -> str:
    evidence = [result["evidence"], *(result.get("more_evidence") or [])]
    periods = period_labels(result)
    if result.get("analysis") and len(evidence) == 2:
        periods = ["Grouped figures", "Totals"]
    elif len(periods) != len(evidence):
        periods = [""] * len(evidence)
    rows = "".join(
        "<tr>"
        + _cell("td", period)
        + f'<td class="mono">{_e(e.get("evidence_id", ""))}</td>'
        + f'<td class="mono">{_e(e.get("result_sha256", ""))}</td>'
        + f'<td class="mono">{_e(e.get("dataset_fingerprint", ""))}</td>'
        + "</tr>"
        for period, e in zip(periods, evidence, strict=True)
    )
    return (
        '<table class="evidence"><thead><tr><th class="label">Period</th>'
        '<th class="label">Evidence</th><th class="label">Result SHA-256</th>'
        '<th class="label">Dataset</th></tr></thead><tbody>' + rows + "</tbody></table>"
    )


def build_html(result: dict[str, Any], sender_name: str) -> tuple[str, tuple[str, ...]]:
    """The filled template and the figure's amount labels."""

    try:
        title = str(result["title"])
        currency = str(result["definition"]["currency"])
        periods = period_labels(result)
        if not result["table"]["rows"] or len(periods) != len(result["table"]["rows"]):
            raise ValueError("no rows")
        figures_table = _figures_table(result)
        definition = _definition(result)
        verification = _verification(result)
        evidence = _evidence(result)
    except (KeyError, TypeError, ValueError) as exc:
        raise PdfRenderError("not a verified report result") from exc
    figure, labels = _figure(result)
    v = result["verification"]
    inference = (
        f'<p class="meta"><span class="badge fake">{_e(v["inference_label"])}</span></p>'
        if v.get("inference_label")
        else ""
    )
    template = Template((TEMPLATES / "report.html").read_text(encoding="utf-8"))
    css = (TEMPLATES / "report.css").read_text(encoding="utf-8")
    unique = list(dict.fromkeys(periods))
    if result.get("analysis"):
        unique = [str((result.get("period") or {}).get("label") or "")]
    period_html = " compared with ".join(f"<bdi {_dir(p)}>{_e(p)}</bdi>" for p in unique)
    filled = template.substitute(
        title_text=_e(title),
        css=css,
        title=_e(title),
        title_dir=_dir(title),
        period=period_html,
        currency=_e(currency),
        verification_label=_e(v.get("label") or ""),
        inference_note=inference,
        figures_table=figures_table,
        figure=figure,
        narrative=_narrative(result),
        definition=definition,
        verification=verification,
        evidence=evidence,
        footer_note=_e(
            f"Prepared by Enterprise AI OS for {sender_name} from the published verified "
            "report. Sent only after their approval."
        ),
    )
    return filled, labels


def render_report_pdf(result: dict[str, Any], sender_name: str) -> RenderedPdf:
    """The attachment for a published verified report result."""

    try:
        from weasyprint import HTML  # noqa: PLC0415 - heavy import, only when rendering
        from weasyprint.urls import FatalURLFetchingError, URLFetcher  # noqa: PLC0415

        document, labels = build_html(result, sender_name)
        # Nothing is fetched while rendering: only the inline data: figure is allowed,
        # and any other URL stops the rendering instead of being skipped.
        fetcher = URLFetcher(
            allowed_protocols={"data"}, allow_redirects=False, fail_on_errors=True, timeout=1
        )
        content = HTML(string=document, base_url=None, url_fetcher=fetcher).write_pdf()
    except PdfRenderError:
        raise
    except FatalURLFetchingError as exc:  # a BaseException: a URL other than data:
        raise PdfRenderError("external resource refused") from exc
    except Exception as exc:  # Matplotlib, WeasyPrint or Pango failures of any kind
        logger.warning("report_pdf_failed", extra={"error": type(exc).__name__})
        raise PdfRenderError(type(exc).__name__) from exc
    if not content or not content.startswith(b"%PDF-"):
        raise PdfRenderError("no PDF produced")
    if len(content) > MAX_BYTES:
        raise PdfRenderError("PDF too large")
    return RenderedPdf(
        attachment_filename(result), content, hashlib.sha256(content).hexdigest(), labels
    )
