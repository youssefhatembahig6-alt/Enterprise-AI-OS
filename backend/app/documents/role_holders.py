"""Who holds a named role, from every document that says so (plan PR 7, EXE-09).

"Who is our CFO?" has one answer only when the documents agree. This reads every
assignment of the role in the documents the employee may open: a labelled line ("Chief
Financial Officer: A B, Dubai office"), a sentence ("A B was appointed CFO", "our CFO,
A B") or a table row. Different people are all shown, each with the passage that names
them. Someone is left out only when a document in force says that they no longer hold the
role, or names their successor, with a date that has passed; or when the page that names
them is a draft or an older edition of the same record. A better search score, a later
upload or a second mention never decides.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from functools import cache
from itertools import islice

from app.documents import checked, editions
from app.documents.checked import Plan, Said, Source, Span, Statement


@dataclass(frozen=True, slots=True)
class Role:
    title: str
    arabic: str
    written: str  # how documents write it, as a Python and PostgreSQL regular expression
    asked: str  # how employees ask for it


_CFO = r"chief financ(?:ial|e) officer|cfo"
ROLES = (
    Role(
        "Chief Executive Officer",
        "الرئيس التنفيذي",
        r"chief executive officer|ceo",
        r"chief executive(?: officer)?|ceo",
    ),
    Role("Chief Financial Officer", "المدير المالي", _CFO, rf"{_CFO}|financ(?:e|ial) chief"),
    Role(
        "Chief Operating Officer",
        "مدير العمليات",
        r"chief operati(?:ng|ons) officer|coo",
        r"chief operati(?:ng|ons) officer|coo|operations chief",
    ),
    Role(
        "Chief Technology Officer",
        "مدير التكنولوجيا",
        r"chief technology officer|cto",
        r"chief technology officer|cto|technology chief",
    ),
    Role(
        "Chief Information Officer",
        "مدير المعلومات",
        r"chief information officer|cio",
        r"chief information officer|cio",
    ),
    Role(
        "Chief Marketing Officer",
        "مدير التسويق",
        r"chief marketing officer|cmo",
        r"chief marketing officer|cmo|marketing chief",
    ),
    Role(
        "Chief Human Resources Officer",
        "مدير الموارد البشرية",
        r"chief (?:human resources|people|hr) officer|chro",
        r"chief (?:human resources|people|hr) officer|chro|hr chief",
    ),
    Role(
        "Finance Director",
        "المدير المالي",
        r"financ(?:e|ial) director|director of finance",
        r"financ(?:e|ial) director|director of finance",
    ),
    Role(
        "Finance Manager",
        "المدير المالي",
        r"financ(?:e|ial) manager",
        r"financ(?:e|ial) manager",
    ),
)
# The Arabic title for a CFO is also a finance manager's, and an English reading of it is
# often "financial manager". No holder under the words asked: the other finance titles.
_FINANCE = ("Chief Financial Officer", "Finance Director", "Finance Manager")

_PLAIN = checked.words(
    """
    a about according agree agreed agreeing agreement all an and any are as at available can
    company conflict conflicting conflicts consistent contradict contradiction contradictions
    contradictory could current currently differ different disagree disagreement discrepancy do
    document documentation documents does file files find for from give has have he her hold
    holder holding holds how in inconsistency inconsistent is it know listed many match matching
    me mention mentioned more name named names niletech now of on one or our over papers people
    person please position post present records regarding register role s say says serves serving
    she show source sources stated states tell than that the their there these they this title to
    today two us was we what which who whom whose with work works would you your
    """
)
_RECORDS = r"(?:records?|documents?|files?|sources?|papers|documentation)"
_AGREE = re.compile(
    rf"\b{_RECORDS}\b.*\b(?:agree\w*|consistent|match\w*|conflict\w*|disagree\w*|contradict\w*|"
    rf"differ\w*|inconsisten\w*|same)\b|\b(?:conflict\w*|disagree\w*|contradict\w*|"
    rf"inconsisten\w*|discrepanc\w*)\b.*\b(?:about|on|over|regarding)\b",
    re.I,
)
_DIFFER = re.compile(
    r"\b(?:conflict\w*|disagree\w*|contradict\w*|differ\w*|inconsisten\w*|discrepanc\w*)\b", re.I
)
_WHO = re.compile(
    r"\bwho(?:m|se)?\b|\bname\b|\bhow many\b|\bmore than one\b|\bwhich (?:person|people)\b", re.I
)
_WORD = re.compile(r"[^\W_]+")


@dataclass(frozen=True, slots=True)
class Ask:
    role: Role
    agree: bool = False  # asks whether the records agree, not only for the name
    differ: bool = False  # and asks it as "do they conflict?"


def asked(question: str) -> Ask | None:
    """The role, when the question only asks who holds it now. A past holder, one office's
    holder, a duty of the role or another company is a different question."""

    text = " ".join(question.replace("\u2019", "'").split())
    if text.count("?") > 1:
        return None
    for role in ROLES:
        found = re.search(rf"\b(?:{role.asked})(?:s|es)?\b", text, re.I)
        if found is None:
            continue
        rest = text[: found.start()] + " " + text[found.end() :]
        rest = re.sub(rf"\(?\b(?:{role.asked})\b\)?", " ", rest, flags=re.I)
        if {w.casefold() for w in _WORD.findall(rest)} - _PLAIN:
            return None
        agree = bool(_AGREE.search(text))
        if not (agree or _WHO.search(rest)) or re.search(r"\bwas\b", rest, re.I):
            return None
        return Ask(role, agree, agree and bool(_DIFFER.search(text)))
    return None


def patterns(ask: Ask) -> tuple[str, ...]:
    return (rf"\m({_family(ask.role).replace('(?:', '(')})\M",)


def _family(role: Role) -> str:
    if role.title in _FINANCE:
        return "|".join(r.written for r in ROLES if r.title in _FINANCE)
    return role.written


# -- assignments ----------------------------------------------------------------------------

# Each further part starts with a capital or a mark, so a word is read in one way only and a
# long one costs no more than its length.
_LOW = r"a-z\u00df-\u00f6\u00f8-\u00ff"
_CAP = r"A-Z\u00c0-\u00d6\u00d8-\u00de"
_NAME_WORD = rf"[{_CAP}][{_LOW}]*(?:['\u2019-]?[{_CAP}][{_LOW}]*|['\u2019-][{_LOW}]+)*"
_NAME = (
    rf"(?:(?:Mr|Mrs|Ms|Dr|Eng|Prof)\.?\s+)?(?P<name>{_NAME_WORD}"
    rf"(?:\s+(?:(?:al|el|bin|ibn|bint|abu|de|van|von)[\s-])?{_NAME_WORD}){{1,3}})"
)
_ARABIC_NAME = r"(?P<name>[\u0621-\u064a]{2,}(?:[ \t]+[\u0621-\u064a]{2,}){1,3})"
# Capitalised words beside a role that are not part of anyone's name.
_NOT_NAME = checked.words(
    """
    Accounting Acting Alexandria Approval Approved Approver April August Board Budget CEO CFO CHRO
    CIO CMO COO CTO Cairo Chief
    Committee Company Contact Current December Department Deputy Director Dubai Effective
    Executive February Finance Financial Former Friday Group Head Human Interim January July June
    Lead Legal Manager March Marketing May Member Monday Name November October Office Officer
    Operating Operations Owner People Previous Procurement Reports Resources Riyadh Role Sales
    Saturday Section Senior September Sunday Synthetic Team Technology The This Thursday Title
    Tuesday Vacant Vice Wednesday
    """
)
# Each of these counts only beside this role or this person: a CFO "formerly at" a bank, or one
# who "recommended" a vendor, holds the role.
_WAS = re.compile(
    r"\b(?:former|formerly|ex|previous|previously|outgoing|past|once|was|were|no longer)[\s-]+"
    r"(?:(?:the|our|its|a|as|acting|interim|company(?:['\u2019]s)?)\s+)*$",
    re.I,
)
_LEFT = re.compile(
    r"\b(?<!\ba )(?<!\bthe )(?:resign(?:ed|s)|retire[ds]|step(?:ped|s) down|departed|ceased|"
    r"left (?:the (?:company|firm|role|post|position)|office)|no longer)\b",
    re.I,
)
_UNTIL = re.compile(rf"\buntil\W+(?:the end of\W+)?({editions.DAY})", re.I)
_BEGINS = (
    rf"(?:with effect from|effective(?: from)?|from|starting|as of|as from)\W+({editions.DAY})"
)
_BEGINS_AFTER = re.compile(rf"\W*(?:[^.;,\n]{{0,40}},\s*)?{_BEGINS}", re.I)
_BEGINS_BEFORE = re.compile(rf"\b{_BEGINS}\W*$", re.I)
_NOT_YET = re.compile(
    r"\b(?:proposed|nominee|nominated|candidate|designate|incoming|will (?:be|become|take)|"
    r"to be appointed|shortlist\w*|recommended|future|next)\b",
    re.I,
)
_ACTING = re.compile(r"\b(?:acting|interim)\s+$", re.I)
_ACTING_AFTER = re.compile(r"\W{0,3}(?:acting|interim)\b", re.I)
# "Deputy CFO", "Acme's CFO" and "CFO of Acme" are other posts.
_OTHER_POST = re.compile(
    r"\b(?:deputy|assistant|associate|vice|regional|junior)[\s-]+$|"
    r"\b(?!(?:niletech|company|group|firm)\b)\w+['\u2019]s\s+(?:(?:new|former|current)\s+)?$",
    re.I,
)
_ELSEWHERE = re.compile(
    r"\)?\s+(?i:of|at|for)\s+(?!(?i:(?:the\s+)?(?:company|group|firm|niletech))\b)[A-Z]"
)
_DATE = re.compile(editions.DAY, re.I)


@dataclass(frozen=True, slots=True)
class Holder:
    name: str
    role: Role
    title: str  # the role as this passage writes it
    span: Span
    place: str = ""  # "Dubai office": what the line adds to the name
    past: bool = False  # the passage itself speaks of an earlier holder
    ended: bool = False  # and gives the day it ended, which has passed
    pending: bool = False
    acting: bool = False


def _valid(name: str) -> bool:
    words = name.split()
    return 2 <= len(words) <= 5 and not any(w in _NOT_NAME for w in words)


def person(name: str) -> str:
    """One person's name however it is spaced or hyphenated ("Al-Mansoori", "AlMansoori")."""

    return re.sub(r"[^\w]+", "", name).casefold()


