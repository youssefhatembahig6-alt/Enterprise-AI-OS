"""Controlled files and an offline stand-in for the models, for plan PR 8 (BUG-015).

Nothing here is evidence about a real model. Four stand-ins make each stage observable:

* ``bilingual_embedding``: feature hashing over shared concepts, so an Arabic question is
  near an English passage on the same subject and far from others. It stands for BGE-M3,
  whose real scores have to be measured with the live gateway;
* ``Reader``: writes only what the sources in the prompt it was given support. What it was
  not shown it reports as "not mentioned", as the live model did in the audit;
* ``english_checker``: supports a claim only when an English premise has its words. An Arabic
  premise supports nothing, like the deployed English checker;
* ``Offline.translations``: the fixed translations a scripted model returns.

The files are synthetic. Names, places and amounts are not those of the audit files.
"""

from __future__ import annotations

import base64
import io
import json
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from fastapi.testclient import TestClient

from app.documents import checked
from app.documents.answers import prompt_tokens
from app.reporting.model_client import (
    FAKE_DENSE_SIZE,
    CheckResult,
    FakeModelClient,
    TextEmbedding,
    _feature_index,
)
from tests.integration.conftest import DbHarness, login
from tests.integration.document_support import (
    UPLOADER,
    auth,
    corpus_doc,
    upload_body,
    wait_status,
)

EVERYONE, FINANCE, PRIVATE = "hr-leave-policy", "finance-q1-commentary", "board-minutes"

# -- the simulated bilingual embedder --------------------------------------------------------

_ARABIC = re.compile(r"[\u0600-\u06ff]")
_FOLD = str.maketrans(
    {
        "\u0623": "\u0627",
        "\u0625": "\u0627",
        "\u0622": "\u0627",
        "\u0649": "\u064a",
        "\u0629": "\u0647",
    }
)
# One line per concept: English stems, then Arabic stems (folded, without prefixes).
_LEXICON = """
limit maximum cap ceiling | حد اقصي سقف
cost price purchase buy | تكلفه تكلف سعر ثمن شراء
device laptop computer equipment | جهاز اجهزه معدات لابتوب حاسوب
employee staff worker someone | موظف موظفين عامل
new joiner hire | جديد جدد
return hand give back | اعاده تسليم يعيد ارجاع
leave leaves departing resign resignation exit | استقاله مغادر مغادره ترك
day | يوم ايام
warranty guarantee | ضمان
total sum | اجمالي مجموع
asset | اصول اصل
risk | مخاطر خطر
visitor guest | زائر زوار ضيف
badge card pass | بطاقه شاره تصريح
meal lunch dinner | وجبه وجبات طعام
allowance | بدل
vending machine | ماكينه بيع
pay accept payment | دفع يدفع تقبل
muster assembly gather | تجمع
"""
_CONCEPT: dict[str, str] = {}
for _n, _line in enumerate(_LEXICON.strip().splitlines()):
    for _word in _line.replace("|", " ").split():
        _CONCEPT[_word] = f"concept-{_n}"
_COMMON = checked.words(
    "the a an is are of for to in on at and or by be must what which how when who within many"
    " does do did it its this that any all with from has have not no our i my can"
    " \u0641\u064a \u0645\u0646 \u0639\u0644\u064a \u0645\u0627 \u0647\u0648 \u0647\u064a"
    " \u0643\u0645 \u062e\u0644\u0627\u0644 \u0628\u0639\u062f \u064a\u062c\u0628 \u0644\u0643\u0644"
    " \u0627\u0648 \u0627\u064a \u0627\u0644\u064a"
)


def _concepts(text: str) -> set[str]:
    out: set[str] = set()
    for word in re.findall(r"\w+", text.lower().translate(_FOLD)):
        if word in _COMMON:
            continue
        if _ARABIC.search(word):
            for bare in (
                word,
                re.sub(r"^[\u0648\u0641\u0628\u0644\u0643]?(?:\u0627\u0644|\u0644)?", "", word),
            ):
                if bare in _CONCEPT:
                    out.add(_CONCEPT[bare])
                    break
            else:
                out.add(word)
            continue
        stem = next(
            (s for s in (word, word.rstrip("s"), word[:-3], word[:-2]) if s in _CONCEPT), ""
        )
        out.add(_CONCEPT[stem] if stem else word)
    return out


