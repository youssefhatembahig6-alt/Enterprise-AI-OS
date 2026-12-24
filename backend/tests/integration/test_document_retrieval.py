"""Plan PR 8 (BUG-015) through the API: Arabic questions and sources, uploaded files no routing
rule knows, table rows, totals, long files and missing facts, on real PostgreSQL and Qdrant.

The models are stand-ins (see ``retrieval_support``): this is evidence for retrieval, access,
fitting, the fixed rules and publication, and none about a real model's answers."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.documents.answers import cosine
from app.main import create_app
from app.reporting import model_client
from tests.integration.conftest import DbHarness, document_settings, login, owner_exec
from tests.integration.document_support import auth
from tests.integration.report_support import Stream, ask, replay
from tests.integration.retrieval_support import (
    ASSETS_TOTAL,
    FILES,
    LATE_FACT,
    Fact,
    File,
    Offline,
    Reader,
    add_version,
    bilingual_embedding,
    budgets,
    seed,
    xlsx_of,
)

FINANCE, SALES, OWNER = (
    "niletech/finance-reader",
    "niletech/sales-reader",
    "niletech/board-member",
)
Use = Callable[[Offline], Offline]


@pytest.fixture(scope="module", params=[False, True], ids=["plain", "rerank"])
def seeded(
    request: pytest.FixtureRequest,
    documents_db: DbHarness,
    stub_http_url: str,
    qdrant_url: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    settings = document_settings(
        documents_db,
        stub_http_url,
        qdrant_url,
        str(tmp_path_factory.mktemp("objects")),
        "tr" + uuid.uuid4().hex[:8],
        DOCUMENT_RERANK=request.param,
        **({"RETRIEVAL_PREFETCH": 60} if request.param else {}),
    )
    with pytest.MonkeyPatch.context() as patch:
        # Files are indexed with the simulated bilingual vectors, like the questions.
        patch.setattr(model_client, "fake_embedding", bilingual_embedding)
        with TestClient(create_app(settings)) as client:
            ids = seed(client, documents_db, FILES)
            yield client, ids
            client.app.state.documents._qdrant.delete_collection(  # type: ignore[attr-defined]
                workflow(client).collection()
            )
    for document_id in ids.values():
        owner_exec(
            documents_db,
            "UPDATE documents SET deleted_at = now() WHERE id = :d",
            {"d": document_id},
        )


@pytest.fixture(autouse=True)
def only_the_seeded_files(
    seeded: tuple[TestClient, dict[str, str]], documents_db: DbHarness
) -> Iterator[None]:
    """What a test uploads is gone after it: the database is shared by the whole session, and
    a second workbook with approved rows changes what "the final approved row" can mean."""

    here = "SELECT id FROM documents WHERE deleted_at IS NULL"
    before = list(owner_exec(documents_db, here).scalars())
    yield
    owner_exec(
        documents_db,
        "UPDATE documents SET deleted_at = now() WHERE deleted_at IS NULL AND id <> ALL(:ids)",
        {"ids": before},
    )


def workflow(client: TestClient) -> Any:
    return client.app.state.report_runner.documents_workflow  # type: ignore[attr-defined]


def similarity(question: str, texts: list[str]) -> list[float]:
    asked, *found = (bilingual_embedding(t).dense for t in (question, *texts))
    return [cosine(asked, dense) for dense in found]


@pytest.fixture
def use(seeded: tuple[TestClient, dict[str, str]], monkeypatch: pytest.MonkeyPatch) -> Use:
    """Every handler gets the scripted model. The question and the answer are compared by
    their (simulated) meaning, as in the deployed app, not by shared words as in FAKE mode."""

    def model(offline: Offline) -> Offline:
        state = seeded[0].app.state  # type: ignore[attr-defined]
        for flow in vars(state.report_runner).values():
            if hasattr(flow, "deps"):  # one model for every handler a question may go to
                monkeypatch.setattr(flow.deps, "model", offline)
            if hasattr(flow, "_similarity"):
                monkeypatch.setattr(flow, "_similarity", lambda _: similarity)
        monkeypatch.setattr(state, "model", offline)
        if getattr(state.reports, "files", None) is not None:
            monkeypatch.setattr(state.reports.files, "_model", offline)
        return offline

    return model


def said(stream: Stream) -> str:
    return "\n".join(str(f.data["text"]) for f in stream.of("token") if "text" in f.data)


def in_arabic(stream: Stream) -> str:
    return "\n".join(str(f.data.get("arabic") or "") for f in stream.of("token"))


def quotes(stream: Stream) -> str:
    return "\n".join(str(f.data["quote"]) for f in stream.of("citation"))


def opened(client: TestClient, token: str, stream: Stream) -> None:
    """Every citation opens, and what it opens is the stored text at its own offsets."""

    for frame in stream.of("citation"):
        response = client.get(
            f"/api/v1/runs/{stream.run_id}/citations/{frame.data['citation_id']}",
            headers=auth(token),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["quote"] == frame.data["quote"]
        assert body["integrity"] == "verified", body["integrity"]


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    want: tuple[str, ...]  # in the answer
    quoted: tuple[str, ...] = ()  # in its citations, as stored
    who: str = FINANCE
    facts: tuple[Fact, ...] = ()
    translations: dict[str, str] = field(default_factory=dict)
    reading: dict[str, Any] | None = None
    arabic: tuple[str, ...] = ()  # in the Arabic shown to the employee
    # Words of the question whose meaning the search vector does not carry, so the right
    # passage of a long file is not among the nearest ones (DOC-04 in the audit).
    blind: tuple[str, ...] = ()


def reading(about: str, **more: Any) -> dict[str, Any]:
    return {"about": about, "follow_up": False, "parts": None, "periods": [], **more}


LIMIT_AR = "الحد الأقصى لتكلفة جهاز الموظف الجديد هو 1,350 دولارًا أمريكيًا."
RETURN_AR = "يجب على الموظف المغادر إعادة جميع المعدات خلال خمسة أيام عمل من تاريخ الاستقالة."
TO_ENGLISH = {
    LIMIT_AR: "The maximum cost of a new employee's device is 1,350 US dollars.",
    RETURN_AR: "A departing employee must return all equipment within five working days of the"
    " resignation date.",
}
LIMIT = Fact(LIMIT_AR, "The maximum device cost for a new employee is 1,350 US dollars.")
RETURNED = Fact(
    RETURN_AR, "A departing employee must return all equipment within five working days."
)
TOTAL_QUESTION = "What is the total purchase cost of all assets in the workshop assets file?"
LATE = Fact(LATE_FACT, "Everyone meets at the muster point, the west car park beside gate 4.")
CARDS = Fact(
    "The vending machine on floor 3 of the Alexandria office accepts bank cards only.",
    "The vending machine in the Alexandria office accepts bank cards only.",
)
# A model tidies a row up; the stored one has " | " between its cells.
KESTREL = Fact(
    "Forklift Kestrel",
    "The Forklift Kestrel cost USD 14,820.50 and is in Cairo warehouse, bay 9.",
    "Forklift Kestrel, Cairo warehouse, bay 9, 14,820.50, USD",
)
PUMP = Fact(
    "The Osprey pump has a warranty of 31 months from delivery.",
    "The Osprey pump has a warranty of 31 months from delivery.",
)
LARCH = Fact(
    "Harbour Larch",
    "The approved budget for Harbour Larch is 118,400.",
    "Harbour Larch: Approved budget (USD) 118400",
)
ROW = "WA-01 | Forklift Kestrel | Cairo warehouse, bay 9 | 14,820.50 | USD"

CASES = [
    Case(
        "DOC-02",
        "According to the vendor tier policy, what is the payment term for the Silver tier?",
        ("30 days",),
        ("Silver",),
        facts=(
            Fact(
                "| Silver | 30 days | 12 months |",
                "The payment term of the Silver tier is 30 days.",
            ),
        ),
    ),
    Case(
        "DOC-03",
        "What is the routine inspection code for section 100 of the plant operations manual?",
        ("RT-02900",),
        facts=(
            Fact(
                "Routine inspection 100 of the plant is recorded in the operations log with code"
                " RT-02900.",
                "The routine inspection code for section 100 is RT-02900.",
            ),
        ),
        reading=reading("documents"),
        blind=("100",),
    ),
    Case(
        "DOC-04",
        "Where is the muster point in the plant operations manual?",
        ("west car park beside gate 4",),
        (LATE_FACT,),
        facts=(LATE,),
        reading=reading("documents"),
        blind=("muster", "point"),
    ),
    Case(
        "DOC-05",
        "How much did the Forklift Kestrel cost and where is it?",
        ("14,820.50", "Cairo warehouse, bay 9"),
        (ROW,),
        facts=(KESTREL,),
        reading=reading("documents"),
    ),
    Case(
        "DOC-06",
        "ما هو الحد الأقصى لتكلفة الجهاز للموظف الجديد؟",
        ("1,350",),
        (LIMIT_AR,),
        facts=(LIMIT,),
        translations={
            "ما هو الحد الأقصى لتكلفة الجهاز للموظف الجديد؟": "What is the maximum device cost for a"
            " new employee?",
            **TO_ENGLISH,
        },
        reading=reading("documents"),
        arabic=("1,350",),
    ),
    Case(
        "DOC-07",
        "Within how many days must a device be returned when someone leaves?",
        ("five working days",),
        (RETURN_AR,),
        facts=(RETURNED,),
        translations=TO_ENGLISH,
        reading=reading("documents"),
    ),
    Case(
        "DOC-08",
        TOTAL_QUESTION,
        (ASSETS_TOTAL,),
        (ROW, "Compressor Heron"),
        reading=reading("sales", want="other"),
    ),
    Case(
        "DOC-09",
        "What does the vending machine in Alexandria accept?",
        ("bank cards only",),
        ("bank cards only",),
        who=OWNER,
        facts=(CARDS,),
        reading=reading("general"),
    ),
    Case(
        "DOC-16",
        "How long is the Osprey pump warranty and what is the repair limit per claim?",
        ("31 months", "2,875"),
        facts=(
            PUMP,
            Fact(
                "The repair limit for one claim is EUR 2,875.",
                "The repair limit for one claim is EUR 2,875.",
            ),
        ),
        reading=reading("documents"),
    ),
    Case(
        "DOC-17",
        "What is the approved budget for the cost centre Harbour Larch?",
        ("118400",),
        ("Harbour Larch | Facilities | 118400 | Approved",),
        facts=(LARCH,),
        reading=reading("documents"),
    ),
    Case(
        "LEG-10",
        "Which law governs the Brandt supplier contract?",
        ("Germany",),
        ("**Governing law:** Germany",),
        facts=(Fact("**Governing law:** Germany", "The governing law is Germany."),),
    ),
    Case(
        "V1",
        "Locate the forklift in our asset register.",
        ("Cairo warehouse, bay 9",),
        (ROW,),
        facts=(KESTREL,),
        reading=reading("documents"),
    ),
    Case(
        "V2",
        "What purchase price appears beside Kestrel?",
        ("14,820.50",),
        (ROW,),
        facts=(KESTREL,),
        reading=reading("sales", want="other"),
    ),
    Case(
        "V3",
        "Add the acquisition costs in this sheet.",
        (ASSETS_TOTAL,),
        (ROW, "Compressor Heron"),
        reading=reading("unclear"),
    ),
    Case(
        "V4",
        "Find the assembly area near the end of the manual.",
        ("west car park beside gate 4",),
        (LATE_FACT,),
        facts=(LATE,),
        reading=reading("documents"),
        blind=("assembly", "area"),
    ),
    Case(
        "V5",
        "How can I pay at the Alexandria machine?",
        ("bank cards only",),
        ("bank cards only",),
        who=OWNER,
        facts=(CARDS,),
        reading=reading("general"),
    ),
    Case(
        "V6",
        "When must departing staff return equipment?",
        ("five working days",),
        (RETURN_AR,),
        facts=(RETURNED,),
        translations=TO_ENGLISH,
        reading=reading("documents"),
    ),
    Case(
        "V7",
        "Read the final approved row.",
        ("North Cedar", "132500"),
        ("North Cedar | IT | 132500 | Approved",),
        facts=(
            Fact(
                "North Cedar",
                "The final approved row is North Cedar with a budget of 132500.",
                "North Cedar, IT, 132500, Approved",
            ),
        ),
        reading=reading("documents"),
    ),
    Case(
        "V8",
        "ما الحد المسموح به لشراء جهاز للموظف الجديد؟",
        ("1,350",),
        (LIMIT_AR,),
        facts=(LIMIT,),
        translations={
            "ما الحد المسموح به لشراء جهاز للموظف الجديد؟": "What is the allowed limit for buying a"
            " device for a new employee?",
            **TO_ENGLISH,
        },
        reading=reading("documents"),
        arabic=("1,350",),
    ),
    Case(
        "V9",
        "خلال كم يوم يجب إعادة المعدات بعد الاستقالة؟",
        ("five working days",),
        (RETURN_AR,),
        facts=(RETURNED,),
        translations={
            "خلال كم يوم يجب إعادة المعدات بعد الاستقالة؟": "Within how many days must equipment be"
            " returned after resignation?",
            **TO_ENGLISH,
        },
        reading=reading("documents"),
        arabic=("خمسة أيام",),
    ),
    Case(
        "V10",
        "ما إجمالي تكلفة الأصول المذكورة في الملف؟",
        (ASSETS_TOTAL,),
        (ROW, "Compressor Heron"),
        translations={
            "ما إجمالي تكلفة الأصول المذكورة في الملف؟": "What is the total cost of the assets"
            " mentioned in the file?",
        },
        reading=reading("sales", want="other"),
        arabic=(ASSETS_TOTAL,),
    ),
]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_audit_cases_and_variants(
    seeded: tuple[TestClient, dict[str, str]], documents_db: DbHarness, use: Use, case: Case
) -> None:
    client, _ = seeded
    use(Offline(Reader(case.facts), case.translations, case.reading, blind=case.blind))
    token = login(client, documents_db, case.who)
    stream = ask(client, token, case.question)
    assert stream.done["outcome"] == "published", stream.done
    for words in case.want:
        assert words in said(stream), said(stream)
    for words in case.quoted:
        assert words in quotes(stream), quotes(stream)
    for words in case.arabic:
        assert words in in_arabic(stream), in_arabic(stream)
    opened(client, token, stream)
    again = replay(client, token, str(stream.run_id))
    assert (said(again), quotes(again)) == (said(stream), quotes(stream))


def test_follow_up_reads_the_section_about_what_was_asked(
    seeded: tuple[TestClient, dict[str, str]], documents_db: DbHarness, use: Use
) -> None:
    """CD-4: the budget line was given as the "risks" of the same memo."""

    client, _ = seeded
    budget = "Budget: USD 2.4 million for the first 15 months (lease, fit-out and 9 hires)."
    delays = "Hiring delays could move the opening by one quarter."

    class Hasty(Reader):
        def __call__(self, messages: list[dict[str, str]]) -> str:
            answer = super().__call__(messages)
            shown = next((s for s, _, body in self.prompts[-1] if budget in body), None)
            if len(messages) > 2 or shown is None:
                return answer
            text = "The budget for the Muscat office includes risks of the lease and fit-out."
            sentence = {"text": text, "cites": [shown], "quote": budget}
            return json.dumps({"answerable": True, "sentences": [sentence]})

    token = login(client, documents_db, FINANCE)
    asked = "ما هي المخاطر المذكورة؟"
    first = "What is the budget for the Muscat office?"
    use(Offline(Reader([Fact(budget, "The Muscat office budget is USD 2.4 million.")])))
    before = ask(client, token, first)
    assert before.done["outcome"] == "published"
    arabic = "قد تؤدي تأخيرات التوظيف إلى تأخير الافتتاح لمدة ربع سنة واحد."
    use(
        Offline(
            Hasty([Fact(delays, "Hiring delays could move the opening by one quarter.")]),
            {
                asked: "What are the mentioned risks?",
                "Hiring delays could move the opening by one quarter.": arabic,
            },
            reading(
                "documents",
                follow_up=True,
                question="What risks are mentioned for the Muscat office?",
            ),
        )
    )
    with client.stream(
        "POST",
        "/api/v1/chat",
        json={"question": first},
        headers=auth(token),
    ) as response:
        conversation = response.headers.get("x-conversation-id")
        response.read()
    stream = ask(client, token, asked, conversation_id=conversation)
    assert stream.done["outcome"] == "published", stream.done
    assert "Hiring delays" in said(stream) and "lease" not in said(stream)
    assert arabic in in_arabic(stream)


def test_a_new_version_replaces_the_row(
    seeded: tuple[TestClient, dict[str, str]], documents_db: DbHarness, use: Use
) -> None:
    """DOC-17 then DOC-19: each answer has the value of the version in force, and the earlier
    answer still opens the version it cited."""

    client, _ = seeded
    file = (FILES["budgets"][0], "Depot budgets", "depots.xlsx", xlsx_of(budgets(41250)))
    ids = seed(client, documents_db, {"depots": file})
    token = login(client, documents_db, FINANCE)
    question = "What is the approved budget for Harbour Larch in the depot budgets workbook?"

    def answer(value: str) -> Stream:
        fact = Fact(value, f"The approved budget is {value}.", f"Harbour Larch, {value}")
        use(Offline(Reader([fact]), reading=reading("documents")))
        stream = ask(client, token, question)
        assert stream.done["outcome"] == "published", stream.done
        assert value in said(stream)
        opened(client, token, stream)
        return stream

    old = answer("41250")
    add_version(client, documents_db, ids["depots"], (*file[:3], xlsx_of(budgets(46900))))
    new = answer("46900")
    assert "41250" not in said(new) + quotes(new)
    assert {f.data["version"] for f in old.of("citation")} == {1}
    assert {f.data["version"] for f in new.of("citation")} == {2}
    opened(client, token, old)


def test_a_new_version_of_a_policy_replaces_its_rule(
    seeded: tuple[TestClient, dict[str, str]], documents_db: DbHarness, use: Use
) -> None:
    """DOC-15: who approves is answered from the edition in force, cited as that version."""

    client, _ = seeded

    def policy(approver: str, limit: str) -> File:
        rule = f"The {approver} approves a new vendor worth up to USD {limit}."
        body = f"# Vendor onboarding\n\n## Approval\n\n{rule}\n\n## Records\n\nFiles are kept.\n"
        return FILES["vendors"][0], "Vendor onboarding rules", "onboarding.md", body.encode()

    first, second = policy("Finance Director", "9,000"), policy("department head", "25,000")
    ids = seed(client, documents_db, {"onboarding": first})
    add_version(client, documents_db, ids["onboarding"], second)
    fact = Fact(
        "The department head approves a new vendor worth up to USD 25,000.",
        "The department head approves a new vendor worth up to USD 25,000.",
    )
    offline = use(Offline(Reader([fact]), reading=reading("documents")))
    question = "In the vendor onboarding rules, who approves a new vendor worth USD 12,000?"
    token = login(client, documents_db, FINANCE)
    stream = ask(client, token, question)
    assert stream.done["outcome"] == "published" and "department head" in said(stream)
    assert {f.data["version"] for f in stream.of("citation")} == {2}
    shown = [body for p in offline.reader.prompts for _, _, body in p]
    assert not any("Finance Director" in body for body in shown)
    opened(client, token, stream)


@pytest.mark.parametrize(
    ("who", "question", "secret", "fact"),
    [
        (FINANCE, "What does the vending machine in Alexandria accept?", "bank cards", CARDS),
        (SALES, "How much did the Forklift Kestrel cost and where is it?", "14,820.50", KESTREL),
        (SALES, TOTAL_QUESTION, ASSETS_TOTAL, KESTREL),
        (SALES, "What is the approved budget for the cost centre Harbour Larch?", "118400", LARCH),
        ("niletech/access-admin", "How long is the Osprey pump warranty?", "31 months", PUMP),
        (SALES, "Summarize the workshop assets list", "Kestrel", KESTREL),
        (
            "isolation-test/finance-reader",
            "Where is the muster point in the manual?",
            "gate 4",
            LATE,
        ),
    ],
    ids=["DOC-10", "row", "total", "sheet", "DOC-01", "DOC-12-13", "other-tenant"],
)
def test_no_evidence_from_a_file_the_employee_may_not_open(
    seeded: tuple[TestClient, dict[str, str]],
    documents_db: DbHarness,
    use: Use,
    who: str,
    question: str,
    secret: str,
    fact: Fact,
) -> None:
    client, _ = seeded
    offline = use(Offline(Reader([fact], missing="refused"), reading=reading("documents")))
    stream = ask(client, login(client, documents_db, who), question)
    assert secret not in stream.raw and not stream.of("citation")
    assert not any(secret in body for p in offline.reader.prompts for _, _, body in p)
    missing = ask(client, login(client, documents_db, who), "How long is the Zephyr crane lease?")
    assert stream.done["abstention"] == missing.done["abstention"]


def test_a_missing_fact_is_refused_and_not_called_unmentioned(
    seeded: tuple[TestClient, dict[str, str]], documents_db: DbHarness, use: Use
) -> None:
    """DOC-11: the tier is not in the table. The model says "not mentioned" with an unrelated
    quote, which proves nothing."""

    client, _ = seeded
    use(Offline(Reader(subject="The Platinum review interval")))
    question = "What is the review interval for the Platinum tier in the vendor tier policy?"
    stream = ask(client, login(client, documents_db, FINANCE), question)
    assert stream.done["abstention"]["code"] == "no_sources"
    assert not stream.of("citation")


def test_a_deleted_file_is_not_used_again(
    seeded: tuple[TestClient, dict[str, str]], documents_db: DbHarness, use: Use
) -> None:
    """DOC-18, for a row lookup that no model is asked about."""

    client, _ = seeded
    rows = [["Tool", "Location", "Cost"], ["Grinder Plover", "Luxor store", "915.25"]]
    file = (FILES["assets"][0], "Tool list", "tools.csv", "\n".join(map(",".join, rows)).encode())
    ids = seed(client, documents_db, {"tools": file})
    token = login(client, documents_db, FINANCE)
    question = "Where is the Grinder Plover and what did it cost?"
    fact = Fact("Grinder Plover", "It is in the Luxor store and cost 915.25.", "Plover, 915.25")
    use(Offline(Reader([fact], missing="refused"), reading=reading("documents")))
    before = ask(client, token, question)
    assert "Luxor store" in said(before)
    admin = login(client, documents_db, "niletech/access-admin")
    assert client.delete(f"/api/v1/documents/{ids['tools']}", headers=auth(admin)).is_success
    after = ask(client, token, question)
    assert "Luxor" not in after.raw and not after.of("citation")
    hidden = replay(client, token, str(before.run_id))
    assert "Luxor" not in hidden.raw