# "our CFO's assistant", "the CFO delegate": someone else.
_ITSELF = (
    r"(?!['\u2019]s\b|[ -](?i:assistant|office|delegate|deputy|designate|elect|nominee|candidate|"
    r"team)\b)"
)
_LEAD = (
    r"(?i:(?:the|our|its|new|current|acting|interim|company(?:['\u2019]s)?|"
    r"niletech(?:['\u2019]s)?)\s+)*"
)


@cache
def _forms(role: Role) -> tuple[re.Pattern[str], ...]:
    title = rf"(?P<title>(?i:{role.written}))(?:\s*\((?i:{role.written})\))?"
    lead = _LEAD
    only = rf"\b{_ITSELF}"
    return (
        # "- **Chief Financial Officer:** A B, Dubai office."
        re.compile(
            rf"^[ \t>*\u2022-]*(?i:acting |interim )?{title}\**\s*[:\u2013\u2014-]\s*\**\s*{_NAME}",
            re.M,
        ),
        # "| Chief Financial Officer | A B | Dubai |"
        re.compile(rf"^[^\w\n]*{title}\**\s*\|\s*\**{_NAME}\**\s*(?=\||$)", re.M),
        re.compile(rf"(?:^|\|)[ \t*]*{_NAME}\**\s*\|\s*\**{title}\**\s*(?=\||$)", re.M),
        # "A B is our CFO", "A B was appointed CFO", "A B serves as Chief Financial Officer"
        re.compile(
            rf"\b{_NAME}(?:,\s[^,.;\n]{{2,60}},)?\s+(?i:is|was|has been|serves|became|becomes|"
            rf"will be|will become|took over|takes over|joined)\s+(?i:no longer\s+)?"
            rf"(?i:(?:appointed|named|made|confirmed|promoted|proposed|nominated)\s+)?(?i:(?:as|to)\s+)?{lead}{title}{only}"
        ),
        # "A B, Chief Financial Officer" and "A B (CFO)"
        re.compile(rf"\b{_NAME}\s*(?:,|\(|\u2013|\u2014)\s*{lead}{title}{only}"),
        # "A B resigned as CFO"
        re.compile(
            rf"\b{_NAME}\s+(?i:(?:has |had )?(?:resign(?:ed|s)|retire[ds]|step(?:ped|s) down)\s+"
            rf"(?:as|from (?:the |his |her |their )?(?:role|post|position) (?:of|as))\s+)"
            rf"{lead}{title}{only}"
        ),
        # "our CFO, A B," and "Chief Financial Officer A B"
        re.compile(rf"\b{title}\s*,?\s+{_NAME}\b"),
    )


