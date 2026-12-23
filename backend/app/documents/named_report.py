"""Questions about what one named report says (plan PR 7, DOC-14 and TRP-06).

"What is the net sales figure in the quarterly sales report for Q3 2026?" asks for that
report's own figure. It must come from that report: the same kind of report, the same
period and the edition in force, among the documents the employee may open. The sales
register is another source and never stands in for it, and neither does last quarter's
report or a forecast with a similar title.

* ``asked`` finds the report a question names, in the words employees use;
* ``resolve`` picks it from titles and opening lines. A report that is absent and one the
  employee may not open end in the same refusal;
* ``plan`` answers a question for the report's sales total from the sentence that states
  it, without a model, when ``report_total`` is certain of exactly one. Other questions about
  the report go to the ordinary answer, which then searches that report only. When a report
  that could be another edition was too long or one too many to read, no edition is called the
  one in force: a sales figure is refused, and any other answer says so;
* ``compared`` puts the register's figure for the same period beside the report's.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.documents import checked, editions, financial_math
from app.documents.checked import Money, Plan, Said, Source, Span, Stated, Statement, Unread
from app.documents.report_total import Total, notes_on_figures, total, unqualified
from app.reporting.contracts import AbstentionCode, Period
from app.reporting.router import _MONTH_RE, _MONTHS, extract_periods

# -- the question ---------------------------------------------------------------------------

KIND = (
    r"(?:report|statement|commentary|memo(?:randum)?|presentation|deck|spreadsheet|workbook|"
    r"bulletin|review|newsletter|briefing)"
)
_SAY = (
    r"(?:say|state|show|report|publish|give|mention|quote|record|cite|list|put|claim|announce|"
    r"disclose|contain|present|note)"
)
_THE = r"(?:the|our|this|that|its|their|last|latest|company's|niletech's)"
# Up to six words of the name, none of which starts another phrase.
_NAME = (
    r"(?P<name>(?:(?!(?:a|an|in|into|by|from|to|and|or|with|for|as|of|on|at|is|was|did|does|do|"
    r"the|our|that|which|what|compare|against|versus|register|records?)\b)[\w&'\u2019/.-]+\s+){0,6}?)"
)
_AFTER = (
    r"(?P<after>(?:\s+(?:for|of|from|dated|covering|on)\s+(?:the\s+)?"
    rf"(?:q[1-4]\b|(?:first|second|third|fourth|1st|2nd|3rd|4th)\s+quarter|{_MONTH_RE}|20\d\d|"
    r"fy\s?\d+)(?:\s*,?\s*(?:of\s+)?(?:20\d\d|\d\d\b))?)?"
    r"(?:\s*,?\s*\(?v(?:er(?:sion)?)?\.?\s*\d+(?:\.\d+)*\)?)?)"
)
_FORMS = tuple(
    re.compile(pattern, re.I)
    for pattern in (
        # "according to the quarterly sales report", "mentioned in the Q3 report"
        rf"\b(?:according to|as per|per|based on|(?:stated|reported|listed|shown|published|"
        rf"mentioned|given|recorded|quoted|cited|named|printed|appearing|written|as)\s+(?:in|by)|in|from|by|"
        rf"inside|within)\s+(?:{_THE}\s+)+{_NAME}{KIND}\b{_AFTER}",
        rf"\b(?:according to|as per|(?:stated|reported|published|mentioned|given|shown)\s+"
        rf"(?:in|by))\s+{_NAME}{KIND}\b{_AFTER}",
        # "did the quarterly report publish", "what does our June report say"
        rf"\b(?:did|does|do|has|have|had)\s+(?:{_THE}\s+)+{_NAME}{KIND}{_AFTER}\s+{_SAY}(?:ed|d)?\b",
        # "the quarterly report states", "the June report's total"
        rf"\b(?:{_THE}\s+)+{_NAME}{KIND}(?:{_AFTER}\s+{_SAY}(?:s|es|d|ed)\b|['\u2019]s\b)",
        # "read the June management report and give its total"
        rf"\b(?:read|open|check|consult|look at|look in|go through|see|review)\s+(?:{_THE}\s+)+"
        rf"{_NAME}{KIND}\b{_AFTER}",
    )
)
_ADJECTIVE = {
    "quarterly": "quarter",
    "quarter": "quarter",
    "monthly": "month",
    "annual": "year",
    "yearly": "year",
}
_LATEST = re.compile(r"\b(?:latest|last|most recent|newest)\b", re.I)
_NOISE = checked.words(
    """
    actual and company current final for its last latest most new newest of official our own
    published recent s same that the their this
    """
)
_WORD = re.compile(r"[^\W_]+")
_SALES = re.compile(
    r"\b(?:sales|revenue|turnover)\b|\bhow much (?:did|do|have) we (?:sell|sold)\b", re.I
)
# A figure other than the report's own total for its own period.
_OTHER_FIGURE = re.compile(
    r"\b(?:targets?|forecast\w*|budget|growth|grew|increase\w*|decrease\w*|change\w*|percent\w*|%|"
    r"share|average|orders?|customers?|products?|sku|regions?|countr\w+|rep(?:s|resentatives?)?|"
    r"top|best|highest|lowest|largest|smallest|most|least|month|why|reason\w*|compare\w*|versus|"
    r"vs|units?|margin|profit|tax|by|per|each|breakdown|emea|europe|gulf|africa)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class Ask:
    words: frozenset[str]  # what kind of report: "sales", "management"
    kind: str  # "report", "memo"
    grain: str | None  # "quarter" for a quarterly report
    period: Period | None  # the period the report must be about
    figure: tuple[Period, ...]  # the periods the figure itself is asked for
    month: int | None  # a month without its year ("the June report")
    version: tuple[int, ...] | None
    latest: bool
    sales: bool  # asks about a sales figure
    total: bool  # and only for the report's total
    single: bool  # nothing else is asked in the same message


_DATED = re.compile(
    rf"\b(?:q[1-4]|20\d\d|{_MONTH_RE}|first|second|third|fourth|1st|2nd|3rd|4th|fy\s?\d+|"
    r"v(?:er(?:sion)?)?\.?\s*\d[\d.]*)\b",
    re.I,
)


def _period_of(text: str) -> Period | None:
    found = extract_periods(text)
    if len(found) == 1:
        return found[0]
    if not found and (year := re.search(r"\b(20\d\d)\b", text)):
        y = int(year[1])
        return Period(kind="range", start=date(y, 1, 1), end=date(y, 12, 31), label=str(y))
    return None


def asked(question: str) -> Ask | None:
    """The report the question names, or None. "The report" alone names none, and "give me
    a sales report" asks for one to be made."""

    text = " ".join(question.replace("_", " ").split())
    found = next((m for form in _FORMS for m in [form.search(text)] if m), None)
    if found is None:
        return None
    kind_word = re.search(rf"{KIND}(?=\W|$)", text[found.end("name") :], re.I)
    if kind_word is None:
        return None
    described = f"{found['name']} {found['after'] or ''}"
    version = re.search(r"\bv(?:er(?:sion)?)?\.?\s*(\d+(?:\.\d+)*)", described, re.I)
    own = _period_of(described)
    month = None
    if own is None and (bare := re.search(rf"\b({_MONTH_RE})\b", described, re.I)):
        month = _MONTHS[bare[1].lower()]
    words = [w.casefold() for w in _WORD.findall(_DATED.sub(" ", found["name"]))]
    grain = next((_ADJECTIVE[w] for w in words if w in _ADJECTIVE), None)
    rest = text[: found.start()] + " " + text[found.end() :]
    if own is None and month is None:
        # "Q3 2026 revenue according to the quarterly report": the report of that quarter.
        own = _period_of(rest)
    names = frozenset(w for w in words if w not in _NOISE and w not in _ADJECTIVE and len(w) > 1)
    if not (names or grain or own or month):
        return None
    questions = text.count("?") > 1 or bool(
        re.search(
            r"[,;.?]\s*(?:and|but|also)?\s*(?:what|who|how|why|when|does|do|did|is|are)\b",
            rest,
            re.I,
        )
        and re.search(r"\band\b", rest, re.I)
    )
    sales = bool(_SALES.search(rest) or (_SALES.search(found["name"]) and _figure(rest)))
    return Ask(
        words=names,
        kind=kind_word.group(0).casefold(),
        grain=grain,
        period=own,
        figure=tuple(extract_periods(rest)),
        month=month,
        version=tuple(int(n) for n in version[1].split(".")) if version else None,
        latest=bool(_LATEST.search(found.group(0))),
        sales=sales,
        total=sales and not _OTHER_FIGURE.search(rest),
        single=not questions,
    )


