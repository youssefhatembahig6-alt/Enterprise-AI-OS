"""Questions asked while every chat slot of the model gateway is in use (BUG-007).

The app runs on real PostgreSQL and Qdrant with the real ``GatewayModelClient``. Only the
gateway is scripted (``httpx.MockTransport``): it refuses chats with 429 when a test says so,
or when more of them arrive at once than it has slots, and otherwise answers with the
deterministic double's text, so the figures come from the database and the rules. No test
calls a model. The waits are shortened, except where a test cancels one.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.reporting import model_client as mc
from app.reporting.model_client import FakeModelClient, GatewayModelClient, fake_embedding
from tests.integration.conftest import (
    DbHarness,
    disposable_database,
    document_settings,
    login,
    owner_exec,
    tenant_packs,
)
from tests.integration.document_support import auth, wait_status
from tests.integration.report_support import (
    Stream,
    ask,
    assert_only_status_before_publication,
    wait_for_run,
)
from tests.integration.test_consultant import DISCOUNT, DOCS, EXEC, upload

FINANCE = "niletech/finance-reader"
OTHER = "niletech/sales-reader"
HR = "niletech/hr-reader"
OUTSIDER = "isolation-test/finance-reader"
BUSY = httpx.Response(429, json={"error": {"code": "busy"}})
BUSY_TEXT = "The AI model is busy with other questions. Please try again in a minute."
ARABIC = {
    "ما إجمالي الإيرادات؟": "What is the total revenue?",
    "اعرض أهم العملاء.": "Show the top customers.",
    "ما سياسة العمل عن بعد؟": "What is the remote work policy?",
    "ما إجمالي المبيعات في الربع الأول 2026؟": "What were total sales in Q1 2026?",
    "ما هو الحد الأقصى لتكلفة الجهاز للموظف الجديد؟": (
        "What is the maximum device cost for a new employee?"
    ),
}
EQUIPMENT = b"""# New employee equipment guide (synthetic)

The maximum device cost for a new employee is USD 1,350. Finance approves any higher cost.
"""
TERMS = b"""# Test vendor terms (synthetic)

The payment term for the Silver tier is 35 days. The payment term for the Gold tier is 45 days.
"""
LEAVE = b"""# Annual leave rules (synthetic)

