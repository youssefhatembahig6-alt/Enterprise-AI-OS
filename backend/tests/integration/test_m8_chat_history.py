"""M8 automatic chat routing and private chat history, on real PostgreSQL through the API.

Fake inference, inline dispatch and the NileTech sales import (the M2 report harness):
General replies, verified SQL reports and clarifying questions run end to end. Document
answers need Qdrant and are covered by the document suites; routing to documents is
unit-tested in tests/unit/test_chat_routing.py.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from app.db.engine import tenant_transaction
from app.main import create_app
from app.reporting.model_client import FakeModelClient, GatewayUnavailable
from tests.integration.conftest import (
    DbHarness,
    login,
    owner_exec,
    report_settings,
    tenant_packs,
)
from tests.integration.document_support import auth
from tests.integration.report_support import Frame, parse_sse, replay

FINANCE = "niletech/finance-reader"
SALES = "niletech/sales-reader"
ADMIN = "niletech/access-admin"
OTHER_ORG = "isolation-test/finance-reader"
SALES_Q = "What were fulfilled sales in Q1 2026?"


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    frames: list[Frame]

    def of(self, event: str) -> list[Frame]:
        return [f for f in self.frames if f.event == event]

    @property
    def done(self) -> dict[str, Any]:
        frames = self.of("done")
        assert frames, self.frames
        payload: dict[str, Any] = frames[-1].data
        return payload

    @property
    def first_status(self) -> dict[str, Any]:
        payload: dict[str, Any] = self.of("status")[0].data
        return payload


def chat(client: TestClient, token: str, question: str, **body: Any) -> Reply:
    with client.stream(
        "POST", "/api/v1/chat", json={"question": question, **body}, headers=auth(token)
    ) as response:
        raw = "".join(response.iter_text())
        headers = {k.lower(): v for k, v in response.headers.items()}
        return Reply(response.status_code, headers, parse_sse(raw) if raw else [])


@pytest.fixture(scope="module")
def client(report_db: DbHarness, stub_http_url: str) -> Iterator[TestClient]:
    with TestClient(create_app(report_settings(report_db, stub_http_url))) as c:
        yield c


@pytest.fixture
def token(client: TestClient, report_db: DbHarness) -> Callable[[str], str]:
    return lambda ref: login(client, report_db, ref)


def run_count(db: DbHarness) -> int:
    count: int = owner_exec(db, "SELECT count(*) FROM report_runs").scalar_one()
    return count


def test_hello_gets_a_general_reply_labelled_general(
    client: TestClient, token: Callable[[str], str]
) -> None:
    reply = chat(client, token(FINANCE), "hello")
    assert reply.status == 200
    assert reply.headers["x-handler"] == "general"
    assert reply.first_status["handler"] == "general"
    assert reply.first_status["handler_label"] == "General"
    assert reply.first_status["route_reason"] == "greeting"
    assert reply.done["outcome"] == "published"
    assert reply.done["verification"]["label"] == "general_model_reply_unverified"
    assert reply.headers["x-conversation-id"]


def test_a_sales_question_routes_to_the_verified_sql_report(
    client: TestClient, token: Callable[[str], str]
) -> None:
    reply = chat(client, token(FINANCE), SALES_Q)
    assert reply.headers["x-handler"] == "report"
    assert reply.first_status["handler_label"] == "Sales report (SQL)"
    assert reply.done["outcome"] == "published"
    assert reply.done["verification"]["label"].startswith("figures_verified_")
    assert reply.of("citation"), "the report cites its SQL evidence"


def test_a_vague_request_gets_a_clarifying_question_and_no_run(
    client: TestClient, token: Callable[[str], str], report_db: DbHarness
) -> None:
    before = run_count(report_db)
    reply = chat(client, token(FINANCE), "the numbers?")
    assert reply.status == 200
    assert reply.headers["x-handler"] == "clarify"
    assert "x-run-id" not in reply.headers
    assert reply.done["abstention"]["code"] == "clarification_needed"
    assert "sales figures" in reply.done["abstention"]["message"]
    assert run_count(report_db) == before
    conversation = reply.headers["x-conversation-id"]
    detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(token(FINANCE)))
    [turn] = detail.json()["turns"]
    assert turn["handler"] == "clarify" and turn["run_id"] is None
    assert turn["reply"] == reply.done["abstention"]["message"]


def test_a_report_request_without_a_period_is_asked_for_one(
    client: TestClient, token: Callable[[str], str]
) -> None:
    question = "send a report for the manager by the details of the transactions last montsh"
    reply = chat(client, token(FINANCE), question)
    assert reply.headers["x-handler"] == "report"
    assert reply.done["abstention"]["code"] == "clarification_needed"
    assert "Which month or quarter?" in reply.done["abstention"]["message"]


def arabic_client(
    db: DbHarness, stub_http_url: str, english: str | Exception
) -> tuple[TestClient, FakeModelClient]:
    step = english if isinstance(english, Exception) else json.dumps({"english": english})
    model = FakeModelClient({"translate": [step]})
    return TestClient(create_app(report_settings(db, stub_http_url), model=model)), model


@pytest.mark.parametrize(
    ("date_text", "translated"),
    [("30 يونيو 2026", "June 30, 2026"), ("٣٠ يونيو ٢٠٢٦", "June 30 2026")],
)
def test_arabic_invoice_snapshot(
    report_db: DbHarness, stub_http_url: str, date_text: str, translated: str
) -> None:
    question = f"كم عدد الفواتير المتأخرة في {date_text}؟"
    app, _ = arabic_client(
        report_db, stub_http_url, f"How many overdue invoices were there on {translated}?"
    )
    with app as client:
        reply = chat(client, login(client, report_db, FINANCE), question)
        assert reply.headers["x-handler"] == "report"
        assert reply.done["outcome"] == "published"
        [table] = [f.data for f in reply.of("token") if f.data["part"] == "table"]
        assert "548" in table["arabic"] and "178,299,557.94" in table["arabic"]
        assert "2026-06-30" in table["arabic"]


def test_an_arabic_sales_question_gets_the_verified_report(
    report_db: DbHarness, stub_http_url: str
) -> None:
    question = "كم كانت المبيعات في الربع الأول من عام ٢٠٢٦؟"
    english = "What were the sales in Q1 2026?"
    app, model = arabic_client(report_db, stub_http_url, english)
    with app as client:
        token = login(client, report_db, FINANCE)
        key = "arabic-" + uuid.uuid4().hex[:12]
        reply = chat(client, token, question, client_request_id=key)
        assert reply.headers["x-handler"] == "report"
        assert reply.done["outcome"] == "published"
        [shown] = [f.data for f in reply.of("status") if f.data["step"] == "translation"]
        assert english in shown["label"]
        # The figures in Arabic come from a fixed sentence, not from the model.
        [table] = [f.data for f in reply.of("token") if f.data["part"] == "table"]
        assert "الربع الأول من 2026" in table["arabic"]
        for cell in table["table"]["rows"][0]:
            assert cell["display"] in table["arabic"]
        # History keeps what the employee typed; a retry is not translated again.
        conversation = reply.headers["x-conversation-id"]
        detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(token)).json()
        assert detail["title"] == question
        assert [t["question"] for t in detail["turns"]] == [question]
        again = chat(client, token, question, client_request_id=key)
        assert again.headers["x-run-id"] == reply.headers["x-run-id"]
        assert [purpose for purpose, _ in model.calls].count("translate") == 1


def reading_client(
    db: DbHarness, stub_http_url: str, **fields: object
) -> tuple[TestClient, FakeModelClient]:
    model = FakeModelClient({"understand": [json.dumps(fields)]})
    return TestClient(create_app(report_settings(db, stub_http_url), model=model)), model


def test_a_comparison_queries_both_periods_and_calculates_the_answer(
    report_db: DbHarness, stub_http_url: str
) -> None:
    question = "which was better, the first quarter of 2026 or the third quarter of 2025?"
    app, model = reading_client(
        report_db, stub_http_url, about="sales", periods=["Q1 2026", "Q3 2025"], want="compare"
    )
    with app as client:
        token = login(client, report_db, FINANCE)
        reply = chat(client, token, question)
        assert reply.done["outcome"] == "published"
        assert reply.done["verification"]["label"] == "figures_verified_sentences_calculated"
        [table] = [f.data for f in reply.of("token") if f.data["part"] == "table"]
        assert table["table"]["row_labels"] == ["Q1 2026", "Q3 2025"]
        nets = [row[1]["display"] for row in table["table"]["rows"]]
        assert nets == ["USD 80,934,385.00", "USD 66,567,980.00"]
        text = [f.data["text"] for f in reply.of("token") if f.data["part"] == "text"]
        assert "higher in Q1 2026 than in Q3 2025, by USD 14,366,405.00 (21.6% more)" in text[0]
        # Each figure opens the evidence of its own query.
        cited = {f.data["citation_id"]: f.data["evidence_id"] for f in reply.of("citation")}
        assert len(cited) == 8
        ids = [{cell["ref"]["evidence_id"] for cell in row} for row in table["table"]["rows"]]
        assert ids[0] == {cited["c1"]} and ids[1] == {cited["c5"]} and ids[0] != ids[1]
        periods = []
        for evidence in (cited["c1"], cited["c5"]):
            found = client.get(f"/api/v1/evidence/{evidence}", headers=auth(token)).json()
            assert found["integrity"] == "verified"
            periods.append(found["semantics"]["report"]["period"]["label"])
        assert periods == ["Q1 2026", "Q3 2025"]
    # No model wrote the comparison.
    assert [purpose for purpose, _ in model.calls] == ["understand", "sql", "sql"]


@pytest.mark.parametrize(
    ("question", "fields", "said"),
    [
        (
            "what was the average order value in Q1 2026?",
            {"want": "average", "periods": ["Q1 2026"]},
            "worth USD 278,125.03 without tax",
        ),
        (
            "we sold 90 million in Q1 2026, right?",
            {"want": "check", "periods": ["Q1 2026"], "claim": "90 million"},
            "No. Net sales (without tax) in Q1 2026 were USD 80,934,385.00, not 90 million",
        ),
        (
            "we sold 81 million in Q1 2026, right?",
            {"want": "check", "periods": ["Q1 2026"], "claim": "81 million"},
            "Yes. Net sales (without tax) in Q1 2026 were USD 80,934,385.00, which rounds to",
        ),
        (
            "we had 290 orders in Q1 2026, right?",
            {"want": "check", "periods": ["Q1 2026"], "claim": "290"},
            "No. There were 291 fulfilled orders in Q1 2026, not 290.",
        ),
    ],
)
def test_an_average_or_a_stated_amount_gets_a_direct_answer(
    report_db: DbHarness, stub_http_url: str, question: str, fields: dict[str, Any], said: str
) -> None:
    app, _ = reading_client(report_db, stub_http_url, about="sales", **fields)
    with app as client:
        reply = chat(client, login(client, report_db, FINANCE), question)
    assert reply.done["outcome"] == "published"
    text = [f.data["text"] for f in reply.of("token") if f.data["part"] == "text"]
    assert said in text[0]


def test_longer_periods_are_reported_and_only_when_the_data_holds_them(
    report_db: DbHarness, stub_http_url: str
) -> None:
    def said(question: str, period: str) -> Reply:
        fields = {"about": "sales", "periods": [period], "want": "total"}
        app, _ = reading_client(report_db, stub_http_url, **fields)
        with app as client:
            return chat(client, login(client, report_db, FINANCE), question)

    half = said("sales for the first half of 2026", "January to June 2026")
    [table] = [f.data for f in half.of("token") if f.data["part"] == "table"]
    assert table["title"].endswith("January to June 2026")
    assert table["table"]["rows"][0][1]["display"] == "USD 170,775,809.00"
    # 2026-12-08 review: a year the data covers in part is answered for that part.
    late = said("sales in 2026", "2026")
    assert late.done["outcome"] == "published"
    text_ = [f.data["text"] for f in late.of("token") if f.data["part"] == "text"]
    assert text_[0].startswith("2026 sales through 30 June were USD 170,775,809.00")
    early = said("sales in 2024", "2024")
    assert early.done["outcome"] == "published"
    early_text = " ".join(f.data["text"] for f in early.of("token") if f.data["part"] == "text")
    assert (
        "1 July to 31 December 2024 is covered" in early_text
        or "July to December 2024" in early_text
    )
    before = said("sales in 2023", "2023").done["abstention"]
    assert before["code"] == "period_unavailable"
    assert "not a zero-sales result" in before["message"]


def test_a_follow_up_continues_the_employees_own_chat(
    report_db: DbHarness, stub_http_url: str
) -> None:
    readings = [
        {"about": "sales", "periods": ["last month"], "want": "total"},
        {"about": "sales", "periods": ["last month"], "want": "total", "follow_up": True},
    ]
    model = FakeModelClient({"understand": [json.dumps(r) for r in readings]})
    app = TestClient(create_app(report_settings(report_db, stub_http_url), model=model))
    with app as client:
        token = login(client, report_db, FINANCE)
        first = chat(client, token, "how much did we sell last month")
        conversation = first.headers["x-conversation-id"]
        reply = chat(client, token, "and the month before?", conversation_id=conversation)
    labels = {f.data["step"]: f.data["label"] for f in reply.of("status")}
    assert "May 2026" in labels["reading"]
    sent = [messages[-1]["content"] for purpose, messages in model.calls if purpose == "understand"]
    assert sent[0] == "how much did we sell last month"
    # The earlier question with the period its report showed, and no figures.
    assert "- What were fulfilled sales in June 2026?" in sent[1]
    assert "USD" not in sent[1]


def test_the_other_questions_of_a_message_are_named_for_the_client(
    report_db: DbHarness, stub_http_url: str
) -> None:
    question = "what were sales in march 2026, and how many days off do i get?"
    parts = ["What were sales in March 2026?", "How many days of annual leave do I get?"]
    app, _ = reading_client(report_db, stub_http_url, about="sales", parts=parts)
    with app as client:
        token = login(client, report_db, FINANCE)
        reply = chat(client, token, question)
        assert reply.headers["x-handler"] == "report"
        assert json.loads(unquote(reply.headers["x-next-questions"])) == parts[1:]
        conversation = reply.headers["x-conversation-id"]
        detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(token)).json()
        assert [t["question"] for t in detail["turns"]] == [question]


def test_a_freely_worded_sales_question_gets_the_verified_report(
    report_db: DbHarness, stub_http_url: str
) -> None:
    question = "net sales in first quarter"
    app, model = reading_client(
        report_db, stub_http_url, about="sales", periods=["Q1"], want="total", question="?"
    )
    with app as client:
        token = login(client, report_db, FINANCE)
        key = "reading-" + uuid.uuid4().hex[:12]
        reply = chat(client, token, question, client_request_id=key)
        assert reply.headers["x-handler"] == "report"
        assert reply.done["outcome"] == "published"
        labels = {f.data["step"]: f.data["label"] for f in reply.of("status")}
        assert "most recent Q1" in labels["reading"]
        assert "Q1 2026 (sales data up to 30 June 2026)" in labels["routing"]
        conversation = reply.headers["x-conversation-id"]
        detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(token)).json()
        assert [t["question"] for t in detail["turns"]] == [question]
        again = chat(client, token, question, client_request_id=key)
        assert again.headers["x-run-id"] == reply.headers["x-run-id"]
        assert [purpose for purpose, _ in model.calls].count("understand") == 1


def test_a_period_after_the_data_names_the_latest_one(
    client: TestClient, token: Callable[[str], str]
) -> None:
    reply = chat(client, token(FINANCE), "what is the net sales in the last quarter of 2026")
    assert reply.done["abstention"]["code"] == "period_unavailable"
    message = reply.done["abstention"]["message"]
    assert "up to 30 June 2026" in message
    assert "Q4 2026" in message and "Q2 2026" in message


def test_the_end_of_the_data_is_not_told_without_access(
    report_db: DbHarness, stub_http_url: str
) -> None:
    app, _ = reading_client(report_db, stub_http_url, about="sales", periods=["last quarter"])
    with app as client:
        denied = login(client, report_db, "niletech/denied-reader")
        reply = chat(client, denied, "give me sales in last quarter")
    assert reply.done["abstention"]["code"] == "no_accessible_data"
    shown = json.dumps([f.data for f in reply.frames])
    assert "June" not in shown and "Q2" not in shown


def test_a_sales_ranking_gets_no_total_and_no_run(report_db: DbHarness, stub_http_url: str) -> None:
    before = run_count(report_db)
    app, _ = reading_client(
        report_db, stub_http_url, about="sales", periods=["Q2 2026"], want="other"
    )
    with app as client:
        token = login(client, report_db, FINANCE)
        reply = chat(client, token, "did money from selling go up in the second quarter of 2026")
    assert reply.headers["x-handler"] == "clarify"
    assert run_count(report_db) == before


def test_an_arabic_period_after_the_data_is_explained_in_arabic(
    report_db: DbHarness, stub_http_url: str
) -> None:
    app, _ = arabic_client(report_db, stub_http_url, "What were the sales in Q4 2026?")
    with app as client:
        reply = chat(client, login(client, report_db, FINANCE), "كم المبيعات في آخر ربع من 2026؟")
    message = reply.done["abstention"]["message"]
    assert "30 يونيو 2026" in message and "up to 30 June 2026" in message


def test_an_arabic_general_question_is_answered_from_the_original(
    report_db: DbHarness, stub_http_url: str
) -> None:
    app, model = arabic_client(report_db, stub_http_url, "Hello")
    with app as client:
        reply = chat(client, login(client, report_db, FINANCE), "مرحبا")
    assert reply.headers["x-handler"] == "general"
    assert not [f for f in reply.of("status") if f.data["step"] == "translation"]
    [prompt] = [messages for purpose, messages in model.calls if purpose == "general"]
    assert prompt[-1]["content"] == "مرحبا"


@pytest.mark.parametrize("english", ["What were the sales in Q2 2026?", GatewayUnavailable("down")])
def test_an_unreliable_translation_asks_again_and_creates_no_run(
    report_db: DbHarness, stub_http_url: str, english: str | Exception
) -> None:
    before = run_count(report_db)
    app, _ = arabic_client(report_db, stub_http_url, english)
    with app as client:
        reply = chat(client, login(client, report_db, FINANCE), "كم المبيعات في الربع الأول 2026؟")
    assert reply.headers["x-handler"] == "clarify"
    assert "ask in English" in reply.done["abstention"]["message"]
    assert run_count(report_db) == before


@pytest.mark.parametrize(
    ("question", "changed"),
    [
        ("هل تم دفع الفاتورة INV-12345؟", "Was order SO-12345 paid?"),
        ("هل الرصيد سالب 250 دولار؟", "Is the balance USD 250?"),
        ("هل الرسوم 15%؟", "Is the fee USD 15?"),
    ],
)
def test_changed_question_facts_stop_before_retrieval(
    report_db: DbHarness, stub_http_url: str, question: str, changed: str
) -> None:
    before = run_count(report_db)
    app, model = arabic_client(report_db, stub_http_url, changed)
    with app as client:
        reply = chat(client, login(client, report_db, FINANCE), question)
    assert reply.headers["x-handler"] == "clarify"
    assert [purpose for purpose, _ in model.calls] == ["translate"]
    assert run_count(report_db) == before


def test_explicit_modes_still_run_their_handler(
    client: TestClient, token: Callable[[str], str]
) -> None:
    reply = chat(client, token(FINANCE), "hello", mode="report")
    assert reply.headers["x-handler"] == "report"
    assert reply.done["abstention"]["code"] == "clarification_needed"  # the report's own


def test_conversations_persist_and_reopen_through_the_run(
    client: TestClient, token: Callable[[str], str]
) -> None:
    first = chat(client, token(FINANCE), "Give me one tip for clear emails.")
    conversation = first.headers["x-conversation-id"]
    second = chat(client, token(FINANCE), SALES_Q, conversation_id=conversation)
    assert second.headers["x-conversation-id"] == conversation

    # A fresh sign-in (new token) still sees it: history lives on the server.
    fresh = token(FINANCE)
    listed = client.get("/api/v1/conversations", headers=auth(fresh)).json()["conversations"]
    mine = next(c for c in listed if c["conversation_id"] == conversation)
    assert mine["title"] == "Give me one tip for clear emails."
    assert listed[0]["conversation_id"] == conversation  # most recently used first

    detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(fresh)).json()
    assert [(t["question"], t["handler"], t["handler_label"]) for t in detail["turns"]] == [
        ("Give me one tip for clear emails.", "general", "General"),
        (SALES_Q, "report", "Sales report (SQL)"),
    ]
    assert detail["turns"][1]["run_id"] == second.headers["x-run-id"]
    # The answer is replayed from the run, with the handler label in its first event.
    again = replay(client, fresh, detail["turns"][1]["run_id"])
    assert again.status_code == 200
    assert again.of("status")[0].data["handler"] == "report"
    assert again.done["outcome"] == "published"
    saved = detail["turns"][1]
    assert second.done["duration_ms"] == saved["duration_ms"] == again.done["duration_ms"]
    assert second.done["duration_ms"] >= 0
    assert second.done["finished_at"] == again.done["finished_at"]
    assert second.done["finished_at"].replace("+00:00", "Z") == saved["finished_at"]


def test_retrying_a_request_adds_no_second_turn(
    client: TestClient, token: Callable[[str], str]
) -> None:
    key = "retry-" + uuid.uuid4().hex[:12]
    first = chat(client, token(FINANCE), "hello", client_request_id=key)
    conversation = first.headers["x-conversation-id"]
    again = chat(
        client, token(FINANCE), "hello", client_request_id=key, conversation_id=conversation
    )
    assert again.headers["x-run-id"] == first.headers["x-run-id"]
    detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(token(FINANCE)))
    assert len(detail.json()["turns"]) == 1


def rows(db: DbHarness) -> dict[str, int]:
    return {
        table: owner_exec(db, f"SELECT count(*) FROM {table}").scalar_one()  # noqa: S608
        for table in ("report_runs", "report_jobs", "chat_conversations", "chat_turns")
    }


def added(db: DbHarness, before: dict[str, int]) -> dict[str, int]:
    return {table: count - before[table] for table, count in rows(db).items()}


def lock_waiters(db: DbHarness) -> int:
    waiting: int = owner_exec(
        db,
        "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a USING (pid)"
        " WHERE NOT l.granted AND a.datname = current_database()",
    ).scalar_one()
    return waiting


@pytest.mark.parametrize("supplied", [False, True], ids=["new_conversation", "own_conversation"])
def test_concurrent_requests_with_one_key_share_one_run_turn_and_conversation(
    client: TestClient, token: Callable[[str], str], report_db: DbHarness, supplied: bool
) -> None:
    """The first request is held just before it inserts its turn. The second one is sent
    then, and the first continues only once the second waits for it on a database lock (or
    has reached the same insert, which is the race this guards against)."""

    owner = token(FINANCE)
    body: dict[str, Any] = {"client_request_id": "race-" + uuid.uuid4().hex[:12]}
    if supplied:
        body["conversation_id"] = chat(client, owner, "hello").headers["x-conversation-id"]
    before = rows(report_db)
    engine = client.app.state.engine  # type: ignore[attr-defined]
    first_holds, second_arrived = threading.Event(), threading.Event()

    def hold(_conn: Any, _cur: Any, statement: str, *_: Any) -> None:
        if not statement.startswith("INSERT INTO chat_turns"):
            return
        if first_holds.is_set():
            second_arrived.set()
            return
        first_holds.set()
        deadline = time.monotonic() + 20
        while not second_arrived.is_set() and not lock_waiters(report_db):
            assert time.monotonic() < deadline, "the second request never overlapped"
            time.sleep(0.01)

    # No lifespan: the module's client already runs the app. A server error is a status here.
    racer = TestClient(client.app, raise_server_exceptions=False)
    event.listen(engine, "before_cursor_execute", hold)
    try:
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(chat, racer, owner, "hello", **body)
            assert first_holds.wait(20)
            second = pool.submit(chat, racer, owner, "hello", **body)
            replies = [first.result(60), second.result(60)]
    finally:
        event.remove(engine, "before_cursor_execute", hold)

    assert [r.status for r in replies] == [200, 200]
    assert [r.done["outcome"] for r in replies] == ["published", "published"]
    assert replies[0].frames == replies[1].frames
    [run_id] = {r.headers["x-run-id"] for r in replies}
    [conversation] = {r.headers["x-conversation-id"] for r in replies}
    if supplied:
        assert conversation == body["conversation_id"]
    assert added(report_db, before) == {
        "report_runs": 1,
        "report_jobs": 1,
        "chat_conversations": 0 if supplied else 1,
        "chat_turns": 1,
    }
    detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(owner)).json()
    assert [t["run_id"] for t in detail["turns"]].count(run_id) == 1


def test_a_retry_returns_the_first_requests_conversation_and_handler(
    client: TestClient, token: Callable[[str], str], report_db: DbHarness
) -> None:
    owner = token(FINANCE)
    other = chat(client, owner, "hello").headers["x-conversation-id"]
    key = "retry-" + uuid.uuid4().hex[:12]
    first = chat(client, owner, "hello", client_request_id=key)
    before = rows(report_db)
    for body in ({}, {"conversation_id": other}, {"mode": "report"}):
        again = chat(client, owner, "hello", client_request_id=key, **body)
        for header in ("x-run-id", "x-conversation-id", "x-handler"):
            assert again.headers[header] == first.headers[header]
    assert set(added(report_db, before).values()) == {0}
    # The key belongs to its owner: another employee's request with it is a new one.
    sales = token(SALES)
    theirs = chat(client, sales, "hello", client_request_id=key)
    assert theirs.headers["x-run-id"] != first.headers["x-run-id"]
    created = theirs.headers["x-conversation-id"]
    assert created != first.headers["x-conversation-id"]
    # Later tests expect this employee to have no history.
    assert client.delete(f"/api/v1/conversations/{created}", headers=auth(sales)).is_success


@pytest.fixture
def set_packs(
    client: TestClient, token: Callable[[str], str], report_db: DbHarness
) -> Iterator[Callable[[list[str]], None]]:
    """Change NileTech's packs through the settings API; restored after the test."""

    admin = token(ADMIN)

    def put(packs: list[str]) -> None:
        response = client.put(
            "/api/v1/admin/tenant/settings", json={"enabled_packs": packs}, headers=auth(admin)
        )
        assert response.status_code == 200, response.text

    with tenant_packs(report_db, "niletech", [*WITHOUT_GENERAL, "general"]):
        yield put