def _figure(rest: str) -> bool:
    return bool(re.search(r"\b(?:figures?|totals?|amounts?|numbers?|values?)\b", rest, re.I))


# "..., and does it match the order register?": a second question, for the register itself.
_REGISTER_TOO = re.compile(
    r"\s*[,;.?]?\s*\b(?:and\s+)?(?:does|do|did|is|are|how does)\s+(?:it|that|this|they|the figure|"
    r"these)\s+(?:match|agree|compare|equal|the same|consistent|in line|reconcile|tie)\w*\s*"
    r"(?:to|with|as|against)?\s*(?:the |our )?(?:order |sales |company )?"
    r"(?:register|records|database|order data|sales data|system)\s*\?*\s*$",
    re.I,
)


def split_register(question: str) -> tuple[str, str] | None:
    """The two questions of "what does the report say, and does it match the register?":
    the report's figure and the register's, each read from its own source with its own
    permission. None when the period to ask the register about is not named."""

    text = " ".join(question.split())
    second = _REGISTER_TOO.search(text)
    if second is None:
        return None
    first = text[: second.start()].rstrip(" ,;.?") + "?"
    ask = asked(first)
    if ask is None or not ask.total or ask.period is None:
        return None
    return first, register_question(ask.period)[0]


def register_question(period: Period) -> Said:
    """The question that the order register answers for the period of a report."""

    named = _named(period)
    return f"What were net sales in {named}?", f"كم بلغ صافي المبيعات في {named}؟"