Employees in Egypt get 23 annual leave days per year. The line manager approves each request.
"""
MORE_DOCS = [
    ("equipment.md", "New Employee Equipment Guide", "finance", "internal", EQUIPMENT),
    ("vendor-terms.md", "Test Vendor Terms", "finance", "internal", TERMS),
    ("annual-leave.md", "Annual Leave Rules", "hr", "internal", LEAVE),
]


class _Client(GatewayModelClient):
    """The real client. It only notes which purpose the current thread's request has, which
    the wire format does not carry and the scripted replies need."""

    now = threading.local()

    def chat(self, messages: list[dict[str, str]], **kw: Any) -> mc.ChatResult:
        self.now.purpose = kw["purpose"]
        return super().chat(messages, **kw)


class Gateway:
    """``refuse`` decides on every chat request: a response to send instead of an answer (or
    an error to raise). With ``slots``, an answer holds one of them for ``hold`` seconds, and
    a request that finds none is refused, as the real gateway does."""

    def __init__(self, settings: Settings) -> None:
        self._s = settings
        self._lock = threading.Lock()
        self.client = _Client(settings, transport=httpx.MockTransport(self))
        self.reset()

    def reset(self) -> None:
        self.refuse: Callable[[str], httpx.Response | None] = lambda _purpose: None
        self.answered: list[str] = []
        self.refused: list[str] = []
        self.slots: int | None = None
        self.hold = 0.0
        self.running = self.most = 0

    def busy_first(self, times: int, purpose: str | None = None) -> None:
        left = [times]

        def refuse(asked: str) -> httpx.Response | None:
            if left[0] > 0 and purpose in (None, asked):
                left[0] -= 1
                return BUSY
            return None

        self.refuse = refuse

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, s = request.url.path, self._s
        if path == s.model_health_path:
            pinned = {"model": s.model_chat_name, "revision": s.model_chat_revision}
            return httpx.Response(200, json={"models": {"chat": pinned}})
        body = json.loads(request.content)
        if path == s.model_embed_path:
            data = []
            for i, item in enumerate(body["input"]):
                v = fake_embedding(item)
                sparse = {"indices": list(v.sparse), "values": list(v.sparse.values())}
                data.append({"index": i, "embedding": v.dense * 4, "sparse": sparse})
            served = {"model": s.model_embed_name, "revision": s.model_embed_revision}
            return httpx.Response(200, json={**served, "data": data})
        if path == s.model_check_path:
            result = {"entailment": 0.99, "neutral": 0.005, "contradiction": 0.005}
            return httpx.Response(200, json={"results": [result] * len(body["pairs"])})
        assert path == s.model_chat_path, path
        purpose = _Client.now.purpose
        with self._lock:
            refused = self.refuse(purpose)
            if refused is None and self.slots is not None and self.running >= self.slots:
                refused = BUSY
            (self.answered if refused is None else self.refused).append(purpose)
            if refused is None:
                self.running += 1
                self.most = max(self.most, self.running)
        if refused is not None:
            return httpx.Response(
                refused.status_code, content=refused.content, headers=refused.headers
            )
        try:
            time.sleep(self.hold)
            return httpx.Response(200, content=_sse(_reply(purpose, body["messages"])))
        finally:
            with self._lock:
                self.running -= 1


def _reply(purpose: str, messages: list[dict[str, str]]) -> str:
    if purpose == "translate" and (english := ARABIC.get(messages[-1]["content"])):
        return json.dumps({"english": english})
    text: str = (
        FakeModelClient()
        .chat(
            messages,
            purpose=purpose,  # type: ignore[arg-type]
            max_tokens=1,
        )
        .text
    )
    return text


def _sse(text: str) -> bytes:
    chunks = [
        {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]
    return ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()


class Env:
    def __init__(self, client: TestClient, db: DbHarness, gateway: Gateway) -> None:
        self.client, self.db, self.gateway = client, db, gateway

    def token(self, ref: str = FINANCE) -> str:
        return login(self.client, self.db, ref)

    def saved(self) -> tuple[int, int, int]:
        """Runs, chat turns and conversations in the database."""

        return tuple(
            owner_exec(self.db, f"SELECT count(*) FROM {table}").scalar_one()  # noqa: S608
            for table in ("report_runs", "chat_turns", "chat_conversations")
        )

    def run(self, run_id: str | None) -> Any:
        return owner_exec(
            self.db,
            "SELECT status, outcome_code, stats, finished_at FROM report_runs WHERE id = :r",
            {"r": run_id},
        ).one()

    def request(self, method: str, path: str, token: str) -> httpx.Response:
        reply: httpx.Response = self.client.request(method, f"/api/v1{path}", headers=auth(token))  # type: ignore[assignment]
        return reply


@pytest.fixture(scope="module")
def _env(
    stub_http_url: str, qdrant_url: str, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Env]:
    from app.business_data.loader import import_sales_dataset
    from app.business_data.model import normalize
    from app.business_data.source import verify_vendored

    with disposable_database(seed=True) as db:
        source = verify_vendored()
        import_sales_dataset(db.owner_engine, source, normalize(source), environment="test")
        settings = document_settings(
            db,
            stub_http_url,
            qdrant_url,
            str(tmp_path_factory.mktemp("busy")),
            "busy" + uuid.uuid4().hex[:8],
            REPORT_DATABASE_URL=db.report_url,
            INTEGRATIONS_FAKE="true",
            MODEL_MODE="gateway",
            LLM_BASE_URL="https://gpu-gateway.example.test",
            MODEL_GATEWAY_TOKEN="service-token-for-tests-only",
            DATABASE_POOL_SIZE=20,
            REPORT_POOL_SIZE=8,
            REPORT_PLANNER="true",  # as deployed
        )
        gateway = Gateway(settings)
        with TestClient(create_app(settings, model=gateway.client)) as client:
            for _key, name, title, department, classification in DOCS:
                document = upload(client, db, name, title, department, classification)
                wait_status(db, document, {"ready"})
            for more in MORE_DOCS:
                wait_status(db, upload(client, db, *more), {"ready"})
            packs = owner_exec(
                db,
                "SELECT enabled_packs FROM tenant_settings WHERE tenant_id = :t",
                {"t": db.foundation.tenants["niletech"].id},
            ).scalar_one()
            with tenant_packs(db, "niletech", sorted({*packs, "consultant", "general"})):
                yield Env(client, db, gateway)
            client.app.state.documents._qdrant.delete_collection(  # type: ignore[attr-defined]
                client.app.state.report_runner.documents_workflow.collection()  # type: ignore[attr-defined]
            )


@pytest.fixture
def env(_env: Env, monkeypatch: pytest.MonkeyPatch) -> Env:
    _env.gateway.reset()
    monkeypatch.setattr(mc, "BUSY_PAUSES", (0.02, 0.04, 0.08, 0.16))
    monkeypatch.setattr(mc, "BUSY_BUDGET_SECONDS", 0.6)
    return _env


@pytest.fixture
def long_waits(env: Env, monkeypatch: pytest.MonkeyPatch) -> Env:
    """The real budget and a first wait of 15 s or more, which no test may sit through."""

    monkeypatch.setattr(mc, "BUSY_PAUSES", (20.0,))
    monkeypatch.setattr(mc, "BUSY_BUDGET_SECONDS", 30.0)
    return env


def steps(stream: Stream) -> list[tuple[str, str]]:
    return [(f.data["step"], f.data["state"]) for f in stream.of("status")]


def shown(stream: Stream) -> list[Any]:
    """What the employee gets: the answer and its sources, without ids and times."""

    volatile = (
        "evidence_id", "run_id", "id", "message_id", "duration_ms", "finished_at",
        "query_evidence", "retrieved_at",  # the saved query of a verified figure, and its time
    )  # fmt: skip

    def clean(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items() if k not in volatile}
        return [clean(v) for v in value] if isinstance(value, list) else value

    return [
        clean(f.data) for f in stream.frames if f.event in ("token", "citation", "error", "done")
    ]


def wait_until(condition: Callable[[], Any], timeout: float = 10.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if found := condition():
            return found
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


# -- a slot frees up within the budget ---------------------------------------------------

VARIANTS = [
    (FINANCE, "Total sales for June?"),
    (FINANCE, "Five largest clients?"),
    (FINANCE, "Compare our latest complete quarters."),
    (FINANCE, "How much remains unpaid?"),
    (EXEC, "Summarize the approved memo."),
    (EXEC, "What leave allowance applies?"),
    (FINANCE, "Explain the busiest month."),
    (FINANCE, "ما إجمالي الإيرادات؟"),
    (FINANCE, "اعرض أهم العملاء."),
    (EXEC, "ما سياسة العمل عن بعد؟"),
]


@pytest.mark.parametrize(("ref", "question"), VARIANTS, ids=[q for _, q in VARIANTS])
def test_a_question_under_load_gets_the_answer_it_gets_without(
    env: Env, ref: str, question: str
) -> None:
    token = env.token(ref)
    calm = ask(env.client, token, question)
    generations = list(env.gateway.answered)
    before = env.saved()

    env.gateway.reset()
    turn = iter(range(1000))
    env.gateway.refuse = lambda _p: BUSY if next(turn) % 3 < 2 else None  # the third gets a slot
    loaded = ask(env.client, token, question)

    assert loaded.status_code == 200 and "model_busy" not in loaded.raw
    assert shown(loaded) == shown(calm)
    assert env.gateway.answered == generations, "the same generations, none repeated"
    kept = env.saved()
    assert kept[1] == before[1] + 1, "one turn"
    assert kept[0] - before[0] == (1 if loaded.run_id else 0), "at most one run"
    if generations:
        assert env.gateway.refused


# The questions the audit asked (FIN-01 and 05, SAL-01, CON-01 and 03, DOC-02 and 06, CA-1,
# CB-1, TRP-14) with their roles, on this file's own documents and amounts.
AUDITED: list[tuple[str, str, dict[str, Any]]] = [
    (FINANCE, "What is our total revenue?", {}),
    (FINANCE, "Which customers generate the most revenue?", {}),
    (FINANCE, "Who are our top 5 customers in the first half of 2026?", {}),
    (
        FINANCE,
        "Based on our sales, which three customers should management focus on first, and why?",
        {"mode": "consultant"},
    ),
    (FINANCE, "What is the total outstanding amount in Odoo right now?", {"mode": "consultant"}),
    (FINANCE, "What is the payment term for the Silver tier in the test vendor terms?", {}),
    (FINANCE, "ما هو الحد الأقصى لتكلفة الجهاز للموظف الجديد؟", {}),
    (FINANCE, "What is our total revenue in Q2 2026?", {}),
    (HR, "How many annual leave days do employees get in Egypt?", {}),
    (FINANCE, "What can you help me with?", {}),
]


@pytest.fixture
def many(env: Env, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    """Ten runs at the same time: only the model's slots are scarce, not the workers."""

    dispatcher = env.client.app.state.reports._dispatcher  # type: ignore[attr-defined]
    with ThreadPoolExecutor(10) as pool:
        monkeypatch.setattr(dispatcher, "_pool", pool)
        yield env