@cache
def _arabic_form(role: Role) -> re.Pattern[str]:
    label = rf"^[ \t>*\u2022-]*(?P<title>{role.arabic})\**\s*[:\u2013-]\s*\**\s*"
    return re.compile(label + _ARABIC_NAME, re.M)


_PLACE = re.compile(r"\s*,\s*([A-Z][\w -]{2,38}?)(?=[.;,|\n]|$)")
_REPLACED = re.compile(
    rf"\b(?P<new>{_NAME_WORD}(?:\s+{_NAME_WORD}){{1,3}})\s+(?:has\s+)?"
    rf"(?:replaced|replaces|succeeded|succeeds|took over from|takes over from)\s+"
    rf"(?P<old>{_NAME_WORD}(?:\s+{_NAME_WORD}){{1,3}})"
)


MAX_LINE = 400
_END = re.compile(r"\.(?=\s|$)|\n")


def _line(text: str, start: int, end: int) -> tuple[int, int]:
    """The sentence around a match, or the list entry's first sentence."""

    low, high = max(0, start - MAX_LINE), min(len(text), end + MAX_LINE)
    begin = max(low, text.rfind("\n", low, start) + 1)
    stop = max(text.rfind(". ", begin, start), text.rfind("; ", begin, start))
    begin = stop + 2 if stop != -1 else begin
    after = _END.search(text, end, high)
    finish = high if after is None else after.end() if after.group(0) == "." else after.start()
    return begin, max(end, min(finish, begin + MAX_LINE))


