"""How to get into a restricted place: the parts of the answer (plan PR 7, OPS-04).

Four things are asked about such a place, and a passage about one does not answer another:

* ``apply``: how to ask for access, and where ("Staff request access in the portal ...");
* ``notice``: how long before ("at least 48 hours in advance");
* ``entry``: what applies at the door and inside ("Badge in and out individually");
* ``eligibility``: who may go in, and on what condition ("Vendor engineers need ...").

The procedure is read whole, so a step in another passage than the best match is not
missed. The answer is the procedure's own sentences, in its order. When the documents say
only what happens at the door, a question about applying is told exactly that.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.documents import checked, editions
from app.documents.checked import Plan, Said, Source, Span, Statement
from app.reporting.contracts import AbstentionCode

PATTERNS = (r"\m(access|entry|enter|visit)", r"\m(request|appl(y|ies|ication)|badge|door|advance)")

PLACE = (
    r"(?:rooms?|sites?|cent(?:er|re)s?|warehouses?|lab(?:oratory|oratories|s)?|vaults?|floors?|"
    r"buildings?|offices?|facilit(?:y|ies)|areas?|zones?|premises|archives?|plants?|yards?)"
)
_PLACE_ASKED = re.compile(rf"\b(?P<name>(?:[\w-]+\s+){{0,3}}?){PLACE}\b", re.I)
_ACCESS = re.compile(r"\b(?:access|entry|enter(?:ing)?|admission|admittance|clearance)\b", re.I)
_GET_IN = re.compile(
    r"\b(?:get|getting|go|going|be let) in(?:to|side)?\b|\ballowed (?:in|into|inside)\b", re.I
)
_ASK_APPLY = re.compile(
    r"\b(?:how|where|who|what)\b.*\b(?:apply|applying|request|requesting|get|getting|gain|gaining|"
    r"obtain|obtaining|ask|book|arrange|procedure|process|steps?)\b",
    re.I,
)
_ASK_NOTICE = re.compile(
    r"\bnotice\b|\bin advance\b|\bahead of time\b|\bbeforehand\b|\blead time\b|"
    r"\bhow (?:early|soon|far ahead|long before)\b",
    re.I,
)
_ASK_ENTRY = re.compile(
    r"\b(?:rules?|conditions?|required?|must|need)\b.*\b(?:at the door|on site|inside|"
    r"when entering|on arrival|on entry|once inside)\b|"
    r"\bwhat (?:do|must|should) \w+ do (?:at|on|when|once)\b",
    re.I,
)
_ASK_WHO = re.compile(
    r"\bwho (?:can|may|is allowed|is eligible|is permitted|qualifies)\b|"
    r"\b(?:am i|are \w+|is \w+) (?:allowed|eligible|permitted)\b|\beligib\w+\b",
    re.I,
)
# People with rules of their own: left out unless the question is about them.
_AUDIENCES = (
    re.compile(r"\b(?:vendors?|suppliers?|contractors?|third[- ]part(?:y|ies))\b", re.I),
    re.compile(r"\b(?:visitors?|guests?|customers?|clients?)\b", re.I),
    re.compile(r"\b(?:emergenc(?:y|ies)|urgent|out[- ]of[- ]hours|severity)\b", re.I),
)
_PLAIN = checked.words(
    """
    a able about access admission admittance advance after ahead allowed am an and any application
    apply applying are arrange arrival as ask asking at be before beforehand book by can clearance
    client clients conditions contractor contractors controlled could customer customers do does
    door early eligible emergency employee employees enter entering entry far for form from gain
    gaining get getting give given go going guest guests have here how i if in inside into is it
    kind lead locked long may me much must need needed needs notice obtain obtaining of on once
    one or our permission permitted person place please procedure process request requested
    requesting required requires restricted rules secure secured should site someone soon staff
    steps supplier suppliers tell that the there they time to urgent us vendor vendors visit
    visiting visitor visitors want we what when where which who with work would you your
    """
)
_NOT_COMPANY = re.compile(
    r"\b(?:visa|country|apartment|flat|landlord|tenant|embassy|prison)\b", re.I
)
_WORD = re.compile(r"[^\W_]+")


@dataclass(frozen=True, slots=True)
class Ask:
    parts: tuple[str, ...]
    place: tuple[str, ...]  # how the document must name the place ("data", "room")
    audiences: tuple[int, ...] = ()  # which of ``_AUDIENCES`` the question is about
    other: frozenset[str] = frozenset()  # further words, which the document must have too

    @property
    def complete(self) -> bool:
        """Every word understood: the rules alone may route the question."""

        return not self.other


def _stem(word: str) -> str:
    return re.sub(r"(?<=\w{3})s$", "", word.casefold())


def asked(question: str) -> Ask | None:
    """The parts asked about entering one of the company's restricted places, or None."""

    text = " ".join(question.replace("\u2019", "'").split())
    if text.count("?") > 1 or _NOT_COMPANY.search(text):
        return None
    if not (_ACCESS.search(text) or _GET_IN.search(text)):
        return None
    notice, apply = _ASK_NOTICE.search(text), _ASK_APPLY.search(text)
    parts = [
        name
        for name, found in (
            (
                "apply",
                apply and not re.match(r"\W*(?:what|how much|how long)\b.*\bnotice", text, re.I),
            ),
            ("notice", notice),
            ("entry", _ASK_ENTRY.search(text)),
            ("eligibility", _ASK_WHO.search(text)),
        )
        if found
    ]
    place = _PLACE_ASKED.search(text)
    if not parts or (
        place is None and not (notice and re.search(r"\brequest\w*|appl\w+", text, re.I))
    ):
        return None
    if re.search(
        r"\baccess\b.*\b(?:system|software|account|database|vpn|email|folder|drive|app)\b",
        text,
        re.I,
    ):
        return None  # a right in a system, which its own documents describe
    named: tuple[str, ...] = ()
    if place is not None:
        # The words right before "room" name it: "the operations team needs for the data room".
        for word in reversed(_WORD.findall(place.group(0))):
            if word.casefold() in _PLAIN:
                break
            named = (_stem(word), *named)
    other = {
        _stem(w)
        for w in map(str.casefold, _WORD.findall(text))
        if w not in _PLAIN and _stem(w) not in named
    }
    return Ask(
        tuple(parts),
        named,
        tuple(i for i, a in enumerate(_AUDIENCES) if a.search(text)),
        frozenset(other),
    )