@pytest.fixture
def four_slots(many: Env, monkeypatch: pytest.MonkeyPatch) -> Env:
    """Four slots, and a tenth of the real waits and budget."""

    monkeypatch.setattr(mc, "BUSY_PAUSES", (0.1, 0.2, 0.4, 0.8))
    monkeypatch.setattr(mc, "BUSY_BUDGET_SECONDS", 3.0)
    monkeypatch.setattr(mc, "RETRY_PAUSE_SECONDS", mc.RETRY_PAUSE_SECONDS / 10)
    many.gateway.slots = 4
    return many


@pytest.mark.parametrize(
    "questions", [AUDITED, [(r, q, {}) for r, q in VARIANTS]], ids=["audited", "variants"]
)
def test_ten_people_asking_at_once_all_get_the_answers_of_a_quiet_hour(
    four_slots: Env, questions: list[tuple[str, str, dict[str, Any]]]
) -> None:
    env = four_slots
    tokens = {ref: env.token(ref) for ref, _, _ in questions}

    def one(item: tuple[str, str, dict[str, Any]]) -> Stream:
        ref, question, body = item
        return ask(env.client, tokens[ref], question, **body)

    calm = [one(item) for item in questions]
    generations = sorted(env.gateway.answered)
    assert env.gateway.refused == [], "one question at a time never waits"
    # At 0.3 s an answer, four slots have written all 30 within the budget, whoever has bad
    # luck with the waits. At 0.5 s a question can use up its budget now and then.
    env.gateway.answered, env.gateway.hold = [], 0.3
    before = env.saved()
    with ThreadPoolExecutor(len(questions)) as pool:
        loaded = list(pool.map(one, questions))

    for (_, question, _), quiet, busy in zip(questions, calm, loaded, strict=True):
        assert shown(busy) == shown(quiet), question
        assert len(busy.of("done")) == 1
    raw = "".join(s.raw for s in loaded)
    assert "model_unavailable" not in raw and "model_busy" not in raw
    assert env.gateway.most == 4, "never more than four answers at once"
    assert env.gateway.refused, "some had to wait"
    assert sorted(env.gateway.answered) == generations, "no extra and no missing generation"
    assert env.saved()[1] == before[1] + len(questions), "one turn per question"
    rejected = [
        env.run(s.run_id).stats.get("model_busy", {}).get("rejected", 0) for s in loaded if s.run_id
    ]
    assert sum(rejected) <= len(env.gateway.refused)