MAX_MENTIONS = 1000  # of one role in one way of writing it, in one document
_OTHERS = re.compile(
    r"\b(?:company|customer|client|vendor|supplier|organi[sz]ation|partner|account|employer)\b",
    re.I,
)


def _of_others(text: str) -> list[tuple[int, int]]:
    """The tables about other companies' people: a customer contact list has many CFOs."""

    out: list[tuple[int, int]] = []
    offset, inside, foreign = 0, False, False
    for line in text.splitlines(keepends=True) if "|" in text else ():
        start, offset = offset, offset + len(line)
        if "|" not in line:
            inside = False
            continue
        if not inside:
            inside, foreign = True, bool(_OTHERS.search(line))
        if foreign:
            out.append((start, offset))
    return out


WRAPPED = 60  # a line at least this long may have been broken by the page inside a name


def _name(text: str, start: int, end: int, *, last: bool) -> tuple[int, int]:
    """Where the name between two offsets really is. A heading above it, or the label on the
    line below it, is no part of a name; ``last`` tells which side the sentence goes on."""

    lines = list(re.finditer(r"[^\n]+", text[start:end]))
    if len(lines) > 1:
        whole = text[text.rfind("\n", 0, start) + 1 : start + lines[0].end()]
        blank = re.search(r"\n[ \t]*\n", text[start:end])
        if blank or len(lines) > 2 or len(whole) < WRAPPED or whole.lstrip().startswith("#"):
            part = lines[-1 if last else 0]
            start, end = start + part.start(), start + part.end()
    kept = text[start:end]
    start += len(kept) - len(kept.lstrip())
    words = kept.split()
    while words and words[-1] in _NOT_NAME:
        kept = kept.rstrip()[: -len(words.pop())]
    return start, start + len(kept.strip())