def _named(period: Period) -> str:
    start = period.start
    if period.kind == "quarter":
        return f"Q{(start.month + 2) // 3} {start.year}"
    if period.kind == "month":
        return start.strftime("%B %Y")
    return period.label


# -- which report ---------------------------------------------------------------------------

# A title with one of these is another kind of report unless the question says it too.
_OTHER_KIND = checked.words(
    """
    africa branch budget channel commission customer customers draft emea europe example export
    flash forecast gulf online outlook partner pipeline plan planning preliminary product products
    projected projection refunds region regional regions returns sample store stores target targets
    template territory test training
    """
)
_PERIOD_LINE = re.compile(r"^[^\w\n]*(?:reporting )?period\W+(.{4,80})", re.I | re.M)


def _title_words(name: str) -> frozenset[str]:
    return frozenset(w.casefold() for w in _WORD.findall(re.sub(r"[_]+", " ", name)))


def candidates(ask: Ask, titles: dict[UUID, str], company: str = "") -> list[UUID]:
    """The readable documents whose title could name the report asked for, the undated and
    then the newest first, for when there are more than a scan reads. Their opening lines
    then settle the kind, the period and the edition."""

    out: list[tuple[date, tuple[int, ...], UUID]] = []
    for document_id, title in titles.items():
        name = checked.name_of(title)
        words = _title_words(name)
        if not ask.words <= words | _title_words(company) or (words & _OTHER_KIND) - ask.words:
            continue
        dated = _title_period(name)
        if dated is not None and not _fits(ask, dated, exact=False):
            continue
        if ask.kind in words or (ask.words and dated):
            end = dated.end if dated else date.max
            out.append((end, editions.title_version(name) or (), document_id))
    return [i for _, _, i in sorted(out, key=lambda c: (c[0], c[1], str(c[2])), reverse=True)]


def _title_period(name: str) -> Period | None:
    return _period_of(re.sub(r"[_]+", " ", name))