def test_one_person_stopping_under_load_disturbs_nobody_else(
    many: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = many
    question = "Why do river deltas grow?"
    calm = ask(env.client, env.token(), question, mode="general")
    env.gateway.reset()
    monkeypatch.setattr(mc, "BUSY_PAUSES", (0.3,))
    monkeypatch.setattr(mc, "BUSY_BUDGET_SECONDS", 30.0)
    monkeypatch.setattr(mc, "BUSY_MAX_RETRIES", 100)
    env.gateway.slots, env.gateway.running = 4, 4  # four other answers are being written
    keys, tokens = [uuid.uuid4().hex for _ in range(3)], [env.token() for _ in range(3)]
    waits = (
        "SELECT count(DISTINCT r.id) FROM report_runs r JOIN report_run_events e ON e.run_id = r.id"
        " WHERE r.client_request_id = ANY(:k) AND e.payload->>'step' = 'model_wait'"
    )
    with ThreadPoolExecutor(3) as pool:
        asked = [
            pool.submit(ask, env.client, t, question, mode="general", client_request_id=k)
            for t, k in zip(tokens, keys, strict=True)
        ]
        wait_until(lambda: owner_exec(env.db, waits, {"k": keys}).scalar_one() == 3)
        path = f"/chat/requests/{keys[0]}/cancel"
        assert env.request("POST", path, tokens[0]).status_code == 202
        cancelled = datetime.now(UTC)
        stopped = asked[0].result(timeout=10)
        assert not asked[1].done() and not asked[2].done()
        env.gateway.running = 0  # the four answers end
        others = [a.result(timeout=10) for a in asked[1:]]
    assert stopped.done["outcome"] == "cancelled" and stopped.of("token") == []
    assert (env.run(stopped.run_id).finished_at - cancelled).total_seconds() < 1.0
    assert [shown(o) for o in others] == [shown(calm)] * 2
    assert len(env.gateway.answered) == 2, "nothing was generated for the stopped question"


@pytest.mark.parametrize("after", ["60", "3600"])
def test_a_retry_time_beyond_the_budget_is_reported_at_once(env: Env, after: str) -> None:
    env.gateway.refuse = lambda _p: httpx.Response(429, headers={"Retry-After": after})
    stream = ask(env.client, env.token(), "Why do river deltas grow?", mode="general")
    assert [f.data["code"] for f in stream.of("error")] == ["model_busy"]
    assert len(env.gateway.refused) == 1, "asked once, not waited for"
    assert "model_wait" not in stream.raw


def test_a_retry_time_within_the_budget_is_kept(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mc, "BUSY_BUDGET_SECONDS", 5.0)
    replies = iter([httpx.Response(429, headers={"Retry-After": "1"})])
    env.gateway.refuse = lambda _p: next(replies, None)
    stream = ask(env.client, env.token(), "Why do river deltas grow?", mode="general")
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    waited = env.run(stream.run_id).stats["model_busy"]
    assert waited["rejected"] == 1 and 1.0 <= waited["waited_seconds"] < 3.0


def test_a_timeout_after_a_wait_is_a_timeout_and_is_not_repeated(env: Env) -> None:
    turns = iter([BUSY])

    def refuse(_purpose: str) -> httpx.Response:
        if reply := next(turns, None):
            return reply
        env.gateway.refused.append("timeout")
        raise httpx.ReadTimeout("no answer")

    env.gateway.refuse = refuse
    stream = ask(env.client, env.token(), "Why do river deltas grow?", mode="general")
    (error,) = stream.of("error")
    assert (error.data["code"], error.data["detail"]) == ("model_unavailable", "timeout")
    assert env.gateway.refused == ["general", "timeout"]
    assert env.run(stream.run_id).stats["model_busy"]["rejected"] == 1


def test_the_wait_is_shown_and_counted_and_the_answer_is_published_once(env: Env) -> None:
    env.gateway.busy_first(2)
    stream = ask(env.client, env.token(), "What were sales in Q1 2026?", mode="report")
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    assert_only_status_before_publication(stream)
    seen = steps(stream)
    waiting, over = ("model_wait", "waiting"), ("model_wait", "completed")
    assert seen.count(waiting) == seen.count(over) == 1, seen
    assert seen.index(waiting) < seen.index(over) < seen.index(("publication", "completed"))
    assert len(stream.of("done")) == 1
    stats = env.run(stream.run_id).stats
    assert stats["model_busy"]["rejected"] == 2 == len(env.gateway.refused)
    assert 0 < stats["model_busy"]["waited_seconds"] < 1
    assert len(stats["model_calls"]) == len(env.gateway.answered), "refusals are not generations"


def test_a_free_model_shows_no_wait(env: Env) -> None:
    stream = ask(env.client, env.token(), "What were sales in Q1 2026?", mode="report")
    assert stream.done["outcome"] == "published"
    assert "model_wait" not in stream.raw
    assert "model_busy" not in env.run(stream.run_id).stats


# -- it stays busy -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "ref", "question"),
    [
        ("general", FINANCE, "Why do river deltas grow?"),
        ("documents", OTHER, "Who must approve a discount above 20%?"),
    ],
)
def test_a_model_that_stays_busy_is_named_busy_not_unreachable(
    env: Env, mode: str, ref: str, question: str
) -> None:
    env.gateway.refuse = lambda _p: BUSY
    began = time.monotonic()
    stream = ask(env.client, env.token(ref), question, mode=mode)
    assert time.monotonic() - began < 5
    assert stream.done["outcome"] == "failed"
    (error,) = stream.of("error")
    assert (error.data["code"], error.data["message"]) == ("model_busy", BUSY_TEXT)
    assert "detail" not in error.data
    assert "unavailable" not in stream.raw and "reached" not in stream.raw
    assert stream.of("token") == []
    row = env.run(stream.run_id)
    assert (row.status, row.outcome_code) == ("failed", "model_busy")
    assert (
        row.stats["model_busy"]["rejected"] == len(env.gateway.refused) <= mc.BUSY_MAX_RETRIES + 1
    )
    assert row.stats["private_reason"] == "busy"