def _alone(text: str, start: int, end: int) -> bool:
    """Whether the words are a line of their own: a heading or a label over the next line."""

    line = text[text.rfind("\n", 0, start) + 1 : start]
    after = text.find("\n", end)
    return not re.search(r"\w", line + text[end : after if after != -1 else len(text)])


def holders(source: Source, role: Role, today: date) -> list[Holder]:
    """Every person this document names in the role, once each, with the naming passage."""

    text = source.text
    found: dict[str, Holder] = {}
    others = _of_others(text)
    for form in _forms(role):
        for match in islice(form.finditer(text), MAX_MENTIONS):
            titled = match.start("title")
            at = bisect_right(others, (titled, len(text))) - 1
            if at >= 0 and titled < others[at][1]:
                continue
            begin, stop = _name(
                text, match.start("name"), match.end("name"), last=match.start("name") < titled
            )
            name = " ".join(text[begin:stop].split())
            between = text[min(stop, match.end("title")) : max(begin, titled)]
            before = text[max(0, titled - 60) : titled]
            if (
                not _valid(name)
                or _OTHER_POST.search(before)
                or _ELSEWHERE.match(text, match.end("title"))
                or ("\n" in between and titled < begin and not _alone(text, *match.span("title")))
            ):
                continue
            start, end = _line(text, min(begin, titled), max(stop, match.end("title")))
            start = min(start, titled, begin)
            place = _PLACE.match(text, stop)
            past, ended = _is_past(text[start:end], name, before, today)
            holder = Holder(
                name=name,
                role=role,
                title=match["title"],
                span=checked.trimmed(source, start, end),
                place=place[1].strip() if place and place.end() <= end else "",
                past=past,
                ended=ended,
                pending=_is_pending(text, start, end, (begin, stop), match.span("title"), today),
                acting=bool(
                    _ACTING.search(before) or _ACTING_AFTER.match(text, match.end("title"))
                ),
            )
            known = found.get(person(name))
            if known is None or _weight(holder) > _weight(known):
                found[person(name)] = holder
    if not found:
        for match in _arabic_form(role).finditer(text):
            name = " ".join(match["name"].split())
            start, end = _line(text, match.start(), match.end())
            found.setdefault(
                name, Holder(name, role, match["title"], checked.trimmed(source, start, end))
            )
    return list(found.values())


def _weight(holder: Holder) -> int:
    """Which of a document's lines about one person says most: the day the role ended, then
    that they hold it, then that they will, then that they once did."""

    return 3 if holder.ended else 0 if holder.past else 1 if holder.pending else 2


def _is_past(sentence: str, name: str, before: str, today: date) -> tuple[bool, bool]:
    """(the sentence speaks of an earlier holder, and gives the past day the role ended)."""

    flat = " ".join(sentence.split())
    days = [d for m in _DATE.finditer(flat) if (d := editions.day(m.group(0)))]
    if (until := _UNTIL.search(flat)) and _of(name, flat, until):
        day = editions.day(until[1])
        return (True, True) if day is not None and day < today else (False, False)
    if (left := _LEFT.search(flat)) and _of(name, flat, left):
        over = not days or max(days) <= today
        return over, over and bool(days)
    return bool(_WAS.search(before)), False


def _of(name: str, flat: str, word: re.Match[str]) -> bool:
    """Whether a word is said of this person: nobody else is named between the two."""

    at = flat.find(name)
    between = (
        flat[at + len(name) : word.start()] if 0 <= at < word.start() else flat[word.end() : at]
    )
    others = (m["name"] for m in re.finditer(rf"\b{_NAME}", between))
    return at != -1 and not any(_valid(" ".join(n.split())) for n in others)


def _is_pending(
    text: str,
    start: int,
    end: int,
    name: tuple[int, int],
    title: tuple[int, int],
    today: date,
) -> bool:
    """Whether the passage says that the person does not hold the role yet."""

    first, last = min(name[0], title[0]), max(name[1], title[1])
    if _NOT_YET.search(text[max(start, min(name[1], title[0] - 20)) : title[0]]):
        return True
    begins = _BEGINS_AFTER.match(text[last:end]) or _BEGINS_BEFORE.search(text[start:first])
    day = editions.day(begins[1]) if begins else None
    return day is not None and day > today