def _missed(
    ask: Ask, unread: tuple[Unread, ...], kept: list[Source], exact: bool, company: str
) -> list[Unread]:
    """The unread documents that could be the report asked for or another edition of it, as
    far as their titles tell: none of them was seen to be a draft, older or the same."""

    newest = max((d.end for s in kept if (d := _dated(s))), default=None)
    out = []
    for document in unread:
        name = document.name
        dated, version = _title_period(name), editions.title_version(name)
        if ask.kind not in _title_words(name) and document.dataset_bound:
            continue  # an extract of the register, not somebody's report
        if editions.title_set_aside(name) or (dated is not None and not _fits(ask, dated)):
            continue
        if ask.version is not None and version is not None and version != ask.version:
            continue
        if version is not None and any(
            _same_report(name, k.name) and version < (editions.title_version(k.name) or ())
            for k in kept
        ):
            continue  # an older version of the one that was read
        if exact and _more_words(ask, name, company):
            continue  # another report: the question names it less well than the one read
        if ask.latest and ask.period is None and dated and newest and dated.end < newest:
            continue
        out.append(document)
    return out


def _same_report(one: str, other: str) -> bool:
    """Whether two titles name one report for one period, apart from the version."""

    if editions.base_title(one) != editions.base_title(other):
        return False
    first, second = _title_period(one), _title_period(other)
    return first is not None and second is not None and first.start == second.start


def _more_words(ask: Ask, name: str, company: str) -> bool:
    """Whether a title says more than the name in the question ("... board copy")."""

    words = _title_words(_DATED.sub(" ", editions.base_title(name).replace("_", " ")))
    known = ask.words | _NOISE | _title_words(company) | {ask.kind, "quarter", "year", "fiscal"}
    return any(w not in known and w not in _ADJECTIVE and not w.isdecimal() for w in words)


def _is_kind(ask: Ask, source: Source) -> bool:
    """Whether the document calls itself that ("report"), in its title or its heading. A
    summary made from the sales register is not somebody's report unless its title says so."""

    if ask.kind in _title_words(source.name):
        return True
    heading = next((line for line in source.text.splitlines() if line.strip()), "")
    return ask.kind in _title_words(heading) and not source.dataset_bound


def _grain(period: Period) -> str:
    if period.kind in ("quarter", "month"):
        return period.kind
    days = (period.end - period.start).days
    return "year" if days > 360 else period.kind


def _fits(ask: Ask, dated: Period, *, exact: bool = True) -> bool:
    if ask.month is not None:
        return dated.kind == "month" and dated.start.month == ask.month
    if ask.period is None:
        return (
            ask.grain is None or _grain(dated) == ask.grain or (not exact and dated.kind == "range")
        )
    if (dated.start, dated.end) == (ask.period.start, ask.period.end):
        return ask.grain is None or _grain(dated) == ask.grain
    # The annual report also covers a quarter of its year, but it is not the quarter's report.
    inside = dated.start <= ask.period.start and ask.period.end <= dated.end
    return inside and (ask.grain == _grain(dated) or (ask.grain is None and not exact))


def _dated(source: Source) -> Period | None:
    """The period a report is about: its title's, else its heading's or "Period:" line's."""

    if (named := _title_period(source.name)) is not None:
        return named
    heading = next((line for line in source.text.splitlines() if line.strip()), "")
    if (named := _period_of(heading)) is not None:
        return named
    line = _PERIOD_LINE.search(source.text[:1500])
    if line is None:
        return None
    days = [editions.day(m) for m in re.findall(editions.DAY, line[1], re.I)]
    start, end = (days[0], days[1]) if len(days) == 2 else (None, None)
    if start and end and start < end:
        months = (end.year - start.year) * 12 + end.month - start.month + 1
        kind = {1: "month", 3: "quarter"}.get(months, "range")
        label = f"Q{(start.month + 2) // 3} {start.year}" if kind == "quarter" else str(start.year)
        return Period.model_validate({"kind": kind, "start": start, "end": end, "label": label})
    return _period_of(line[1])