@pytest.mark.parametrize(
    ("reply", "detail", "requests"),
    [
        (httpx.Response(503, json={"error": {"code": "down"}}), "unavailable", 2),
        (httpx.Response(401, json={"error": {"code": "unauthorized"}}), "auth_failed", 1),
    ],
)
def test_an_outage_and_a_refused_token_are_reported_as_before(
    env: Env, reply: httpx.Response, detail: str, requests: int
) -> None:
    env.gateway.refuse = lambda _p: reply
    stream = ask(env.client, env.token(), "Why do river deltas grow?", mode="general")
    (error,) = stream.of("error")
    assert (error.data["code"], error.data["detail"]) == ("model_unavailable", detail)
    assert len(env.gateway.refused) == requests
    assert "model_wait" not in stream.raw


def test_a_report_keeps_its_verified_table_when_only_the_summary_finds_no_slot(env: Env) -> None:
    env.gateway.refuse = lambda p: BUSY if p == "report" else None
    stream = ask(env.client, env.token(), "What were sales in Q1 2026?", mode="report")
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    (table,) = [f for f in stream.of("token") if f.data["part"] == "table"]
    assert table.data["table"]["rows"]
    if env.gateway.refused:  # the fixed path has a model summary; the planner's has its own
        assert stream.done["verification"]["narrative"] == "withheld_model_busy"


def test_the_consultant_falls_back_to_its_rules_within_one_budget(env: Env) -> None:
    calm = ask(env.client, env.token(EXEC), DISCOUNT, mode="consultant")
    env.gateway.reset()
    env.gateway.refuse = lambda _p: BUSY
    began = time.monotonic()
    stream = ask(env.client, env.token(EXEC), DISCOUNT, mode="consultant")
    took = time.monotonic() - began
    assert stream.done["outcome"] == calm.done["outcome"] == "published", stream.raw[-800:]
    (token,) = stream.of("token")
    assert token.data["brief"]["recommendation"]
    stats = env.run(stream.run_id).stats
    assert stats["model_busy"]["waited_seconds"] <= mc.BUSY_BUDGET_SECONDS + 0.2, stats
    # After the first stage has used the budget, each later one asks once and moves on.
    assert len(env.gateway.refused) <= mc.BUSY_MAX_RETRIES + 1 + 4, env.gateway.refused
    assert took < 10