WITHOUT_GENERAL = ["documents", "sales_reports", "legal", "code", "actions"]


@pytest.mark.parametrize("mode", ["auto", "general"])
def test_a_retry_after_general_was_disabled_returns_the_original_run(
    client: TestClient,
    token: Callable[[str], str],
    report_db: DbHarness,
    set_packs: Callable[[list[str]], None],
    mode: str,
) -> None:
    owner = token(FINANCE)
    body = {"client_request_id": "packs-" + uuid.uuid4().hex[:12], "mode": mode}
    first = chat(client, owner, "hello", **body)
    assert first.headers["x-handler"] == "general"
    set_packs(WITHOUT_GENERAL)
    before = rows(report_db)

    again = chat(client, owner, "hello", **body)
    assert again.status == 200
    for header in ("x-run-id", "x-conversation-id", "x-handler"):
        assert again.headers[header] == first.headers[header]
    assert again.frames == first.frames
    assert again.frames == replay(client, owner, first.headers["x-run-id"]).frames
    assert set(added(report_db, before).values()) == {0}

    # New work still follows the current packs: another key, and the same key used by
    # another employee, who must not reach this run.
    sales = token(SALES)
    for who, key in ((owner, "packs-" + uuid.uuid4().hex[:12]), (sales, body["client_request_id"])):
        new = chat(client, who, "hello", client_request_id=key, mode=mode)
        assert "x-run-id" not in new.headers
        if mode == "auto":
            assert new.headers["x-handler"] == "clarify"
            created = new.headers["x-conversation-id"]
            client.delete(f"/api/v1/conversations/{created}", headers=auth(who))
        else:
            assert new.status == 403
    assert set(added(report_db, before).values()) == {0}

    # A signed-out session cannot use the key either.
    assert client.post("/api/v1/auth/logout", headers=auth(owner)).is_success
    assert chat(client, owner, "hello", **body).status == 401


