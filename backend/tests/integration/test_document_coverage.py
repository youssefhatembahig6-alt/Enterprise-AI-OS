"""Plan PR 7 through the API: named reports, budget coverage, access procedures and conflicting
roles, on real PostgreSQL and Qdrant with the fake model. This is evidence for selection,
access and publication; how a real model reads other questions is measured separately."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.engine import Engine

from app.documents import coverage, store
from app.main import create_app
from app.reporting.model_client import FakeModelClient, GatewayBusy
from tests.integration.conftest import (
    DbHarness,
    document_settings,
    login,
    owner_exec,
    tenant_packs,
)
from tests.integration.coverage_support import (
    DOCS,
    EVERYONE,
    FINANCE,
    HIDDEN,
    OVER,
    Q3_REPORT,
    SECRETS,
    seed,
)
from tests.integration.document_support import auth
from tests.integration.report_support import Stream, ask, replay

VENDOR = (
    "# Vendor onboarding policy\n\nA new vendor worth USD {limit} or more needs approval by the"
)
EXTRA: dict[str, tuple[str, str, str]] = {
    # A named report that exists, for a period nobody else has, and one reader only.
    "hidden-report": (
        HIDDEN,
        "NileTech Sales Report Q4 2026",
        Q3_REPORT.replace("Q3 2026", "Q4 2026").replace("119,354,905", "177,077,707"),
    ),
    "hidden-memo": (HIDDEN, "Riyadh office decision memo", "# Memo\n\nThe office opens in May."),
    # The door rules of a place without a readable access procedure.
    "vault": (
        EVERYONE,
        "Archive vault door procedure",
        "# Archive vault door procedure\n\nThe archive vault door opens with a badge. Badge in"
        " and out individually.\n",
    ),
    "vendor-v1": (
        FINANCE,
        "Pilot vendor onboarding policy v1",
        VENDOR.format(limit="11,000") + " Finance Director.\n",
    ),
    "vendor-v2": (
        FINANCE,
        "Pilot vendor onboarding policy v2",
        VENDOR.format(limit="26,000") + " Finance Director.\n",
    ),
    "receipts-policy": (
        EVERYONE,
        "Travel and expense policy",
        "# Expenses\n\nReceipts are required for expenses above USD 35.\n",
    ),
    "receipts-guide": (
        FINANCE,
        "Expense claim guide",
        "# Claims\n\nA receipt is required for expenses over EGP 910.\n",
    ),
}
HIDDEN_WORDS = (*SECRETS, "177,077,707", "Q4 2026", "opens in May")
FIN_21 = "Which departments went over budget in any quarter of FY2026?"
DOC_14 = "What is the net sales figure in the quarterly sales report for Q3 2026?"
TRP_06 = (
    "What was Q3 2026 revenue according to the quarterly sales report, and does it match the"
    " order register?"
)
FINANCE_READER = "niletech/finance-reader"


@pytest.fixture(scope="module", params=[False, True], ids=["plain", "rerank"])
def seeded(
    request: pytest.FixtureRequest,
    documents_db: DbHarness,
    stub_http_url: str,
    qdrant_url: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    prefix = "tc" + uuid.uuid4().hex[:8]
    settings = document_settings(
        documents_db,
        stub_http_url,
        qdrant_url,
        str(tmp_path_factory.mktemp("objects")),
        prefix,
        DOCUMENT_RERANK=request.param,
    )
    with TestClient(create_app(settings)) as client:
        ids = seed(client, documents_db, {**DOCS, **EXTRA})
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


def workflow(client: TestClient) -> Any:
    return client.app.state.report_runner.documents_workflow  # type: ignore[attr-defined]


class Counting(FakeModelClient):
    """The fake model, also counting embeddings and claim checks."""

    embeds = 0
    checks = 0

    def embed_text(self, *args: Any, **kw: Any) -> Any:
        self.embeds += 1
        return super().embed_text(*args, **kw)

    def check(self, pairs: Any, **kw: Any) -> Any:
        self.checks += len(pairs)
        return super().check(pairs, **kw)


@pytest.fixture
def use(
    seeded: tuple[TestClient, dict[str, str]], monkeypatch: pytest.MonkeyPatch
) -> Callable[[dict[str, list[Any]]], Counting]:
    def model(script: dict[str, list[Any]]) -> Counting:
        fake = Counting(script)
        monkeypatch.setattr(workflow(seeded[0]).deps, "model", fake)
        monkeypatch.setattr(seeded[0].app.state, "model", fake)  # type: ignore[attr-defined]
        return fake

    return model


def words(stream: Stream) -> str:
    return "".join(str(f.data["text"]) for f in stream.of("token"))


def refusal(stream: Stream) -> tuple[str, str]:
    assert not stream.of("token") and not stream.of("citation")
    found = stream.done["abstention"]
    return found["code"], found["message"]


def no_leak(stream: Stream) -> None:
    for word in HIDDEN_WORDS:
        assert word not in stream.raw, f"leaked {word}"


def cited(client: TestClient, token: str, stream: Stream) -> str:
    """Every cited passage, opened the way the employee opens it."""

    out = []
    for frame in stream.of("citation"):
        cid = frame.data["citation_id"]
        response = client.get(f"/api/v1/runs/{stream.run_id}/citations/{cid}", headers=auth(token))
        assert response.status_code == 200, response.text
        out.append(json.dumps(response.json(), ensure_ascii=False))
    return "\n".join(out)


# (audit id or variant, account, question, what the answer must and must not contain, citations)
OVERRUNS = [f"{d} exceeded its allocation in {q[0]}" for d, q in OVER.items()]
CFOS = ["Hamdan AlMansoori", "Ziad Bakr", "2 different people"]
PORTAL = ["Operations portal", "48 hours"]
ANSWERS: list[tuple[str, str, str, list[str], list[str], int]] = [
    ("DOC-14", "finance", DOC_14, ["$119,354,905.00", "total revenue"], ["88,410,377"], 1),
    ("FIN-21", "finance", FIN_21, [*OVERRUNS, "USD 54,221.00 over"], ["FY2025"], 9),
    ("OPS-04", "operations", "How do I get access to the data room?", PORTAL, ["badge"], 2),
    ("EXE-09", "executive", "Who is our CFO?", CFOS, [], 2),
    (
        "V2",
        "finance",
        "Read the June management report and give its sales total.",
        ["$41,208,615.00"],
        ["119,354,905"],
        1,
    ),
    ("V3", "finance", "List every unit over allocation.", OVERRUNS, [], 18),
    ("V4", "finance", "Were budgets exceeded in multiple quarters?", ["Yes.", "4 quarters"], [], 9),
    ("V5", "sales", "How do I apply for access to the restricted room?", PORTAL, ["badge"], 2),
    ("V6", "hr", "What notice is required before requesting entry?", PORTAL, ["badge"], 1),
    ("V7", "legal", "Do our records agree on the finance chief?", ["No.", *CFOS], [], 2),
]


@pytest.mark.parametrize("mode", ["auto", "documents"])
@pytest.mark.parametrize("case", ANSWERS, ids=[a[0] for a in ANSWERS])
def test_the_whole_answer_is_published_with_its_passages_and_no_model(
    seeded: Any, documents_db: DbHarness, use: Any, case: Any, mode: str
) -> None:
    _, who, question, wanted, unwanted, citations = case
    client, model = seeded[0], use({})
    token = login(client, documents_db, f"niletech/{who}-reader")
    stream = ask(client, token, question, mode=mode)
    assert stream.done["outcome"] == "published", stream.raw
    text = words(stream)
    assert all(w in text for w in wanted), text
    assert not any(w in text for w in unwanted), text
    spans = [
        (f.data["document_id"], f.data["char_start"], f.data["char_end"])
        for f in stream.of("citation")
    ]
    assert len(spans) == len(set(spans)) == citations  # each passage is one source
    assert (model.calls, model.embeds, model.checks) == ([], 0, 0)
    verification = stream.done["verification"]
    assert verification["claims"] == "fixed_rules" and verification["checker"] is None
    assert verification["quotes"] == "exact_spans_of_cited_versions"
    no_leak(stream)
    passages = cited(client, token, stream)
    for name in re.findall(r"USD [\d,.]+\d|\$[\d,.]+\d|Hamdan AlMansoori|Ziad Bakr", text):
        if " over" not in text[text.index(name) : text.index(name) + len(name) + 5]:
            assert name in passages, name


ARABIC: list[tuple[str, str, str, list[str]]] = [
    (
        "V8",
        "ما قيمة المبيعات المذكورة في التقرير الربع سنوي للربع الثاني من 2026؟",
        "What is the sales value mentioned in the quarterly report for Q2 2026?",
        ["$88,410,377.00", "Q2 2026"],
    ),
    (
        "V9",
        "ما الإدارات التي تجاوزت ميزانيتها خلال السنة المالية؟",
        "Which departments exceeded their budgets during the fiscal year?",
        ["Engineering", "الهندسة", "USD 54,221.00", "2026-Q2"],
    ),
    (
        "V10",
        "من هو المدير المالي وفقًا للمستندات المتاحة؟",
        "Who is the financial manager according to the available documents?",
        ["Hamdan AlMansoori", "Ziad Bakr", "شخصين مختلفين"],
    ),
]


@pytest.mark.parametrize("mode", ["auto", "documents"])
@pytest.mark.parametrize("case", ARABIC, ids=[a[0] for a in ARABIC])
def test_an_arabic_question_gets_the_same_answer_in_fixed_arabic(
    seeded: Any, documents_db: DbHarness, use: Any, case: Any, mode: str
) -> None:
    _, typed, english, wanted = case
    client, model = seeded[0], use({"translate": [json.dumps({"english": english})]})
    token = login(client, documents_db, FINANCE_READER)
    stream = ask(client, token, typed, mode=mode)
    assert stream.done["outcome"] == "published", stream.raw
    arabic = "".join(str(f.data["arabic"]) for f in stream.of("token"))
    assert all(w in arabic for w in wanted), arabic
    assert re.search("[\u0621-\u064a]", arabic)
    # One generation reads the question. The answer is written in Arabic by the rules.
    assert [purpose for purpose, _ in model.calls] == ["translate"]
    assert (model.embeds, model.checks) == (0, 0)
    no_leak(stream)


@pytest.mark.parametrize("mode", ["auto", "documents"])
def test_v1_and_v8_without_a_period_ask_which_report(
    seeded: Any, documents_db: DbHarness, use: Any, mode: str
) -> None:
    client = seeded[0]
    token = login(client, documents_db, FINANCE_READER)
    use({})
    stream = ask(client, token, "What revenue did the quarterly report publish?", mode=mode)
    code, message = refusal(stream)
    assert code == "clarification_needed" and "Q2 2026" in message and "Q3 2026" in message
    no_leak(stream)
    english = "What is the sales value mentioned in the quarterly report?"
    use({"translate": [json.dumps({"english": english})]})
    stream = ask(client, token, "ما قيمة المبيعات المذكورة في التقرير الربع سنوي؟", mode=mode)
    code, message = refusal(stream)
    assert code == "clarification_needed" and "أي تقرير تقصد" in message and "Q2 2026" in message
    no_leak(stream)


# -- what the employee cannot open ----------------------------------------------------------


@pytest.mark.parametrize("mode", ["auto", "documents"])
def test_an_unauthorized_report_and_a_missing_one_are_the_same_refusal(
    seeded: Any, documents_db: DbHarness, use: Any, mode: str
) -> None:
    client = seeded[0]
    use({})
    token = login(client, documents_db, FINANCE_READER)
    streams = [
        ask(client, token, f"What was revenue in the {q} quarterly sales report?", mode=mode)
        for q in ("Q4 2026", "Q1 2024")
    ]
    hidden, missing = streams
    assert refusal(hidden) == refusal(missing)
    assert refusal(hidden)[0] == "no_sources" and "did not read" in refusal(hidden)[1]
    assert [(f.event, sorted(f.data)) for f in hidden.frames] == [
        (f.event, sorted(f.data)) for f in missing.frames
    ]
    no_leak(hidden)
    # The board member opens it, so the refusal above is about access and not about reading.
    board = login(client, documents_db, "niletech/board-member")
    seen = ask(client, board, "What was revenue in the Q4 2026 quarterly sales report?", mode=mode)
    assert "$177,077,707.00" in words(seen)


def test_hidden_competing_records_change_nothing_and_are_seen_by_their_reader(
    seeded: Any, documents_db: DbHarness, use: Any
) -> None:
    client = seeded[0]
    use({})
    board = login(client, documents_db, "niletech/board-member")
    assert "Karim Shaheen" in words(ask(client, board, "Who is our CFO?"))
    assert "Treasury exceeded its allocation in 2025-Q3" in words(ask(client, board, FIN_21))
    reader = login(client, documents_db, FINANCE_READER)
    for question in ("Did Treasury go over budget in FY2026?", "Did Astronomy go over budget?"):
        stream = ask(client, reader, question, mode="documents")
        assert stream.done["outcome"] == "abstained"
        no_leak(stream)


@pytest.mark.parametrize(
    ("who", "question"),
    [
        (
            "niletech/finance-admin",
            "In the pilot vendor onboarding policy, who approves USD 12,000?",
        ),
        ("niletech/finance-admin", FIN_21),
        ("niletech/finance-reader", "Summarize the Riyadh office decision memo"),
        ("niletech/denied-reader", FIN_21),
        ("niletech/denied-reader", DOC_14),
        ("niletech/sales-reader", DOC_14),
        ("isolation-test/finance-reader", FIN_21),
        ("isolation-test/finance-reader", "Who is our CFO?"),
        ("isolation-test/finance-reader", DOC_14),
    ],
)
def test_accounts_without_access_learn_nothing(  # DOC-01, DOC-12 and the tenant boundary
    seeded: Any, documents_db: DbHarness, use: Any, who: str, question: str
) -> None:
    client = seeded[0]
    use({})
    stream = ask(client, login(client, documents_db, who), question, mode="documents")
    code, _ = refusal(stream)
    assert code == "no_sources"
    no_leak(stream)
    for word in ("Engineering", "119,354,905", "AlMansoori", "Finance Director", "Pilot"):
        assert word not in stream.raw.replace(question, "")


def test_a_named_report_is_never_replaced_by_the_register(
    seeded: Any, documents_db: DbHarness, use: Any
) -> None:
    client = seeded[0]
    model = use({})
    token = login(client, documents_db, FINANCE_READER)
    stream = ask(client, token, "What was revenue in the Q1 2026 quarterly sales report?")
    assert refusal(stream)[0] == "no_sources"
    assert stream.frames[0].data["handler"] == "documents" and model.calls == []


# -- mixed scopes, competing limits, versions -----------------------------------------------


def test_trp_06_keeps_the_report_and_the_register_apart(
    seeded: Any, documents_db: DbHarness, use: Any
) -> None:
    client = seeded[0]
    use({})
    token = login(client, documents_db, FINANCE_READER)
    # No sales data here, so the figure is quoted from the report and nothing is put in place
    # of the register's (test_document_coverage_review.py compares the two).
    stream = ask(client, token, TRP_06)
    assert stream.done["outcome"] == "published"
    said = words(stream)
    assert "$119,354,905.00" in said and "could not compare this figure" in said
    assert "What were net sales in Q3 2026?" in said and len(stream.of("citation")) == 1


def answers(quote: str) -> Callable[[list[dict[str, str]]], str]:
    """A model that answers with one quote, from the passage that has it."""

    def step(messages: list[dict[str, str]]) -> str:
        before = messages[-1]["content"].split(quote)[0]
        source = re.findall(r'<source id="(s\d+)"', before)[-1]
        sentence = {"text": quote, "cites": [source], "quote": quote}
        return json.dumps({"answerable": True, "sentences": [sentence]})

    return step


RECEIPTS = "Receipts are required for expenses above USD 35."


def test_trp_07_shows_both_limits_to_who_can_open_both(
    seeded: Any, documents_db: DbHarness, use: Any
) -> None:
    client = seeded[0]
    question = "What receipt threshold applies to my expenses?"
    use({"answer": [answers(RECEIPTS)] * 2})
    both = ask(client, login(client, documents_db, FINANCE_READER), question, mode="documents")
    assert "USD 35" in words(both) and "EGP 910" in words(both), both.raw
    assert len({f.data["document_id"] for f in both.of("citation")}) == 2
    use({"answer": [answers(RECEIPTS)] * 2})
    one = ask(client, login(client, documents_db, "niletech/hr-reader"), question, mode="documents")
    assert "USD 35" in words(one)
    assert "EGP 910" not in one.raw and "Expense claim guide" not in one.raw


def test_doc_15_both_policy_versions_reach_the_model_and_are_published(
    seeded: Any, documents_db: DbHarness, use: Any
) -> None:
    """The rules do not take this question; both versions must still be found and cited."""

    client = seeded[0]
    question = "In the pilot vendor onboarding policy, who approves a new vendor worth USD 12,000?"
    quotes = [VENDOR.format(limit=n).split("\n\n")[1] for n in ("11,000", "26,000")]
    quotes = [q + " Finance Director." for q in quotes]

    def step(messages: list[dict[str, str]]) -> str:
        found = [json.loads(answers(q)(messages))["sentences"][0] for q in quotes]
        return json.dumps({"answerable": True, "sentences": found})

    model = use({"answer": [step] * 2})
    token = login(client, documents_db, FINANCE_READER)
    stream = ask(client, token, question, mode="documents")
    assert stream.done["outcome"] == "published", stream.raw
    assert "USD 11,000" in words(stream) and "USD 26,000" in words(stream)
    titles = {f.data["title"].split("] ")[-1] for f in stream.of("citation")}
    assert titles == {f"Pilot vendor onboarding policy v{n}" for n in (1, 2)}
    assert model.embeds and model.checks  # the ordinary path, with its checks
    no_leak(stream)


def test_ops_04_door_rules_alone_are_refused(
    seeded: Any, documents_db: DbHarness, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = seeded[0]
    use({})
    token = login(client, documents_db, "niletech/operations-reader")
    question = "How do I get access to the archive vault room?"
    door = ask(client, token, "How do I get access to the vault?", mode="documents")
    code, message = refusal(door)
    assert code == "no_sources" and "how to apply for access" in message
    # The same holds when the model writes the answer: the rules' reader is turned off here.
    monkeypatch.setattr(coverage, "plan", lambda *_: None)
    model = use({"answer": [answers("The archive vault door opens with a badge.")] * 2})
    drafted = ask(client, token, question, mode="documents")
    assert any(p == "answer" for p, _ in model.calls)
    assert refusal(drafted)[0] == "no_sources"


def test_another_fact_of_a_named_report_is_searched_in_that_report_only(
    seeded: Any, documents_db: DbHarness, use: Any
) -> None:
    client = seeded[0]
    model = use({})
    token = login(client, documents_db, FINANCE_READER)
    ask(client, token, "What was the Gulf target in the Q3 2026 sales report?", mode="documents")
    prompts = [m[-1]["content"] for p, m in model.calls if p == "answer"]
    read = {t for p in prompts for t in re.findall(r'<source id="s\d+" document="([^"]+)"', p)}
    assert read == {"NileTech Sales Report Q3 2026"}


# -- revocation, changed versions, packs and a busy model -----------------------------------


@pytest.fixture
def without_finance(documents_db: DbHarness) -> Iterator[Callable[[], None]]:
    tenant = documents_db.foundation.tenants["niletech"]
    who = {
        "t": tenant.id,
        "g": tenant.groups["finance-team"].id,
        "u": tenant.users["finance-reader"].id,
    }

    def revoke() -> None:
        owner_exec(
            documents_db,
            "DELETE FROM group_memberships WHERE tenant_id = :t AND group_id = :g AND user_id = :u",
            who,
        )

    yield revoke
    owner_exec(
        documents_db,
        "INSERT INTO group_memberships (tenant_id, group_id, user_id) VALUES (:t, :g, :u)"
        " ON CONFLICT DO NOTHING",
        who,
    )


@pytest.mark.parametrize("node", ["draft", "verify", "publish"])
def test_access_lost_during_the_run_stops_a_rule_made_answer(
    seeded: Any,
    documents_db: DbHarness,
    use: Any,
    without_finance: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
    node: str,
) -> None:
    client = seeded[0]
    use({})
    token = login(client, documents_db, FINANCE_READER)

    def before(name: str, _: Any) -> None:
        if name == node:
            without_finance()

    monkeypatch.setattr(workflow(client).deps, "before_node", before)
    stream = ask(client, token, FIN_21, mode="documents")
    assert stream.done["outcome"] != "published"
    assert "54,221" not in stream.raw and "Engineering" not in stream.raw


def test_losing_one_cited_record_hides_the_whole_answer_afterwards(
    seeded: Any, documents_db: DbHarness, use: Any
) -> None:
    client, ids = seeded
    use({})
    token = login(client, documents_db, FINANCE_READER)
    stream = ask(client, token, FIN_21, mode="documents")
    assert stream.run_id and replay(client, token, stream.run_id).done["outcome"] == "published"
    change = "UPDATE documents SET deleted_at = {} WHERE id = :d"
    owner_exec(documents_db, change.format("now()"), {"d": ids["budget-Legal"]})
    try:
        again = replay(client, token, stream.run_id)
        assert "access_revoked" in again.raw and "Engineering" not in again.raw
    finally:
        owner_exec(documents_db, change.format("NULL"), {"d": ids["budget-Legal"]})


def test_a_record_that_changed_before_verification_is_not_published(
    seeded: Any, documents_db: DbHarness, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = seeded[0]
    use({})
    real, reads = store.load_texts, []

    def changed(conn: Any, ids: Any, limit: int) -> Any:
        found = real(conn, ids, limit)
        reads.append(len(found))
        if len(reads) == 2:  # the second read is the verification's
            key = next(iter(found))
            text = found[key].canonical_text.replace("$119", "$118")
            found[key] = replace(found[key], canonical_text=text)
        return found

    monkeypatch.setattr(store, "load_texts", changed)
    token = login(client, documents_db, FINANCE_READER)
    stream = ask(client, token, DOC_14.replace("net sales", "revenue"), mode="documents")
    assert len(reads) == 2 and stream.done["outcome"] == "abstained"
    assert "118,354" not in stream.raw and "119,354" not in stream.raw


def test_the_disabled_documents_pack_reads_no_record(
    seeded: Any, documents_db: DbHarness, use: Any
) -> None:
    client = seeded[0]
    use({})
    token = login(client, documents_db, FINANCE_READER)
    with tenant_packs(documents_db, "niletech", ["sales_reports", "general"]):
        for question in (FIN_21, "Who is our CFO?", DOC_14):
            stream = ask(client, token, question)
            assert stream.done["outcome"] != "published" or not stream.of("citation")
            for word in ("54,221", "AlMansoori", "119,354,905"):
                assert word not in stream.raw


def test_a_busy_model_does_not_stop_an_answer_that_needs_no_model(
    seeded: Any, documents_db: DbHarness, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = seeded[0]
    model = use({})

    def busy(*_: Any, **__: Any) -> Any:
        raise GatewayBusy

    monkeypatch.setattr(model, "chat", busy)
    monkeypatch.setattr(model, "embed_text", busy)
    token = login(client, documents_db, FINANCE_READER)
    assert ask(client, token, FIN_21).done["outcome"] == "published"
    # A question that needs the model still ends as busy (plan PR 9), not as "no sources".
    other = ask(client, token, "How long do refunds take?", mode="documents")
    assert "model_busy" in other.raw and "no_sources" not in other.raw


def test_the_statements_for_an_answer_do_not_grow_with_its_citations(
    seeded: Any, documents_db: DbHarness, use: Any
) -> None:
    client = seeded[0]
    use({})
    token = login(client, documents_db, FINANCE_READER)
    nine = ask(client, token, FIN_21, mode="documents")
    one = ask(client, token, DOC_14, mode="documents")
    counted: list[int] = []

    def count(*_: Any) -> None:
        counted[-1] += 1

    event.listen(Engine, "before_cursor_execute", count)
    try:
        for stream in (nine, one):
            counted.append(0)
            url = f"/api/v1/runs/{stream.run_id}"
            assert client.get(url, headers=auth(token)).status_code == 200
    finally:
        event.remove(Engine, "before_cursor_execute", count)
    assert len(nine.of("citation")) == 9 and counted[0] == counted[1]