def resolve(
    ask: Ask, sources: tuple[Source, ...], today: date
) -> tuple[list[Source], list[Source]]:
    """(the reports that match, older or withdrawn editions of them). More than one match
    means that the question does not say which."""

    matches: list[tuple[Source, Period | None]] = []
    for source in sources:
        if not _is_kind(ask, source):
            continue
        dated = _dated(source)
        if dated is None:
            if ask.period is None and ask.month is None and ask.grain is None:
                matches.append((source, None))
            continue
        if _fits(ask, dated):
            matches.append((source, dated))
    exact: list[tuple[Source, Period | None]] = [
        (s, d)
        for s, d in matches
        if d and ask.period and (d.start, d.end) == (ask.period.start, ask.period.end)
    ]
    matches = exact or matches
    if ask.version is not None:
        same = [(s, d) for s, d in matches if editions.edition(s).version == ask.version]
        return [s for s, _ in same], []
    periods = {s.document_id: (d.start, d.end) if d else None for s, d in matches}
    kept, aside = editions.standing(
        [s for s, _ in matches],
        today,
        key=lambda s: (editions.base_title(s.name), periods[s.document_id]),
    )
    if ask.latest and ask.period is None and len(kept) > 1:
        ends = {s.document_id: (periods[s.document_id] or (date.min, date.min))[1] for s in kept}
        newest = max(ends.values())
        kept = [s for s in kept if ends[s.document_id] == newest]
    return kept, aside


# -- the answer -----------------------------------------------------------------------------


def own_figures(name: str) -> Said:
    """Said with a figure from a separately written report: it is not the register's."""

    return (
        f'These figures are quoted from "{name}" as that report states them. They are '
        "not the company's sales records; ask for fulfilled sales for the period to see "
        "the authoritative figures.",
        f"هذه الأرقام منقولة من «{name}» كما وردت في التقرير، وليست من سجلات مبيعات الشركة."
        " اسأل عن المبيعات المنفذة في الفترة لعرض الأرقام المعتمدة.",
    )


DIFFERENT: Said = (
    "These reports state different figures for the same period, and nothing in them says which"
    " one stands.",
    "تذكر هذه التقارير أرقامًا مختلفة للفترة نفسها، ولا يوجد فيها ما يحدد الرقم المعتمد.",
)


UNREAD: Said = (
    "I did not read the requested source, so I cannot verify this.",
    "لم أقرأ المصدر المطلوب ولا يمكنني التحقق من ذلك.",
)
# Another edition may be among the documents that were not read.
INCOMPLETE: Said = (
    "I could not read every document that could be this report: one is too long or there are too"
    " many. Another edition may state a different figure, so I cannot say which one stands."
    " Please ask again with the report's full name, period and version.",
    "لم أتمكن من قراءة كل المستندات التي قد تكون هذا التقرير: أحدها طويل جدًا أو عددها كبير."
    " قد يذكر إصدار آخر رقمًا مختلفًا، لذلك لا يمكنني تحديد الرقم المعتمد. اسأل مرة أخرى مع ذكر"
    " اسم التقرير الكامل والفترة والإصدار.",
)
NOT_ALL_READ: Said = (
    "I could not read every document that could be this report whole, so another edition may say"
    " something else.",
    "لم أتمكن من قراءة كل المستندات التي قد تكون هذا التقرير كاملة، وقد يذكر إصدار آخر شيئًا"
    " مختلفًا.",
)