def bilingual_embedding(text: str) -> TextEmbedding:
    dense = [0.0] * FAKE_DENSE_SIZE
    sparse: dict[int, float] = {}
    for concept in _concepts(text):
        weight = 1.0 if concept.startswith("concept-") else 0.35
        index, sign = _feature_index("c:" + concept, FAKE_DENSE_SIZE)
        dense[index] += sign * weight
        sparse[_feature_index("s:" + concept, 2**31 - 1)[0]] = 1.0
    norm = math.sqrt(sum(v * v for v in dense)) or 1.0
    return TextEmbedding([v / norm for v in dense], sparse or {0: 1.0})


# -- the simulated checker and reader ----------------------------------------------------------

_PLAIN = re.compile(r"[a-z]{4,}|\d[\d,.]*\d|\d")


def english_checker(premise: str, claim: str) -> CheckResult:
    """Entailment only when an English premise has the claim's own words and numbers."""

    words = {w.rstrip("s") for w in _PLAIN.findall(claim.lower())}
    found = {w.rstrip("s") for w in _PLAIN.findall(premise.lower())}
    share = len(words & found) / len(words) if words else 0.0
    yes = 0.95 if share >= 0.6 else 0.05
    return CheckResult(entailment=yes, neutral=1 - yes, contradiction=0.0)


@dataclass(frozen=True)
class Fact:
    """What a careful reader says when a source it was shown has ``evidence``."""

    evidence: str  # must stand in one source of the prompt
    text: str
    quote: str | None = None  # None: the evidence itself


_SOURCE = re.compile(r'<source id="(s\d+)" document="([^"]*)"[^>]*>\n(.*?)\n</source>', re.S)


def sources(messages: list[dict[str, str]]) -> list[tuple[str, str, str]]:
    return _SOURCE.findall(messages[1]["content"])


@dataclass
class Reader:
    facts: Sequence[Fact] = ()
    missing: str = "said"  # "said": claims the sources do not mention it; "refused"
    subject: str = "The requested fact"
    prompts: list[list[tuple[str, str, str]]] = field(default_factory=list)

    def __call__(self, messages: list[dict[str, str]]) -> str:
        shown = sources(messages)
        self.prompts.append(shown)
        out = []
        for fact in self.facts:
            where = next((s for s, _, body in shown if fact.evidence in body), None)
            if where is not None:
                quote = fact.evidence if fact.quote is None else fact.quote
                out.append({"text": fact.text, "cites": [where], "quote": quote})
        if out:
            return json.dumps({"answerable": True, "sentences": out}, ensure_ascii=False)
        if self.missing == "refused" or not shown:
            return json.dumps({"answerable": False})
        first, _, body = shown[0]
        return json.dumps(
            {
                "answerable": True,
                "sentences": [
                    {
                        "text": f"{self.subject} is not mentioned in the provided sources.",
                        "cites": [first],
                        "quote": body.strip().splitlines()[0][:200],
                    }
                ],
            },
            ensure_ascii=False,
        )

    def saw(self, evidence: str) -> bool:
        return any(evidence in body for prompt in self.prompts for _, _, body in prompt)


class Offline(FakeModelClient):
    """The scripted model. ``translations`` maps a text to its translation in either
    direction; what it does not know it leaves out, and the rules then refuse it."""

    def __init__(
        self,
        reader: Reader | None = None,
        translations: dict[str, str] | None = None,
        reading: dict[str, Any] | None = None,
        blind: Sequence[str] = (),
        **kw: Any,
    ) -> None:
        super().__init__(checker=kw.pop("checker", english_checker), **kw)
        self.reader = reader or Reader()
        self.translations = translations or {}
        self.reading = reading
        self.blind = re.compile(rf"\b(?:{'|'.join(blind)})\b", re.I) if blind else None
        self.embeds: list[list[str]] = []
        self.checked: list[tuple[str, str]] = []
        self.largest_prompt = 0

    def chat(self, messages: list[dict[str, str]], **kw: Any) -> Any:
        purpose = kw["purpose"]
        steps: dict[str, Callable[[list[dict[str, str]]], str]] = {
            "answer": self.reader,
            "translate": self._translate,
            "understand": lambda _m: json.dumps(self.reading or {}),
        }
        if purpose == "answer":
            self.largest_prompt = max(self.largest_prompt, prompt_tokens(messages))
        if purpose in steps and not self._script.get(purpose):
            self._script[purpose] = [steps[purpose]]
        return super().chat(messages, **kw)

    def _translate(self, messages: list[dict[str, str]]) -> str:
        asked = messages[1]["content"]
        try:
            listed = json.loads(asked)
        except ValueError:
            return json.dumps({"english": self.translations.get(asked, "")})
        texts = next(iter(listed.values()))
        said = [self.translations.get(t, "") for t in texts]
        return json.dumps({"arabic": said, "english": said}, ensure_ascii=False)

    def embed_text(self, texts: list[str], **kw: Any) -> list[TextEmbedding]:
        self.embeds.append(list(texts))
        seen = [self.blind.sub(" ", t) if self.blind else t for t in texts]
        return [bilingual_embedding(t) for t in seen]

    def check(self, pairs: Any, **kw: Any) -> list[CheckResult]:
        self.checked += list(pairs)
        return super().check(pairs, **kw)

    def count(self, purpose: str) -> int:
        return sum(p == purpose for p, _ in self.calls)

    @property
    def generations(self) -> int:
        return len(self.calls)