def test_a_retry_rechecks_access_to_the_original_answer(
    client: TestClient,
    token: Callable[[str], str],
    report_db: DbHarness,
    set_packs: Callable[[list[str]], None],
    revoke_finance_team: Callable[[], None],
) -> None:
    key = "access-" + uuid.uuid4().hex[:12]
    first = chat(client, token(FINANCE), SALES_Q, client_request_id=key)
    assert first.of("token") and first.done["outcome"] == "published"
    set_packs(["documents"])
    revoke_finance_team()
    before = rows(report_db)
    again = chat(client, token(FINANCE), SALES_Q, client_request_id=key)
    assert again.headers["x-run-id"] == first.headers["x-run-id"]
    assert [f.data["code"] for f in again.of("error")] == ["access_revoked"]
    assert not again.of("token") and not again.of("citation") and not again.of("done")
    assert set(added(report_db, before).values()) == {0}


def test_a_retry_overlapping_the_first_request_is_not_routed_by_new_packs(
    client: TestClient,
    token: Callable[[str], str],
    report_db: DbHarness,
    set_packs: Callable[[list[str]], None],
) -> None:
    """The first request is held after it was routed to General and before its run exists.
    General is disabled, and the retry is sent. It must wait for the first request."""

    owner = token(FINANCE)
    body = {"client_request_id": "overlap-" + uuid.uuid4().hex[:12]}
    before = rows(report_db)
    engine = client.app.state.engine  # type: ignore[attr-defined]
    holding, release = threading.Event(), threading.Event()

    def hold(_conn: Any, _cur: Any, statement: str, *_: Any) -> None:
        if "INSERT INTO report_runs" in statement and not holding.is_set():
            holding.set()
            assert release.wait(30)

    racer = TestClient(client.app, raise_server_exceptions=False)
    event.listen(engine, "before_cursor_execute", hold)
    try:
        with ThreadPoolExecutor(2) as pool:
            try:
                first = pool.submit(chat, racer, owner, "hello", **body)
                assert holding.wait(20)
                set_packs(WITHOUT_GENERAL)
                second = pool.submit(chat, racer, owner, "hello", **body)
                deadline = time.monotonic() + 20
                while not second.done() and not lock_waiters(report_db):
                    assert time.monotonic() < deadline
                    time.sleep(0.01)
            finally:
                release.set()
            replies = [first.result(60), second.result(60)]
    finally:
        event.remove(engine, "before_cursor_execute", hold)

    assert [r.status for r in replies] == [200, 200]
    for header in ("x-run-id", "x-conversation-id", "x-handler"):
        assert replies[0].headers[header] == replies[1].headers[header]
    assert replies[0].frames == replies[1].frames
    assert added(report_db, before) == {
        "report_runs": 1,
        "report_jobs": 1,
        "chat_conversations": 1,
        "chat_turns": 1,
    }