def plan(
    ask: Ask,
    scan: checked.Scan,
    today: date,
    question: str = "",
    company: str = "",
    *,
    compare: bool = False,
) -> Plan | None:
    """What to do about the named report. None leaves the question to the ordinary search:
    only for a report nobody asked a figure of, under a name that no title has."""

    kept, aside = resolve(ask, scan.sources, today)
    # The title that says no more than the question is the one it names.
    exact = [s for s in kept if not _more_words(ask, s.name, company)]
    missed = _missed(ask, scan.unread, kept, bool(exact), company)
    if missed:
        found = _incomplete(ask, kept, missed, whole=not scan.sources)
        if compare and found.refusal is None:
            found = replace(found, gaps=(*found.gaps, _not_compared(ask)))
        return found
    if not kept:
        if not ask.sales:
            return None
        return Plan(refusal=(AbstentionCode.NO_SOURCES, "unread_source", UNREAD))
    others: list[Source | Unread] = [s for s in kept if s not in exact] if exact else []
    others += [u for u in scan.unread if exact and _is_other(ask, u, company)]
    kept = exact or kept
    if len(kept) > 1 and not ask.sales:
        return Plan(only=tuple(s.document_id for s in kept))
    periods = [_dated(s) for s in kept]
    dated = periods[0]
    alike = dated is not None and all(
        p is not None and (p.start, p.end) == (dated.start, dated.end) for p in periods
    )
    if len(kept) > 1 and not (alike and exact):
        return _which(kept)
    stats = {
        "report": str(kept[0].document_id),
        "reports": len(kept),
        "set_aside": len(aside) + len(others),
    }
    # "Q2 revenue in the Q3 report": in the report, but not its own total.
    own_period = all(
        dated is not None and (p.start, p.end) == (dated.start, dated.end) for p in ask.figure
    )
    figures: list[Total] = []
    for source, period in zip(kept, periods, strict=True):
        stated = None
        if ask.total and ask.single and own_period:
            stated = total(source, period, question, company)
        if stated is None:
            told = _told(kept, periods, ask, company)
            return Plan(
                only=tuple(s.document_id for s in kept),
                stats=stats,
                gaps=(*told, *((_not_compared(ask),) if compare else ())),
                consulted=tuple(kept) if told else (),
            )
        figures.append(stated)
    notes = [own_figures(kept[0].name)]
    one = len({f.value for f in figures}) == 1
    if not one:
        notes.append(DIFFERENT)
    if asked_measure := _MEASURE.search(question):
        phrase = asked_measure.group(0).casefold()
        if label := next((f.label for f in figures if phrase.split()[0] not in f.label), None):
            notes.append(
                (
                    f"The report calls this figure \u201c{label}\u201d; it does not use the words"
                    f" \u201c{phrase}\u201d.",
                    f"يسمي التقرير هذا الرقم \u201c{label}\u201d ولا يستخدم عبارة"
                    f" \u201c{phrase}\u201d.",
                )
            )
    if len(aside) > MAX_ASIDE:
        first = [s.name for s in aside[:MAX_ASIDE]]
        more = len(aside) - MAX_ASIDE
        notes.append(
            (
                f"I did not use {', '.join(f'\u201c{t}\u201d' for t in first)} and {more} more:"
                " they are drafts, superseded, not yet in effect or older versions.",
                f"لم أستخدم {'، '.join(f'«{t}»' for t in first)} و{more} غيرها لأنها مسودات أو"
                " ملغاة أو لم يبدأ سريانها أو إصدارات أقدم.",
            )
        )
    else:
        notes += [
            (
                f"I did not use \u201c{s.name}\u201d: it is a draft, superseded, not yet in"
                " effect or an older version.",
                f"لم أستخدم «{s.name}» لأنه مسودة أو ملغى أو لم يبدأ سريانه أو إصدار أقدم.",
            )
            for s in aside
        ]
    if others:
        titles = [s.name for s in others[:MAX_TITLES]]
        notes.append(
            (
                f"I did not use {checked.joined([f'\u201c{t}\u201d' for t in titles])}: the name"
                " says more than your question does. Ask for it by its full name.",
                f"لم أستخدم {checked.joined_arabic([f'«{t}»' for t in titles])} لأن الاسم يختلف عما"
                " ورد في سؤالك. اذكر الاسم الكامل إذا كنت تقصده.",
            )
        )
    comparable = compare and one and dated is not None
    return Plan(
        (*_stated(figures, dated), *_basis(figures)),
        tuple(notes),
        gaps=(_not_compared(ask),) if compare and not comparable else (),
        stats=stats,
        consulted=(*kept, *aside, *others),
        stated=(
            Stated(figures[0].amount, figures[0].label, dated, figures[0].span.quote)
            if comparable and dated
            else None
        ),
    )


_MEASURE = re.compile(r"\b(?:net|gross)\s+(?:sales|revenues?|turnover)\b", re.I)