def replacements(source: Source, role: Role, today: date) -> list[tuple[str, str, Span]]:
    """(old, new, passage) where a document in force says who replaced whom as the holder of
    this role and since when, and the day has passed. Without a date, or about another post,
    the passage settles nothing."""

    text = source.text
    as_role = re.compile(
        rf"\s*,?\s*(?:as|in the (?:role|post|position) of)\s+{_LEAD}(?i:{role.written})\b{_ITSELF}"
    )
    out = []
    for match in _REPLACED.finditer(text):
        start, end = _line(text, match.start(), match.end())
        sentence = text[start:end]
        days = [d for m in _DATE.finditer(sentence) if (d := editions.day(m.group(0)))]
        old_from, old_to = _name(text, *match.span("old"), last=False)
        new_from, new_to = _name(text, *match.span("new"), last=True)
        said = as_role.match(text, old_to)
        if (
            days
            and max(days) <= today
            and said
            and not _ELSEWHERE.match(text, said.end())
            and not _NOT_YET.search(sentence)
        ):
            old = " ".join(text[old_from:old_to].split())
            new = " ".join(text[new_from:new_to].split())
            out.append((old, new, checked.trimmed(source, max(start, 0), end)))
    return out


# -- the answer -----------------------------------------------------------------------------


def plan(ask: Ask, scan: checked.Scan, today: date) -> Plan | None:
    """Every current holder the documents name, or None when they name nobody: the ordinary
    search then answers, the same whether another document exists or not."""

    kept, aside = editions.standing(editions.without_translations(scan.sources), today)
    roles = [ask.role]
    if ask.role.title in _FINANCE:
        roles += [r for r in ROLES if r.title in _FINANCE and r is not ask.role]
    for role in roles:
        found = [h for s in kept for h in holders(s, role, today)]
        if any(not h.past for h in found):
            break
    else:
        return None
    ended = [r for s in kept for r in replacements(s, role, today)]
    replaced = {person(old) for old, _, _ in ended}
    # A document that gives the day the role ended ("until 31 May") outweighs an undated line.
    gone = replaced | {person(h.name) for h in found if h.ended}
    current: dict[str, list[Holder]] = {}
    for holder in found:
        if not (holder.past or holder.pending or person(holder.name) in gone):
            current.setdefault(person(holder.name), []).append(holder)
    if not current:
        return None
    arabic_role = role.arabic
    people = list(current.values())
    documents = {h.span.source.document_id for group in people for h in group}
    out = []
    names = [_shown(group) for group in people]
    if len(people) == 1:
        yes = ""
        yes_ar = ""
        if ask.agree:
            # An unread document may name somebody else: then it is not settled.
            several = len(documents) > 1 and not scan.unread
            yes, yes_ar = _verdict(not ask.differ) if several else ("", "")
        out.append(
            Statement(
                f"{yes}{names[0]} is {_with_article(role, people[0])}, according to"
                f" {_titles(people[0])}.",
                tuple(dict.fromkeys(h.span for h in people[0])),
                f"{yes_ar}منصب {arabic_role} ({role.title}): {names[0]}، وفقًا لـ"
                f" {_titles_arabic(people[0])}.",
                facts=(people[0][0].name,),
            )
        )
    else:
        no, no_ar = _verdict(ask.differ) if ask.agree else ("", "")
        several_ar = "شخصين مختلفين" if len(people) == 2 else f"{len(people)} أشخاص مختلفين"
        out.append(
            Statement(
                f"{no}The documents you can open name {len(people)} different people as"
                f" {role.title}: {checked.joined(names)}.",
                tuple(dict.fromkeys(h.span for group in people for h in group)),
                f"{no_ar}المستندات المتاحة لك تذكر {several_ar} في منصب"
                f" {arabic_role} ({role.title}): {checked.joined_arabic(names)}.",
                facts=tuple(group[0].name for group in people),
            )
        )
    for old, new, span in ended:
        if person(new) in current:
            out.append(
                Statement(
                    f"\u201c{span.source.name}\u201d says that {new} replaced {old}.",
                    (span,),
                    f"يذكر «{span.source.name}» أن المنصب انتقل من {old} إلى {new}.",
                    facts=(new, old),
                )
            )
    named = {person(h.name) for h in found if not (h.past or h.pending)}
    for h in {person(h.name): h for h in found if h.past}.values():
        document = h.span.source.name
        if h.ended and person(h.name) in named - replaced:
            out.append(
                Statement(
                    f"\u201c{document}\u201d says that {h.name} no longer holds the role.",
                    (h.span,),
                    f"يذكر «{document}» انتهاء شغل المنصب من جانب {h.name}.",
                    facts=(h.name,),
                )
            )
        elif not h.ended and person(h.name) in current:
            out.append(
                Statement(
                    f"\u201c{document}\u201d speaks of {h.name} as an earlier holder, without the"
                    " day it ended.",
                    (h.span,),
                    f"يشير «{document}» إلى {h.name} بصفة سابقة في المنصب، من دون تاريخ الانتهاء.",
                    facts=(h.name,),
                )
            )
    notes: list[Said] = []
    if len(people) > 1:
        notes.append(
            (
                "Nothing in these documents says that one of them replaced another, with a date, so"
                " I cannot tell you which name is current.",
                "لا يوجد في هذه المستندات ما يذكر انتقال المنصب من أحدهم إلى الآخر مع تاريخ،"
                " لذلك لا يمكنني تحديد الاسم الحالي.",
            )
        )
    elif ask.agree and len(documents) == 1 and not scan.unread:
        notes.append(
            (
                "Only one document you can open names this role, so there is nothing to compare it"
                " with.",
                "مستند واحد فقط من المستندات المتاحة لك يذكر هذا المنصب، لذلك لا يوجد ما"
                " أقارنه به.",
            )
        )
    waiting = [h for h in found if h.pending and person(h.name) not in current]
    out += [
        Statement(
            f"{h.name} is named for the role but not yet in it, in"
            f" \u201c{h.span.source.name}\u201d.",
            (h.span,),
            f"الاسم {h.name} مذكور للمنصب في «{h.span.source.name}»، ولم يبدأ ذلك بعد.",
            facts=(h.name,),
        )
        for h in {person(h.name): h for h in waiting}.values()
    ]
    named_aside = [s for s in aside if holders(s, role, today)]
    if named_aside:
        notes.append(
            (
                "I left out documents that say they are drafts, superseded or not yet in effect,"
                " and older versions.",
                "استبعدت المستندات التي تذكر أنها مسودة أو ملغاة أو لم يبدأ سريانها والإصدارات"
                " الأقدم.",
            )
        )
    gaps = (TOO_MANY,) if scan.unread else ()
    return Plan(
        tuple(out),
        tuple(notes),
        gaps,
        stats={"holders": len(people), "records": len(documents), "set_aside": len(aside)},
        consulted=(
            *dict.fromkeys(h.span.source for h in found),
            *(span.source for _, _, span in ended),
            *named_aside,
            *scan.unread,
        ),
    )


TOO_MANY = (
    "I could not read every document that mentions this role: there are too many, or one is too"
    " long. There may be other names.",
    "لم أتمكن من قراءة كل المستندات التي تذكر هذا المنصب: عددها كبير أو أحدها طويل جدًا، وقد"
    " توجد أسماء أخرى.",
)


def _verdict(yes: bool) -> tuple[str, str]:
    return ("Yes. ", "نعم. ") if yes else ("No. ", "لا. ")


def _shown(group: list[Holder]) -> str:
    place = next((h.place for h in group if h.place), "")
    acting = "acting" if all(h.acting for h in group) else ""
    extra = ", ".join(x for x in (acting, place) if x)
    return f"{group[0].name} ({extra})" if extra else group[0].name


def _with_article(role: Role, group: list[Holder]) -> str:
    return f"the {role.title}" if role.title.startswith("Finance") else role.title


def _titles(group: list[Holder]) -> str:
    names = list(dict.fromkeys(h.span.source.name for h in group))
    return checked.joined([f"\u201c{n}\u201d" for n in names[:4]])


def _titles_arabic(group: list[Holder]) -> str:
    names = list(dict.fromkeys(h.span.source.name for h in group))
    return checked.joined_arabic([f"«{n}»" for n in names[:4]])