# -- the document's statements --------------------------------------------------------------

_APPLIES = re.compile(
    r"\b(?:request(?:s|ed)?|appl(?:y|ies)|submits?|asks?|books?|files?|raises?|completes?|fills?)\b"
    r".*\b(?:access|entry|permission|admission|clearance|visits?|request|form|ticket|portal)\b|"
    r"\b(?:access|entry|admission)\b.*\b(?:requests?|applications?)\b.*\b(?:made|submitted|sent|"
    r"raised|filed|go|through|via|in the|by)\b",
    re.I,
)
# How a badge or key is given is how to get in; what it does at the door is not.
_ISSUED = re.compile(
    r"\b(?:badges?|cards?|keys?|passes|permits?)\b.*\b(?:issued|collected|provided|activated|given|"
    r"handed|available from)\b|\b(?:issues?|collects?|pick(?:s)? up|activates?|provides?|gives?)\b"
    r".*\b(?:badges?|cards?|keys?|pass|permits?)\b",
    re.I,
)
_LENGTH = re.compile(
    r"\b(?P<number>\d+|one|two|three|four|five|six|seven|eight|nine|ten|twenty[- ]four|"
    r"forty[- ]eight)\W{1,4}(?:(?P<kind>working|business|calendar) )?(?P<unit>hour|day|week)s?\b",
    re.I,
)
_AHEAD = re.compile(r"\b(?:in advance|advance|ahead|before(?:hand)?|prior|notice|earlier)\b", re.I)
_DECIDES = re.compile(
    r"\b(?:approv|reject|authori[sz]|grant)\w*\b.*\brequests?\b|\brequests?\b.*\b"
    r"(?:approv|reject|authori[sz]|grant)\w*\b",
    re.I,
)
_AT_THE_DOOR = re.compile(
    r"\b(?:badge|badging|badges|doors?|tailgat\w*|escort\w*|paper log|"
    r"sign(?:s|ed|ing)? (?:in|out|the)|at the entrance|on site|photos?|photograph\w*|inside)\b",
    re.I,
)
_WHO_MAY = re.compile(
    r"\b(?:only|may|can|must have|needs?|requires?|eligible|allowed|permitted|authori[sz]ed)\b",
    re.I,
)
_NEGATED = re.compile(r"\b(?:not|no longer|never)\b.*\b(?:request|apply|submit)\b", re.I)
_BLOCK = re.compile(
    # A list entry with its indented lines, or a paragraph up to a blank line or a list.
    r"(?:^[ \t]*(?:[-*\u2022]|\d+[.)])[ \t]+.*(?:\n[ \t]+\S.*)*)|"
    r"(?:^(?![ \t]*[#>|]).+(?:\n(?![ \t]*(?:[-*\u2022#>|]|\d+[.)][ \t])|[ \t]*$).+)*)",
    re.M,
)
_SENTENCE = re.compile(r"\S.*?(?:[.!?](?=\s|$)|$)", re.S)


