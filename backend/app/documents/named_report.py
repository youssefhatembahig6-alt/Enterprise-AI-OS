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
  it, without a model, when the report states exactly one. Other questions about the report
  go to the ordinary answer, which then searches that report only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.documents import checked, editions
from app.documents.checked import AMOUNT, Plan, Said, Source, Span, Statement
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
    the report's figure and the register's, each answered from its own source with its own
    permission. None when the period to ask the register about is not named."""

    text = " ".join(question.split())
    second = _REGISTER_TOO.search(text)
    if second is None:
        return None
    first = text[: second.start()].rstrip(" ,;.?") + "?"
    ask = asked(first)
    if ask is None or not ask.total or ask.period is None:
        return None
    return first, f"What were net sales in {_named(ask.period)}?"


def register_question_arabic(question: str) -> str:
    """The second question of ``split_register`` for an employee who asked in Arabic."""

    period = _period_of(question)
    return f"كم بلغ صافي المبيعات في {_named(period) if period else ''}؟"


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
    """The readable documents whose title could name the report asked for. Their opening
    lines then settle the kind, the period and the edition."""

    out = []
    for document_id, title in titles.items():
        name = checked.name_of(title)
        words = _title_words(name)
        if not ask.words <= words | _title_words(company) or (words & _OTHER_KIND) - ask.words:
            continue
        dated = _period_of(re.sub(r"[_]+", " ", name))
        if dated is not None and not _fits(ask, dated, exact=False):
            continue
        if ask.kind in words or (ask.words and dated):
            out.append(document_id)
    return out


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

    if (named := _period_of(re.sub(r"[_]+", " ", source.name))) is not None:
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


# -- the report's own total -----------------------------------------------------------------

_M = AMOUNT.pattern
_LABEL = r"(?:(?:total|overall|net|gross|fulfilled)\s+){0,3}(?:sales|revenue|turnover)(?:\s+total)?"
_STATED = re.compile(
    rf"\b(?P<label>{_LABEL})(?P<between>(?:(?!\d\.\s|[.!?]\s|\n\n)[^$€£]){{0,60}}?)(?P<amount>{_M})"
    r"(?!\s*(?:million|billion|thousand|mn|bn|[MKB]\b))",
    re.I,
)
_NOT_OWN = re.compile(
    r"\b(?:targets?|forecast\w*|budget\w*|plan\w*|compared|versus|vs|against|than|from|excluding|"
    r"of which|per|average|grew|growth|up|down|increase\w*|region|in the|gulf|emea|europe)\b|\|",
    re.I,
)
_ROW = re.compile(rf"^[^\w\n]*(?P<label>{_LABEL})\W*\|\s*(?P<amount>{_M})\s*(?:\||$)", re.I | re.M)


@dataclass(frozen=True, slots=True)
class Total:
    label: str
    amount: str
    span: Span


def total(source: Source, dated: Period | None) -> Total | None:
    """The one sales total the report states for its own period, or None when it states
    none, several, or only a rounded one."""

    found: dict[tuple[Decimal, str], Total] = {}
    text = source.text
    for match in [*_STATED.finditer(text), *_ROW.finditer(text)]:
        between = match.groupdict().get("between") or ""
        label = " ".join(match["label"].split()).casefold()
        if _NOT_OWN.search(between) or (
            (named := extract_periods(between))
            and dated
            and any((p.start, p.end) != (dated.start, dated.end) for p in named)
        ):
            continue
        before = text[max(0, match.start() - 24) : match.start()].casefold()
        if re.search(
            r"\b(?:target|forecast|budgeted|planned|expected|average)\s+(?:for\s+)?$", before
        ):
            continue
        amount = " ".join(match["amount"].split())
        if "." not in amount and "," not in amount and len(re.sub(r"\D", "", amount)) < 5:
            continue  # "$119" next to "M": a rounded or shortened figure
        start, end = _quoted(text, match.start(), match.end())
        found.setdefault(
            checked.money(amount), Total(label, amount, checked.trimmed(source, start, end))
        )
    whole = [t for t in found.values() if "total" in t.label or "overall" in t.label]
    options = whole or list(found.values())
    return options[0] if len(options) == 1 else None


def _quoted(text: str, start: int, end: int) -> tuple[int, int]:
    line = text.rfind("\n\n", 0, start)
    begin = line + 2 if line != -1 else 0
    stop = text.rfind(". ", begin, start)
    begin = stop + 2 if stop != -1 else max(begin, text.rfind("\n", 0, start) + 1)
    after = re.compile(r"\.(?=\s|$)|\n\n|$").search(text, end)
    finish = after.end() if after and after.group(0) == "." else after.start() if after else end
    return (begin, finish) if finish - begin <= 400 else (start, end)


REGISTER_NOT_READ: Said = (
    "This answer reads only the report. It does not check whether the figure matches the order"
    " register, whose own figure is a separate question.",
    "تعتمد هذه الإجابة على التقرير فقط، ولا تتحقق من مطابقة الرقم لسجل الطلبات، ورقم السجل سؤال"
    " منفصل.",
)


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


def plan(
    ask: Ask, scan: checked.Scan, today: date, question: str = "", company: str = ""
) -> Plan | None:
    """What to do about the named report. None leaves the question to the ordinary search:
    only for a report nobody asked a figure of, under a name that no title has."""

    kept, aside = resolve(ask, scan.sources, today)
    if not kept:
        if not ask.sales:
            return None
        return Plan(refusal=(AbstentionCode.NO_SOURCES, "unread_source", UNREAD))
    # The title that says no more than the question is the one it names.
    exact = [s for s in kept if not _more_words(ask, s.name, company)]
    others = [s for s in kept if s not in exact] if exact else []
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
    wanted = re.search(r"\b(net|gross)\s+(?:sales|revenue)\b", question, re.I)
    figures: list[Total] = []
    for source, period in zip(kept, periods, strict=True):
        stated = total(source, period) if ask.total and ask.single and own_period else None
        if stated is not None and wanted and wanted[1].casefold() not in stated.label.split():
            phrase = re.escape(wanted.group(0))
            if re.search(rf"\b{phrase}\b", source.text, re.I):
                stated = None  # the report has a figure by that name elsewhere
        if stated is None:
            return Plan(only=tuple(s.document_id for s in kept), stats=stats)
        figures.append(stated)
    out = _stated(figures, dated)
    notes = [own_figures(kept[0].name)]
    if len({checked.money(f.amount) for f in figures}) > 1:
        notes.append(DIFFERENT)
    if wanted and any(wanted[1].casefold() not in f.label.split() for f in figures):
        phrase, label = wanted.group(0).casefold(), figures[0].label
        notes.append(
            (
                f"The report calls this figure \u201c{label}\u201d; it does not use the words"
                f" \u201c{phrase}\u201d.",
                f"يسمي التقرير هذا الرقم \u201c{label}\u201d ولا يستخدم عبارة"
                f" \u201c{phrase}\u201d.",
            )
        )
    notes += [
        (
            f"I did not use \u201c{s.name}\u201d: it is a draft, superseded, not yet in effect or"
            " an older version.",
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
    return Plan(tuple(out), tuple(notes), stats=stats)


MAX_TITLES = 6


def _which(kept: list[Source]) -> Plan:
    """Several reports match and the question does not say which one it means."""

    names = list(dict.fromkeys(s.name for s in kept))[:MAX_TITLES]
    return Plan(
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
        )
    )


def _stated(figures: list[Total], dated: Period | None) -> list[Statement]:
    """One sentence for each figure, with every copy of the report that states it."""

    when = f" for {_named(dated)}" if dated else ""
    when_arabic = f" عن {_named(dated)}" if dated else ""
    same: dict[tuple[tuple[Decimal, str], str], list[Total]] = {}
    for figure in figures:
        same.setdefault((checked.money(figure.amount), figure.label), []).append(figure)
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
        out.append(
            Statement(
                f"{shown or f'\u201c{name}\u201d'}{many} {verb} {first.label} of"
                f" {first.amount}{when}.",
                tuple(f.span for f in found),
                f"يذكر {listed}{many_arabic} أن إجمالي المبيعات ({first.label}) هو"
                f" {first.amount}{when_arabic}.",
                facts=(first.label,),
            )
        )
    return out