def test_a_retry_does_not_bring_back_a_deleted_conversation(
    client: TestClient, token: Callable[[str], str], report_db: DbHarness
) -> None:
    owner = token(FINANCE)
    key = "retry-" + uuid.uuid4().hex[:12]
    first = chat(client, owner, "hello", client_request_id=key)
    conversation = first.headers["x-conversation-id"]
    client.delete(f"/api/v1/conversations/{conversation}", headers=auth(owner))
    before = rows(report_db)
    again = chat(client, owner, "hello", client_request_id=key)
    assert again.status == 200
    assert again.headers["x-run-id"] == first.headers["x-run-id"]
    assert "x-conversation-id" not in again.headers
    assert set(added(report_db, before).values()) == {0}


def test_a_conversation_deleted_during_the_request_leaves_no_run(
    client: TestClient,
    token: Callable[[str], str],
    report_db: DbHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = token(FINANCE)
    conversation = chat(client, owner, "hello").headers["x-conversation-id"]
    history = client.app.state.chat_history  # type: ignore[attr-defined]
    check = history.earlier_questions

    def check_then_delete(ctx: Any, conversation_id: uuid.UUID) -> list[str]:
        earlier: list[str] = check(ctx, conversation_id)
        history.delete(ctx, conversation_id)
        return earlier

    monkeypatch.setattr(history, "earlier_questions", check_then_delete)
    before = rows(report_db)
    assert chat(client, owner, "hello", conversation_id=conversation).status == 404
    assert added(report_db, before) == {
        "report_runs": 0,
        "report_jobs": 0,
        "chat_conversations": -1,
        "chat_turns": -1,
    }


@pytest.mark.parametrize("mode", ["auto", "general", "report"])
@pytest.mark.parametrize("question", ["", " ", " \t\r\n ", "\u00a0\u2003", "\x1c\x1f"])
def test_a_blank_question_is_refused_and_creates_nothing(
    client: TestClient,
    token: Callable[[str], str],
    report_db: DbHarness,
    question: str,
    mode: str,
) -> None:
    owner = token(FINANCE)
    before = rows(report_db)
    response = client.post(
        "/api/v1/chat", json={"question": question, "mode": mode}, headers=auth(owner)
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert "body.question" in response.json()["error"]["message"]
    assert set(added(report_db, before).values()) == {0}


def test_another_employee_cannot_list_open_append_to_or_delete_it(
    client: TestClient, token: Callable[[str], str], report_db: DbHarness
) -> None:
    owner = token(FINANCE)
    conversation = chat(client, owner, "hello").headers["x-conversation-id"]
    for intruder_ref in (SALES, OTHER_ORG):
        intruder = token(intruder_ref)
        listed = client.get("/api/v1/conversations", headers=auth(intruder)).json()
        assert conversation not in {c["conversation_id"] for c in listed["conversations"]}
        opened = client.get(f"/api/v1/conversations/{conversation}", headers=auth(intruder))
        assert opened.status_code == 404
        assert opened.json()["error"]["code"] == "not_found"
        before = run_count(report_db)
        appended = chat(client, intruder, "hello", conversation_id=conversation)
        assert appended.status == 404
        assert run_count(report_db) == before, "no run for a foreign conversation"
        deleted = client.delete(f"/api/v1/conversations/{conversation}", headers=auth(intruder))
        assert deleted.status_code == 404
    # Unknown ids look the same as foreign ones.
    unknown = client.get(f"/api/v1/conversations/{uuid.uuid4()}", headers=auth(owner))
    assert unknown.status_code == 404
    # The owner still has it, unchanged.
    detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(owner)).json()
    assert len(detail["turns"]) == 1
    assert client.get("/api/v1/conversations").status_code == 401


def test_search_finds_words_in_the_callers_own_questions(
    client: TestClient, token: Callable[[str], str]
) -> None:
    def found(ref: str, query: str) -> list[tuple[str, str]]:
        path = "/api/v1/conversations/search"
        reply = client.post(path, json={"query": query}, headers=auth(token(ref)))
        assert reply.status_code == 200, reply.text
        return [(c["conversation_id"], c["question"]) for c in reply.json()["conversations"]]

    first = chat(client, token(FINANCE), "hello zebra")
    conversation = first.headers["x-conversation-id"]
    chat(client, token(FINANCE), "Hello 100% Quagga_x", conversation_id=conversation)
    other = chat(client, token(FINANCE), "مرحبا zebra").headers["x-conversation-id"]
    # A later question of the chat is found too, in any case and word order.
    assert found(FINANCE, "quagga HELLO") == [(conversation, "Hello 100% Quagga_x")]
    assert {c for c, _ in found(FINANCE, "zebra")} == {conversation, other}
    assert found(FINANCE, "مرحبا zebra") == [(other, "مرحبا zebra")]
    # Words are plain text, not patterns, and must all be in one question.
    assert found(FINANCE, "100% quagga_") == [(conversation, "Hello 100% Quagga_x")]
    assert (
        found(FINANCE, "zebr_") == found(FINANCE, "zebra quagga") == found(FINANCE, " \x00") == []
    )
    assert found("niletech/sales-reader", "zebra") == []  # only one's own chats
    assert client.post("/api/v1/conversations/search", json={"query": "zebra"}).status_code == 401
    client.delete(f"/api/v1/conversations/{conversation}", headers=auth(token(FINANCE)))
    assert [c for c, _ in found(FINANCE, "zebra")] == [other]


def test_the_owner_deletes_a_conversation_and_it_stays_gone(
    client: TestClient, token: Callable[[str], str], report_db: DbHarness
) -> None:
    owner = token(FINANCE)
    reply = chat(client, owner, "hello")
    conversation = reply.headers["x-conversation-id"]
    assert (
        client.delete(f"/api/v1/conversations/{conversation}", headers=auth(owner)).status_code
        == 204
    )
    fresh = token(FINANCE)
    listed = client.get("/api/v1/conversations", headers=auth(fresh)).json()["conversations"]
    assert conversation not in {c["conversation_id"] for c in listed}
    assert (
        client.get(f"/api/v1/conversations/{conversation}", headers=auth(fresh)).status_code == 404
    )
    assert (
        client.delete(f"/api/v1/conversations/{conversation}", headers=auth(fresh)).status_code
        == 404
    )
    turns = owner_exec(
        report_db,
        "SELECT count(*) FROM chat_turns WHERE conversation_id = :c",
        {"c": conversation},
    ).scalar_one()
    assert turns == 0
    audit = owner_exec(
        report_db,
        "SELECT count(*) FROM audit_events WHERE action = 'chat.conversation.delete'"
        " AND details->>'conversation_id' = :c",
        {"c": conversation},
    ).scalar_one()
    assert audit == 1
    # Appending to a deleted conversation is refused like a foreign one.
    assert chat(client, fresh, "hello", conversation_id=conversation).status == 404


def test_the_database_enforces_owner_only_history(
    client: TestClient, token: Callable[[str], str], report_db: DbHarness
) -> None:
    """Even a query without an owner filter sees and changes only the session's rows."""

    conversation = chat(client, token(FINANCE), "hello").headers["x-conversation-id"]
    tenant = report_db.foundation.tenants["niletech"]
    sales = tenant.users["sales-reader"].id
    finance = tenant.users["finance-reader"].id
    engine = client.app.state.engine  # type: ignore[attr-defined]
    with tenant_transaction(engine, tenant.id, sales) as conn:
        assert conn.execute(text("SELECT count(*) FROM chat_conversations")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM chat_turns")).scalar_one() == 0
        gone = conn.execute(
            text("DELETE FROM chat_conversations WHERE id = :c"), {"c": conversation}
        ).rowcount
        assert gone == 0
    with (
        pytest.raises(Exception, match="row-level security"),
        tenant_transaction(engine, tenant.id, sales) as conn,
    ):
        conn.execute(
            text(
                "INSERT INTO chat_conversations (id, tenant_id, owner_user_id, title)"
                " VALUES (:id, :t, :u, 'planted')"
            ),
            {"id": uuid.uuid4(), "t": tenant.id, "u": finance},
        )
    with tenant_transaction(engine, tenant.id, finance) as conn:
        mine = conn.execute(
            text("SELECT count(*) FROM chat_conversations WHERE id = :c"), {"c": conversation}
        ).scalar_one()
        assert mine == 1


@pytest.fixture
def revoke_finance_team(report_db: DbHarness) -> Iterator[Callable[[], None]]:
    tenant = report_db.foundation.tenants["niletech"]
    group, user = tenant.groups["finance-team"].id, tenant.users["finance-reader"].id

    def revoke() -> None:
        owner_exec(
            report_db,
            "DELETE FROM group_memberships WHERE group_id = :g AND user_id = :u",
            {"g": group, "u": user},
        )

    yield revoke
    owner_exec(
        report_db,
        "INSERT INTO group_memberships (tenant_id, group_id, user_id) VALUES (:t, :g, :u)"
        " ON CONFLICT DO NOTHING",
        {"t": tenant.id, "g": group, "u": user},
    )


def test_reopening_an_old_answer_rechecks_current_access(
    client: TestClient,
    token: Callable[[str], str],
    revoke_finance_team: Callable[[], None],
) -> None:
    reply = chat(client, token(FINANCE), SALES_Q)
    assert reply.done["outcome"] == "published"
    conversation, run_id = reply.headers["x-conversation-id"], reply.headers["x-run-id"]
    revoke_finance_team()
    fresh = token(FINANCE)
    detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(fresh)).json()
    assert detail["turns"][0]["run_id"] == run_id  # the history itself is still the owner's
    again = replay(client, fresh, run_id)
    assert [f.data["code"] for f in again.of("error")] == ["access_revoked"]
    assert not again.of("token") and not again.of("citation")
    evidence_ids = {f.data.get("evidence_id") for f in reply.of("citation")} - {None}
    for evidence_id in evidence_ids:
        r = client.get(f"/api/v1/evidence/{evidence_id}", headers=auth(fresh))
        assert r.status_code == 404


def test_a_quoted_text_is_read_with_the_question_and_saved_with_it(
    report_db: DbHarness, stub_http_url: str
) -> None:
    quote = "In Q1 2026, there were 291 fulfilled orders."
    app, model = reading_client(
        report_db,
        stub_http_url,
        about="sales",
        periods=["Q1 2026"],
        want="average",
        follow_up=True,
    )
    with app as client:
        token = login(client, report_db, FINANCE)
        reply = chat(client, token, "and what was the average order?", quote=f"  {quote}\n")
        assert reply.done["outcome"] == "published"
        conversation = reply.headers["x-conversation-id"]
        detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(token)).json()
        assert [(t["question"], t["quote"]) for t in detail["turns"]] == [
            ("and what was the average order?", quote)
        ]
        too_long = chat(client, token, "and?", quote="x" * 2001)
        assert too_long.status == 422
    sent = [m[-1]["content"] for purpose, m in model.calls if purpose == "understand"]
    assert f"<quote>{quote}</quote>" in sent[0]
    assert sent[0].endswith("Message: and what was the average order?")