@dataclass(frozen=True, slots=True)
class Step:
    span: Span
    parts: frozenset[str]
    audiences: tuple[int, ...]
    here: bool = True  # the paragraph is about the place asked for

    @property
    def text(self) -> str:
        return " ".join(self.span.quote.replace("**", "").split())


def steps(source: Source, place: tuple[str, ...] = ()) -> list[Step]:
    """The document's sentences and what each says about access. A sentence inherits the
    people its list entry is about ("Vendor engineers need ... They are escorted ...")."""

    out = []
    before = ("", False)
    for block in _BLOCK.finditer(source.text):
        heading = _heading(source.text, block.start())
        here = _here(place, source.name, heading, block.group(0), before)
        before = (heading, here)
        titled = bool(_ACCESS.search(f"{source.name}\n{heading}"))
        about = tuple(i for i, a in enumerate(_AUDIENCES) if a.search(block.group(0)))
        previous: frozenset[str] = frozenset()
        for sentence in _SENTENCE.finditer(block.group(0)):
            start = block.start() + sentence.start()
            span = checked.trimmed(source, start, block.start() + sentence.end())
            said = " ".join(span.quote.replace("**", "").split())
            if not 8 <= len(said) <= 400:
                continue
            parts = set()
            of_access = titled or bool(_ACCESS.search(said))
            door = _AT_THE_DOOR.search(said)
            if (_ISSUED.search(said) and not _NEGATED.search(said)) or (
                _APPLIES.search(said) and not _NEGATED.search(said) and not (door and about)
            ):
                parts.add("apply")
            elif _DECIDES.search(said) and "apply" in previous:
                parts.add("apply")  # who decides, right after how to ask
            if (
                _LENGTH.search(said)
                and _AHEAD.search(said)
                and (_ACCESS.search(said) or parts or "apply" in previous)
            ):
                parts.add("notice")
            if door and "apply" not in parts:
                parts.add("entry")
            if (about and _WHO_MAY.search(said)) or (
                re.match(r"only\b", said, re.I) and _ACCESS.search(said)
            ):
                parts.add("eligibility")
            # Booking a meeting room and asking for leave are requests too, but not for access.
            previous = frozenset(parts) if of_access or door or "apply" in previous else frozenset()
            if previous:
                out.append(Step(span, previous, about, here))
    return out


_HEADING = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+\S.*|\*\*[^*\n]{2,80}\*\*[ \t]*)$", re.M)