def test_a_dashboard_question_is_planned_by_rules_or_says_busy(env: Env) -> None:
    view = {"start": "2026-06-01", "end": "2026-06-30", "region": None, "currency": "USD"}
    env.gateway.refuse = lambda _p: BUSY
    token = env.token()
    simple = ask(env.client, token, "What were net sales?", dashboard=view)
    assert simple.done["outcome"] == "published", simple.raw[-800:]
    harder = ask(env.client, token, "Which products drove the change?", dashboard=view)
    if harder.done["outcome"] != "published":  # never "not from this view": it was not read
        assert [f.data["code"] for f in harder.of("error")] == ["model_busy"], harder.raw[-800:]


# -- while the question is read, before a run exists ----------------------------------------


def test_an_arabic_question_that_finds_no_slot_saves_nothing_and_can_be_asked_again(
    env: Env,
) -> None:
    token, before = env.token(), env.saved()
    question, key = "ما إجمالي المبيعات في الربع الأول 2026؟", uuid.uuid4().hex
    env.gateway.refuse = lambda _p: BUSY
    stream = ask(env.client, token, question, client_request_id=key)
    assert (stream.status_code, stream.run_id) == (200, None)
    assert stream.events() == ["error", "done"]
    assert stream.frames[0].data == {"code": "model_busy", "message": BUSY_TEXT}
    assert stream.done["outcome"] == "failed"
    assert env.saved() == before
    assert set(env.gateway.refused) == {"translate"}

    env.gateway.reset()
    again = ask(env.client, token, question, client_request_id=key)
    assert again.done["outcome"] == "published", again.raw[-800:]
    runs, turns, chats = env.saved()
    assert (runs, turns, chats) == (before[0] + 1, before[1] + 1, before[2] + 1)


def test_a_translation_that_fails_for_another_reason_still_asks_to_rephrase(env: Env) -> None:
    env.gateway.refuse = lambda _p: httpx.Response(503)
    stream = ask(env.client, env.token(), "ما إجمالي المبيعات في الربع الأول 2026؟")
    assert stream.done["abstention"]["code"] == "clarification_needed"


def test_an_unread_question_that_the_rules_can_answer_is_answered(env: Env) -> None:
    question = "Give me the revenue figure for Q1 2026 please"
    env.gateway.refuse = lambda p: BUSY if p == "understand" else None
    stream = ask(env.client, env.token(), question)
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    assert set(env.gateway.refused) == {"understand"}


def test_the_run_has_only_the_rest_of_the_budget(env: Env) -> None:
    env.gateway.refuse = lambda _p: BUSY
    began = time.monotonic()
    ask(env.client, env.token(), "Give me the revenue figure for Q1 2026 please")
    assert time.monotonic() - began < 5
    in_run = [p for p in env.gateway.refused if p != "understand"]
    assert env.gateway.refused.count("understand") >= 4
    assert len(in_run) == len(set(in_run)), f"each stage asks once: {in_run}"


# The question is read before its run ("understand"); the run then plans, writes SQL and reports.
STAGES = "Give me the revenue figure for Q1 2026 please"


@pytest.fixture
def even_waits(env: Env, monkeypatch: pytest.MonkeyPatch) -> Env:
    """Waits of exactly 0.4 s and a budget of 1 s."""

    monkeypatch.setattr(mc, "BUSY_PAUSES", (0.4,))
    monkeypatch.setattr(mc, "BUSY_JITTER", 0.0)
    monkeypatch.setattr(mc, "BUSY_BUDGET_SECONDS", 1.0)
    return env


def refused_twice_per_stage(env: Env) -> None:
    """Every stage finds the model busy twice before it is taken."""

    def refuse(purpose: str) -> httpx.Response | None:
        return BUSY if env.gateway.refused.count(purpose) < 2 else None

    env.gateway.refuse = refuse


def test_waiting_before_and_during_the_run_is_counted_together(env: Env) -> None:
    left = {"understand": 2, "plan": 1, "report": 1}

    def refuse(purpose: str) -> httpx.Response | None:
        left[purpose] = left.get(purpose, 0) - 1
        return BUSY if left[purpose] >= 0 else None

    env.gateway.refuse = refuse
    stream = ask(env.client, env.token(), STAGES)
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    assert env.gateway.refused == ["understand", "understand", "plan", "report"]
    stats = env.run(stream.run_id).stats
    assert stats["model_busy"]["rejected"] == 4
    # 0.02 + 0.04 s before the run and 0.02 s twice in it, each up to a quarter shorter
    assert 0.07 <= stats["model_busy"]["waited_seconds"] <= mc.BUSY_BUDGET_SECONDS
    assert len(stats["model_calls"]) == len(env.gateway.answered) - 1  # "understand" has no run


def test_waiting_only_before_the_run_is_in_its_statistics(env: Env) -> None:
    env.gateway.busy_first(2, "understand")
    stream = ask(env.client, env.token(), STAGES)
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    assert env.run(stream.run_id).stats["model_busy"]["rejected"] == 2
    assert "model_wait" not in stream.raw, "the run itself did not wait"