def _is_other(ask: Ask, document: Unread, company: str) -> bool:
    """Whether an unread document is one that is named beside the report as not used."""

    dated = _title_period(document.name)
    return (
        ask.kind in _title_words(document.name)
        and (dated is None or _fits(ask, dated))
        and _more_words(ask, document.name, company)
    )


def _incomplete(ask: Ask, kept: list[Source], missed: list[Unread], *, whole: bool) -> Plan:
    """The answer when a document that could be the report, or a newer edition of it, was
    left out of the scan."""

    dated = _title_period(missed[0].name)
    alone = whole and len(missed) == 1 and dated is not None
    if ask.sales and not (alone and ask.kind in _title_words(missed[0].name)):
        return Plan(
            refusal=(AbstentionCode.NO_SOURCES, "report_scan_incomplete", INCOMPLETE),
            consulted=(*kept, *missed),
        )
    # One long report and no other: its passages are searched, and the answer says that it
    # was not read whole.
    return Plan(
        only=(*(s.document_id for s in kept), *(u.document_id for u in missed)),
        gaps=(NOT_ALL_READ,),
        stats={"unread": len(missed)},
        consulted=(*kept, *missed),
    )


MAX_TITLES = 6
MAX_ASIDE = 3


def _which(kept: list[Source]) -> Plan:
    """Several reports match and the question does not say which one it means."""

    names = list(dict.fromkeys(s.name for s in kept))[:MAX_TITLES]
    return Plan(
        consulted=tuple(s for s in kept if s.name in names),
        refusal=(
            AbstentionCode.CLARIFICATION_NEEDED,
            "several_reports",
            (
                "Which report do you mean? You can open"
                f" {checked.joined([f'\u201c{n}\u201d' for n in names])}. Please ask again with its"
                " full name, period or version.",
                f"أي تقرير تقصد؟ يمكنك فتح {checked.joined_arabic([f'«{n}»' for n in names])}. اسأل"
                " مرة أخرى مع ذكر الاسم الكامل أو الفترة أو الإصدار.",
            ),
        ),
    )


def _note(span: Span) -> str:
    return " ".join(span.quote.replace("**", "").split())


def _on_figures(span: Span) -> Said:
    note = _note(span)
    return (
        f"The report says of its figures: \u201c{note}\u201d",
        f"يذكر التقرير عن أرقامه: \u201c{note}\u201d",
    )


def _basis(figures: list[Total]) -> list[Statement]:
    """What the report adds to its figures ("preliminary until the audit"), once each."""

    said = {_on_figures(span): span for figure in figures for span in figure.basis}
    return [
        Statement(english, (span,), arabic, facts=(_note(span),))
        for (english, arabic), span in said.items()
    ]


def _told(kept: list[Source], periods: list[Period | None], ask: Ask, company: str) -> list[Said]:
    """What the report says of its figures, when the model has to find the total: it may not
    see that sentence."""

    if not ask.total:
        return []
    spans = [
        span
        for source, period in zip(kept, periods, strict=True)
        for span in notes_on_figures(source, period, company)
    ]
    return list(dict.fromkeys(_on_figures(span) for span in spans))


def _stated(figures: list[Total], dated: Period | None) -> list[Statement]:
    """One sentence for each figure, with every copy of the report that states it."""

    when = f" for {_named(dated)}" if dated else ""
    when_arabic = f" عن {_named(dated)}" if dated else ""
    same: dict[tuple[Money, str], list[Total]] = {}
    for figure in figures:
        same.setdefault((figure.value, figure.label), []).append(figure)
    out = []
    for found in same.values():
        first = found[0]
        name, copies = first.span.source.name, len(found)
        # Copies with one title are one name; which copy says it is in the citations.
        titles = list(dict.fromkeys(f.span.source.name for f in found))[:MAX_TITLES]
        many = f" ({copies} copies)" if copies > 1 and len(titles) == 1 else ""
        many_arabic = f" (عدد النسخ {copies})" if many else ""
        shown = checked.joined([f"\u201c{t}\u201d" for t in titles]) if len(titles) > 1 else ""
        verb = "state" if shown or many else "states"
        listed = checked.joined_arabic([f"«{t}»" for t in titles])
        below = first.value[0] < 0
        out.append(
            Statement(
                f"{shown or f'\u201c{name}\u201d'}{many} {verb} {first.label} of"
                f" {first.amount}{when}{', a negative amount' if below else ''}.",
                tuple(f.span for f in found),
                f"يذكر {listed}{many_arabic} أن إجمالي المبيعات ({first.label}) هو"
                f" {first.amount}{when_arabic}{'، وهو مبلغ سالب' if below else ''}.",
                facts=(first.label,),
            )
        )
    return out