def _heading(text: str, at: int) -> str:
    """The heading a paragraph stands under, looked for no further than a few pages back."""

    found = _HEADING.findall(text, max(0, at - 6000), at)
    return str(found[-1]) if found else ""


def _names(place: tuple[str, ...], text: str) -> bool:
    """Whether the text names the place itself: "data" and "room" in two sentences do not."""

    words = [_stem(w) for w in _WORD.findall(text)]
    size = len(place)
    return any(tuple(words[i : i + size]) == place for i in range(len(words) - size + 1))


_ACCESS_TO = re.compile(
    rf"\b(?:access|entry|admission|admittance|enter(?:s|ing)?)\s+(?:(?:to|into)\s+)?"
    # "access through the Facilities desk" says how, not where.
    r"(?P<name>(?:(?!(?:after|at|before|by|for|from|in|on|through|using|via|with)\b)[\w-]+\s+)"
    rf"{{0,4}}?){PLACE}\b",
    re.I,
)


def _one_place(found: re.Match[str] | None) -> bool:
    """Whether the words name one certain place ("the archive room"), not just "on site"."""

    return found is not None and any(
        _stem(w) not in _PLAIN and w.casefold() not in _PLAIN for w in _WORD.findall(found["name"])
    )


def _here(
    place: tuple[str, ...], title: str, heading: str, body: str, before: tuple[str, bool]
) -> bool:
    """Whether a paragraph is about entering this place. Its own words decide, then its
    heading, then the paragraph before under the same heading, then the title: a guide to
    several rooms gives each its own steps."""

    if not place or _names(place, body):
        return True
    if _one_place(_ACCESS_TO.search(body)):
        return False
    if heading and _names(place, heading):
        return True
    if _one_place(_PLACE_ASKED.search(heading)):
        return False
    return (before[1] and before[0] == heading) or _names(place, title)


def only_the_door(question: str, answer: list[str]) -> Said | None:
    """What to say instead when a question about getting access was answered, by the model,
    only with what happens at the door. None when the answer does more than that."""

    ask = asked(question)
    if ask is None or not answer or not {"apply", "notice"} & set(ask.parts):
        return None
    if all(
        _AT_THE_DOOR.search(said) and not any(p.search(said) for p in (_APPLIES, _DECIDES, _ISSUED))
        for said in answer
    ):
        return _unsaid([p for p in ask.parts if p in ("apply", "notice")])
    return None


# -- the answer -----------------------------------------------------------------------------

_MISSING: dict[str, Said] = {
    "apply": ("how to apply for access", "طريقة طلب الدخول"),
    "notice": ("how much notice is needed", "مدة الإشعار المسبق المطلوبة"),
    "entry": ("the rules for entering", "قواعد الدخول"),
    "eligibility": ("who may enter", "من يحق له الدخول"),
}


def _wanted(ask: Ask) -> dict[str, set[str]]:
    """Which kinds of sentence answer each asked part. A vendor's way in is the condition
    written for vendors, and who may enter includes whoever may ask for access."""

    kinds = {p: {p} for p in ask.parts}
    if "apply" in kinds and ask.audiences:
        kinds["apply"].add("eligibility")
    if "eligibility" in kinds:
        kinds["eligibility"].add("apply")
    return kinds