def test_a_quote_from_an_answer_is_withheld_once_that_answer_is_revoked(
    client: TestClient,
    token: Callable[[str], str],
    revoke_finance_team: Callable[[], None],
) -> None:
    """2026-12-08 review: a quote copied from an answer keeps its source. Reopening the
    conversation or sending the quote again rechecks the answer's access, so revocation
    also hides the quoted figures; the employee's own text stays usable."""

    owner = token(FINANCE)
    first = chat(client, owner, SALES_Q)
    assert first.done["outcome"] == "published"
    sentences = [f.data["text"] for f in first.of("token") if f.data["part"] == "text"]
    quote = sentences[0]
    conversation = first.headers["x-conversation-id"]
    quoted = chat(client, owner, "hello", quote=quote, conversation_id=conversation)
    own = chat(client, owner, "hello", quote="my own note about Q1", conversation_id=conversation)
    assert quoted.status == 200 and own.status == 200
    detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(owner)).json()
    assert [t["quote"] for t in detail["turns"]] == [None, quote, "my own note about Q1"]

    revoke_finance_team()
    fresh = token(FINANCE)
    detail = client.get(f"/api/v1/conversations/{conversation}", headers=auth(fresh)).json()
    turns = detail["turns"]
    assert turns[1]["quote"] is None and turns[1]["quote_hidden"] is True
    assert turns[2]["quote"] == "my own note about Q1" and turns[2]["quote_hidden"] is False
    assert quote not in json.dumps(detail) and "80,934,385" not in json.dumps(detail)
    again = chat(client, fresh, "hello", quote=quote, conversation_id=conversation)
    assert again.status == 403
    still = chat(client, fresh, "hello", quote="my own note about Q1")
    assert still.status == 200