# -- beside the order register --------------------------------------------------------------

NOT_COMPARABLE: Said = (
    "I did not compare this figure with the order register: the report's figure is gross, and"
    " the register's sales are net.",
    "لم أقارن هذا الرقم بسجل الطلبات لأن رقم التقرير إجمالي قبل الخصومات، بينما مبيعات السجل"
    " صافية.",
)
BOTH_SOURCES: Said = (
    "The two figures come from separate sources: the report's is quoted as the report states it,"
    " and the register's is worked out from the company's fulfilled orders.",
    "الرقمان من مصدرين منفصلين: رقم التقرير منقول كما ورد فيه، ورقم السجل محسوب من الطلبات"
    " المنفذة للشركة.",
)


def _not_compared(ask: Ask) -> Said:
    assert ask.period is not None  # noqa: S101 - split_register asks for one
    return not_compared(ask.period)


def not_compared(period: Period) -> Said:
    """Said when the register's figure is not shown beside the report's, in the same words
    whatever the reason: no permission, no data for the period, or another currency."""

    english, arabic = register_question(period)
    return (
        "I could not compare this figure with the order register. To ask for the register's own"
        f" figure, use: \u201c{english}\u201d",
        f"لم أتمكن من مقارنة هذا الرقم بسجل الطلبات. للسؤال عن رقم السجل: «{arabic}»",
    )


def comparable(stated: Stated) -> bool:
    """Whether the report's figure is of the kind the register keeps: the company's actual
    sales. Gross sales are not, nor is an amount that the cited words call a forecast, a
    target or a part of the sales."""

    return not _gross(stated) and (not stated.quote or unqualified(stated.quote, stated.amount))


def _gross(stated: Stated) -> bool:
    return "gross" in stated.label.split()


def why_not(stated: Stated) -> Said:
    """Why the two figures are not compared. A gross figure is said to be one; every other
    reason is given in the same words."""

    return NOT_COMPARABLE if _gross(stated) else not_compared(stated.period)


def compared(stated: Stated, register: Decimal, currency: str) -> list[Said]:
    """The register's net sales for the report's period and how they stand to the report's
    figure, or nothing when the two are in different currencies."""

    if not comparable(stated):
        return []
    try:
        value, unit = checked.money(stated.amount)
    except financial_math.NotWorked:
        return []
    if unit != currency:
        return []
    named = _named(stated.period)
    shown = f"{currency} {register:,.2f}"
    if value == register:
        return [
            (
                f"The order register has net sales of {shown} for {named}: the same amount as the"
                " report.",
                f"صافي المبيعات في سجل الطلبات عن {named} هو {shown}، وهو مطابق لرقم التقرير.",
            )
        ]
    gap = f"{currency} {abs(value - register):,.2f}"
    less = register < value
    said = [
        (
            f"The order register has net sales of {shown} for {named}, which does not match the"
            f" report: the register is {gap} {'lower' if less else 'higher'}.",
            f"صافي المبيعات في سجل الطلبات عن {named} هو {shown}، وهو لا يطابق رقم التقرير:"
            f" رقم السجل {'أقل' if less else 'أعلى'} بمقدار {gap}.",
        )
    ]
    if "net" not in stated.label.split():
        said.append(
            (
                f"The report calls its figure \u201c{stated.label}\u201d and does not say whether"
                " it is net of discounts, so part of the difference may come from the definition.",
                f"يسمي التقرير رقمه \u201c{stated.label}\u201d ولا يذكر إن كان صافيًا بعد"
                " الخصومات، لذلك قد يرجع جزء من الفرق إلى التعريف.",
            )
        )
    return said