def plan(ask: Ask, scan: checked.Scan, today: date) -> Plan | None:
    """The procedure's own sentences for the parts asked, or None when no readable document
    is about entering that place."""

    kept, aside = editions.standing(editions.without_translations(scan.sources), today)
    found: list[tuple[Source, list[Step]]] = []
    for source in kept:
        if not ask.other <= {_stem(w) for w in _WORD.findall(source.name + " " + source.text)}:
            continue
        listed = [
            s
            for s in steps(source, ask.place)
            if s.here
            and (
                set(s.audiences) & set(ask.audiences)
                if ask.audiences
                else not s.audiences or ("eligibility" in ask.parts and "eligibility" in s.parts)
            )
        ]
        if listed:
            found.append((source, listed))
    if not found:
        return None
    kinds = _wanted(ask)

    def answered(listed: list[Step]) -> set[str]:
        said = _parts(listed)
        return {p for p, any_of in kinds.items() if any_of & said}

    # The place is named in the title of its own procedure; elsewhere it is only mentioned.
    titled = [f for f in found if ask.place and _names(ask.place, f[0].name)]
    with_all = [f for f in (titled or found) if answered(f[1]) == set(ask.parts)]
    chosen = with_all or [f for f in found if answered(f[1])]
    have = {p for f in chosen for p in answered(f[1])}
    missing = [p for p in ask.parts if p not in have]
    if not have:
        if not ask.place or not any("entry" in _parts(f[1]) for f in found):
            return None
        unsaid = _unsaid(missing, whole=not scan.unread)
        said = checked.both(unsaid, TOO_MANY) if scan.unread else unsaid
        return Plan(
            refusal=(AbstentionCode.NO_SOURCES, "access_part_absent", said),
            consulted=(*(s for s, _ in found), *scan.unread),
        )
    wanted = {k for any_of in kinds.values() for k in any_of}
    out: list[Statement] = []
    given = {n for _, listed in chosen for s in listed if s.parts & wanted for n in _notice(s)}
    if given:
        # Another document about the place with a different notice: both are shown.
        wanted.add("notice")
        taken = {s.document_id for s, _ in chosen}
        for source, listed in found:
            other = [s for s in listed if _notice(s) - given]
            if source.document_id not in taken and other and ask.place:
                chosen = [*chosen, (source, other)]
    several = len({s.document_id for s, _ in chosen}) > 1
    for source, listed in chosen:
        for step in listed:
            if not step.parts & wanted or len(out) >= MAX_STEPS:
                continue
            if any(o.text.endswith(step.text) for o in out):
                continue
            prefix = f"{source.name}: " if several else ""
            out.append(Statement(prefix + step.text, (step.span,)))
    gaps = (_unsaid(missing, whole=not scan.unread),) if missing else ()
    return Plan(
        tuple(out),
        gaps=(*gaps, *((TOO_MANY,) if scan.unread else ())),
        stats={"records": len(chosen), "parts": sorted(have), "set_aside": len(aside)},
        consulted=(*(s for s, _ in found), *scan.unread),
    )


_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "twenty-four": 24,
    "forty-eight": 48,
}
_HOURS = {"hour": 1, "day": 24, "week": 168}


def _notice(step: Step) -> set[tuple[bool, int]]:
    """The notice a sentence asks for, so that "two days" and "48 hours" are the same.
    Working days are their own measure."""

    out = set()
    for found in _LENGTH.finditer(step.text) if "notice" in step.parts else ():
        written = found["number"].lower().replace(" ", "-")
        count = int(written) if written.isdecimal() else _NUMBERS[written]
        working = (found["kind"] or "").lower() in ("working", "business")
        out.add((working, count * _HOURS[found["unit"].lower()]))
    return out


MAX_STEPS = 6
TOO_MANY = (
    "I could not read every document that mentions access: there are too many, or one is too"
    " long. Another procedure may apply.",
    "لم أتمكن من قراءة كل المستندات التي تذكر الدخول: عددها كبير أو أحدها طويل جدًا، وقد ينطبق"
    " إجراء آخر.",
)


def _parts(listed: list[Step]) -> set[str]:
    return {p for s in listed for p in s.parts}


def _unsaid(missing: list[str], *, whole: bool = True) -> Said:
    """That the documents are silent: all the employee can open, or only those read."""

    english = checked.joined([_MISSING[p][0] for p in missing])
    arabic = checked.joined_arabic([_MISSING[p][1] for p in missing])
    if not whole:
        return (
            f"The documents I read about this place do not say {english}.",
            f"المستندات التي قرأتها عن هذا المكان لا تذكر {arabic}.",
        )
    return (
        f"The documents you can open about this place do not say {english}.",
        f"المستندات المتاحة لك عن هذا المكان لا تذكر {arabic}.",
    )