# -- files -------------------------------------------------------------------------------------

DEVICES_AR = """# سياسة أجهزة الموظفين

## حدود الشراء

الحد الأقصى لتكلفة جهاز الموظف الجديد هو 1,350 دولارًا أمريكيًا. يوافق مدير التقنية على أي مبلغ أعلى.

## إعادة المعدات

يجب على الموظف المغادر إعادة جميع المعدات خلال خمسة أيام عمل من تاريخ الاستقالة.

## الضمان

مدة ضمان كل جهاز سنتان من تاريخ الشراء. لا يغطي الضمان الشاشة المكسورة.
"""
# An English policy with no Arabic edition.
VISITORS = """# Visitor and guest policy

## Badges

A visitor badge must be returned to the front desk by 18:30 on the same day.

## Meals

The meal allowance for one guest is USD 45 per day.
"""
# One employee's own note: a subject no routing rule knows.
SNACKS = """The vending machine on floor 3 of the Alexandria office accepts bank cards only. It takes no coins or notes.
"""
# Everyone's, and close to other questions by shared words only.
NOTICE = """# Kitchen notice

Bottles must be returned to the crate within a day. Someone leaves the fridge open every week.
"""
CONTRACT = """# Supplier agreement

**Counterparty:** Brandt Tooling GmbH
**Reference:** SUP-4471
**Governing law:** Germany

## Payment terms

Invoices are payable within 45 days of receipt.

## Termination

Either party may terminate on 60 days' written notice.
"""
MEMO = """# Decision brief — Muscat office

## Summary

The company opens an office in Muscat next spring.

## Budget

Budget: USD 2.4 million for the first 15 months (lease, fit-out and 9 hires).

## Risks

- Hiring delays could move the opening by one quarter.
- Entity registration may take longer than planned.

## Review

The decision is reviewed at the end of Q2 2027.
"""
VENDORS = """# Vendor tiers

| Tier | Payment term | Review interval |
|---|---|---|
| Silver | 30 days | 12 months |
| Gold | 45 days | 6 months |
"""
WARRANTY = """# Pump warranty

The Osprey pump has a warranty of 31 months from delivery. The repair limit for one claim is EUR 2,875.
"""

ASSETS: list[list[str]] = [
    ["Asset ID", "Asset", "Location", "Purchase cost", "Currency"],
    ["WA-01", "Forklift Kestrel", "Cairo warehouse, bay 9", "14,820.50", "USD"],
    ["WA-02", "Pallet scale Finch", "Alexandria yard", "2,310.00", "USD"],
    ["WA-03", "Label printer Wren", "Cairo office", "640.34", "USD"],
    ["WA-04", "Compressor Heron", "Giza workshop", "8,800.00", "USD"],
]
ASSETS_TOTAL = "26,570.84"


def csv_of(rows: Sequence[Sequence[str]]) -> bytes:
    def cell(value: str) -> str:
        return f'"{value}"' if re.search(r'[,"\n]', value) else value

    return ("\n".join(",".join(cell(c) for c in row) for row in rows) + "\n").encode()


def xlsx_of(sheets: dict[str, Sequence[Sequence[Any]]]) -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(list(row))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


CENTRES = ["Cost centre", "Owner", "Approved budget (USD)", "Status"]