def test_waiting_for_the_arabic_answer_is_in_the_statistics(env: Env) -> None:
    """The checked answer is translated while it is being published."""

    question = "ما هو الحد الأقصى لتكلفة الجهاز للموظف الجديد؟"
    token = env.token()

    def refuse(purpose: str) -> httpx.Response | None:
        after_the_answer = "answer" in env.gateway.answered
        return BUSY if after_the_answer and len(env.gateway.refused) < 2 else None

    env.gateway.refuse = refuse
    stream = ask(env.client, token, question)
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    assert env.gateway.refused == ["translate", "translate"]
    assert env.run(stream.run_id).stats["model_busy"]["rejected"] == 2


def test_accepted_calls_do_not_renew_the_budget_of_the_question(even_waits: Env) -> None:
    env = even_waits
    refused_twice_per_stage(env)
    stream = ask(env.client, env.token(), STAGES)
    # 0.8 s while the question was read. The plan gets the last 0.2 s and finds no slot, and
    # each later call asks once. The rules plan; the SQL is needed, so the question ends.
    assert [f.data["code"] for f in stream.of("error")] == ["model_busy"], stream.raw[-800:]
    assert env.gateway.answered[0] == "understand", "the model did take a request in between"
    waited = env.run(stream.run_id).stats["model_busy"]
    assert waited["rejected"] == len(env.gateway.refused)
    assert 1.0 <= waited["waited_seconds"] < 1.3, waited


def test_cancelling_a_run_that_also_waited_before_it_existed(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mc, "BUSY_PAUSES", (0.3, 20.0))
    monkeypatch.setattr(mc, "BUSY_BUDGET_SECONDS", 30.0)
    token, key = env.token(), uuid.uuid4().hex
    env.gateway.refuse = lambda p: (
        BUSY if p != "understand" or "understand" not in env.gateway.refused else None
    )
    with ThreadPoolExecutor(1) as pool:
        asked = pool.submit(ask, env.client, token, STAGES, client_request_id=key)
        wait_until(lambda: env.gateway.refused == ["understand", "plan", "plan"])  # now 15 s
        cancelled = datetime.now(UTC)
        reply = env.request("POST", f"/chat/requests/{key}/cancel", token)
        assert reply.status_code == 202
        stream = asked.result(timeout=10)
    row = env.run(stream.run_id)
    assert stream.done["outcome"] == row.status == "cancelled"
    assert (row.finished_at - cancelled).total_seconds() < 1.0
    assert env.gateway.refused == ["understand", "plan", "plan"], "no stage asks again"
    assert row.stats["model_busy"]["rejected"] == 3
    assert 0.4 <= row.stats["model_busy"]["waited_seconds"] < 2.0


@pytest.mark.parametrize("dies", ["waiting", "after a wait"])
def test_a_run_taken_over_from_a_dead_worker_keeps_the_rest_of_the_budget(
    even_waits: Env, monkeypatch: pytest.MonkeyPatch, dies: str
) -> None:
    env, key = even_waits, uuid.uuid4().hex
    wait, waits = mc.CancelToken.wait, []

    def waiting(token: mc.CancelToken, seconds: float) -> bool:
        waits.append(seconds)
        if dies == "waiting" and len(waits) == 3:
            raise SystemExit  # not an Exception: nothing in the run handles it
        return wait(token, seconds)

    def refuse(purpose: str) -> httpx.Response | None:
        if purpose == "sql" and dies == "after a wait" and "sql" not in env.gateway.refused:
            env.gateway.refused.append("sql")
            raise SystemExit
        if purpose == "understand" or (dies == "after a wait" and purpose == "plan"):
            return BUSY if purpose not in env.gateway.refused else None
        return BUSY

    monkeypatch.setattr(mc.CancelToken, "wait", waiting)
    env.gateway.refuse = refuse
    with ThreadPoolExecutor(1) as pool:
        asked = pool.submit(ask, env.client, env.token(), STAGES, client_request_id=key)
        find = "SELECT id, tenant_id FROM report_runs WHERE client_request_id = :k"
        last = (
            (lambda: len(waits) == 3) if dies == "waiting" else lambda: "sql" in env.gateway.refused
        )
        wait_until(last)
        time.sleep(0.3)  # the worker is gone
        run = owner_exec(env.db, find, {"k": key}).one()
        assert env.run(run.id).finished_at is None
        before = len(waits)
        owner_exec(
            env.db,
            "UPDATE report_jobs SET claimed_until = now() - interval '1 second' WHERE run_id = :r",
            {"r": run.id},
        )
        assert env.client.app.state.report_runner.run_job(run.id, run.tenant_id) == "ran"  # type: ignore[attr-defined]
        stream = asked.result(timeout=15)
    assert [f.data["code"] for f in stream.of("error")] == ["model_busy"], stream.raw[-800:]
    second = waits[before:]
    if dies == "waiting":  # a wait that was cut short counts as the whole rest
        assert second == []
    else:  # 0.4 s while it was read and 0.4 s in the first attempt
        assert len(second) == 1 and 0.1 < second[0] < 0.2
    assert env.run(run.id).stats["model_busy"]["waited_seconds"] < 1.3