def budgets(larch: int, year: int = 2026) -> dict[str, Sequence[Sequence[Any]]]:
    return {
        f"FY{year}": [
            CENTRES,
            ["Harbour Larch", "Facilities", larch, "Approved"],
            ["Harbour Maple", "Facilities", 91000, "Draft"],
            ["North Cedar", "IT", 132500, "Approved"],
            ["North Alder", "IT", 77300, "Rejected"],
        ],
        "Notes": [["Topic", "Text"], ["Scope", "Figures are for the full year"]],
    }


LATE_FACT = "In an evacuation everyone meets at the muster point: the west car park beside gate 4."


def manual(sections: int = 100) -> str:
    """Sections that differ by a number and a code only; one of them states the late fact."""

    parts = ["# Plant operations manual\n"]
    for n in range(1, sections + 1):
        parts.append(
            f"\n## Section {n}\n\nRoutine inspection {n} of the plant is recorded in the operations"
            f" log with code RT-{n * 29:05d}. The operations team checks the pressure, the"
            " temperature and the seals of the plant, and signs the manual page after each"
            " inspection of the plant."
        )
        if n == sections - 3:
            parts.append(f" {LATE_FACT}")
        parts.append("\n")
    return "".join(parts)


FILLER = "The crew notes the reading and closes the valve before the next round starts, "


def one_line(first: str, middle: str, last: str, repeat: int = 40) -> str:
    """A log exported without line breaks or sentence ends."""

    return f"{first}, " + FILLER * repeat + f"{middle}, " + FILLER * repeat + last


LOG = one_line(
    "the opening pressure limit is 61 bar",
    "the relief valve is replaced every 14 months",
    "the shutdown button is behind panel K7",
)

File = tuple[str, str, str, bytes]  # permissions of, title, filename, bytes
FILES: dict[str, File] = {
    "devices-ar": (EVERYONE, "سياسة أجهزة الموظفين", "devices-ar.md", DEVICES_AR.encode()),
    "visitors": (EVERYONE, "Visitor and guest policy", "visitors.md", VISITORS.encode()),
    "snacks": (PRIVATE, "Floor 3 note", "floor-3.txt", SNACKS.encode()),
    "notice": (EVERYONE, "Kitchen notice", "kitchen.md", NOTICE.encode()),
    "contract": (EVERYONE, "Supplier — Brandt Tooling", "brandt.md", CONTRACT.encode()),
    "memo": (EVERYONE, "Decision brief — Muscat office", "muscat.md", MEMO.encode()),
    "vendors": (EVERYONE, "Vendor tier policy", "vendors.md", VENDORS.encode()),
    "warranty": (EVERYONE, "Osprey pump warranty", "warranty.md", WARRANTY.encode()),
    "assets": (FINANCE, "Workshop assets", "workshop-assets.csv", csv_of(ASSETS)),
    "budgets": (FINANCE, "Cost centre budgets", "cost-centres.xlsx", xlsx_of(budgets(118400))),
    "manual": (EVERYONE, "Plant operations manual", "manual.md", manual().encode()),
    "log": (EVERYONE, "Valve round log", "valve-log.txt", LOG.encode()),
}


def add(client: TestClient, db: DbHarness, file: File, token: str | None = None) -> str:
    who, title, name, data = file
    doc = {**corpus_doc(who), "title": title, "file": name}
    response = client.post(
        "/api/v1/documents",
        json=upload_body(db, doc, data=data),
        headers=auth(token or login(client, db, UPLOADER[doc["tenant"]])),
    )
    assert response.status_code == 202, response.text
    return str(response.json()["document_id"])


def add_version(client: TestClient, db: DbHarness, document_id: str, file: File) -> None:
    _, _, name, data = file
    response = client.post(
        f"/api/v1/documents/{document_id}/versions",
        json={"filename": name, "content_base64": base64.b64encode(data).decode()},
        headers=auth(login(client, db, UPLOADER["niletech"])),
    )
    assert response.status_code == 202, response.text
    wait_status(db, document_id, {"ready"})


def seed(client: TestClient, db: DbHarness, files: dict[str, File]) -> dict[str, str]:
    token = login(client, db, UPLOADER["niletech"])
    ids = {key: add(client, db, file, token) for key, file in files.items()}
    for document_id in ids.values():
        wait_status(db, document_id, {"ready"})
    return ids