@pytest.mark.parametrize(
    "question",
    [
        "How about that?",  # too vague for the rules
        "Why do river deltas grow?",  # no company words: it may still be about the company
        "Total sales for June?",  # the rules find no year
    ],
)
def test_an_unread_question_is_never_called_unclear_or_general(env: Env, question: str) -> None:
    env.gateway.refuse = lambda p: BUSY if p == "understand" else None
    stream = ask(env.client, env.token(), question)
    assert [f.data["code"] for f in stream.of("error")] == ["model_busy"], stream.raw[-800:]
    assert stream.done["outcome"] == "failed" and stream.done["abstention"] is None
    assert stream.of("token") == []


def test_an_unread_question_about_data_the_reader_may_not_see_is_still_refused(env: Env) -> None:
    question = "Give me the revenue figure for Q1 2026 please"
    env.gateway.refuse = lambda p: BUSY if p == "understand" else None
    stream = ask(env.client, env.token("niletech/engineering-reader"), question)
    assert stream.of("error") == [], stream.raw[-800:]
    assert stream.done["abstention"]["code"] in ("no_accessible_data", "no_sources")


def test_the_wait_before_a_run_is_visible_to_its_owner_only_and_stops_at_once(
    long_waits: Env,
) -> None:
    env = long_waits
    token, before, key = env.token(), env.saved(), uuid.uuid4().hex
    others = [env.token(OTHER), env.token(OUTSIDER)]
    path = f"/chat/requests/{key}"
    assert env.request("GET", path, token).status_code == 404
    env.gateway.refuse = lambda _p: BUSY
    with ThreadPoolExecutor(1) as pool:
        asked = pool.submit(
            ask, env.client, token, "ما إجمالي المبيعات في الربع الأول 2026؟", client_request_id=key
        )
        wait_until(lambda: env.request("GET", path, token).json().get("state") == "waiting")
        for other in others:
            assert env.request("GET", path, other).status_code == 404
            assert env.request("POST", f"{path}/cancel", other).status_code == 404
        assert not asked.done()
        began = time.monotonic()
        reply = env.request("POST", f"{path}/cancel", token)
        assert (reply.status_code, reply.json()) == (202, {"state": "cancelled"})
        stream = asked.result(timeout=5)
        assert time.monotonic() - began < 1.0
    assert [f.data["code"] for f in stream.of("error")] == ["cancelled"]
    assert stream.done["outcome"] == "cancelled" and stream.run_id is None
    assert env.saved() == before
    assert len(env.gateway.refused) == 1 and env.gateway.answered == []
    assert env.request("GET", path, token).status_code == 404
    assert env.client.get(f"/api/v1{path}").status_code == 401


# -- while the run waits ---------------------------------------------------------------------


@pytest.mark.parametrize("by_key", [False, True], ids=["by run", "by request"])
def test_cancelling_a_waiting_run_ends_the_wait_within_a_second(
    long_waits: Env, by_key: bool
) -> None:
    env, key = long_waits, uuid.uuid4().hex
    token = env.token()
    env.gateway.refuse = lambda _p: BUSY
    with ThreadPoolExecutor(1) as pool:
        asked = pool.submit(
            ask,
            env.client,
            token,
            "Why do river deltas grow?",
            mode="general",
            client_request_id=key,
        )
        run_id = wait_until(
            lambda: owner_exec(
                env.db,
                "SELECT r.id::text FROM report_runs r JOIN report_run_events e ON e.run_id = r.id"
                " WHERE r.client_request_id = :k AND e.payload->>'step' = 'model_wait'",
                {"k": key},
            ).scalar_one_or_none()
        )
        path = f"/chat/requests/{key}/cancel" if by_key else f"/runs/{run_id}/cancel"
        assert env.request("POST", path, token).status_code == 202
        cancelled = datetime.now(UTC)
        stream = asked.result(timeout=10)
    assert wait_for_run(env.db, run_id) == "cancelled"
    row = env.run(run_id)
    assert (row.finished_at - cancelled).total_seconds() < 1.0
    assert stream.done["outcome"] == "cancelled"
    assert [f.data["code"] for f in stream.of("error")] == ["cancelled"]
    assert stream.of("token") == []
    assert len(env.gateway.refused) == 1


def test_a_reader_without_access_is_refused_whatever_the_load(env: Env) -> None:
    question = "What were sales in Q1 2026?"
    denied = "niletech/engineering-reader"
    calm = ask(env.client, env.token(denied), question, mode="report")
    env.gateway.reset()
    env.gateway.refuse = lambda _p: BUSY
    loaded = ask(env.client, env.token(denied), question, mode="report")
    assert calm.done["outcome"] == "abstained"
    assert shown(loaded) == shown(calm)
    assert env.gateway.refused == []
