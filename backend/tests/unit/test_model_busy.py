"""BUG-007: a busy model (HTTP 429, every chat slot in use) is waited for, within one
bounded budget, and is never reported as a gateway that could not be reached.

The clock is a fake: time moves only when something waits, so the budget is measured
exactly and no test sleeps. Cancellation is the exception: it is timed for real."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.chat.arabic import to_arabic
from app.chat.translation import TranslationFailed, to_english
from app.chat.understanding import read_question
from app.reporting import model_client as mc
from tests.unit.test_model_client import HEALTH, chunk, client_with, settings, sse
from tests.unit.test_model_gateway_contract import (
    GATEWAY_FILE,
    ROOT,
    backend_client,
    load_gateway,
    vllm_stub,
)
from tests.unit.test_model_gateway_contract import TOKEN as GATEWAY_TOKEN

ASK: list[dict[str, str]] = [{"role": "user", "content": "Total sales for June?"}]
BUDGET = 30.0
ANSWER = sse([chunk("June: "), chunk("done", "stop")])


class Clock:
    """Stands in for the module's ``time``: only waiting moves it."""

    def __init__(self) -> None:
        self.start = self.now = 1000.0
        self.waits: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds

    @property
    def elapsed(self) -> float:
        return self.now - self.start


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()

    def wait(token: mc.CancelToken, seconds: float) -> bool:
        fake.sleep(seconds)
        return token.cancelled

    monkeypatch.setattr(mc, "time", fake)
    monkeypatch.setattr(mc.CancelToken, "wait", wait, raising=False)
    return fake


Reply = int | Exception | httpx.Response
Step = Reply | Callable[[], Reply]


class Gateway:
    """Answers with the scripted steps, then keeps giving the last one."""

    def __init__(self, *steps: Step, **settings: Any) -> None:
        self.steps = list(steps)
        self.requests = 0
        self.client = client_with(self._answer, **settings)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if callable(step):
            step = step()
        if isinstance(step, Exception):
            raise step
        if isinstance(step, httpx.Response):
            return step
        if step == 200:
            return httpx.Response(200, content=ANSWER)
        code = {429: "busy", 401: "unauthorized"}.get(step, "engine_error")
        return httpx.Response(step, json={"error": {"code": code}})

    def ask(self, cancel: mc.CancelToken | None = None) -> mc.ChatResult:
        return self.client.chat(ASK, purpose="plan", max_tokens=5, cancel=cancel)


def busy_for(seconds: str) -> httpx.Response:
    return httpx.Response(429, json={"error": {"code": "busy"}}, headers={"Retry-After": seconds})


def after(clock: Clock, seconds: float, reply: Reply) -> Step:
    """The reply, once the request has taken that long."""

    def take() -> Reply:
        clock.now += seconds
        return reply

    return take


def answer_of(clock: Clock, seconds: int) -> httpx.Response:
    """An answer that is written for that long, one chunk a second."""

    class Slow(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            for second in range(1, seconds + 1):
                clock.now += 1
                written = chunk("x", "stop" if second == seconds else None)
                yield f"data: {json.dumps(written)}\n\n".encode()

    return httpx.Response(200, stream=Slow())


def failure(gateway: Gateway, cancel: mc.CancelToken | None = None) -> str:
    with pytest.raises(mc.ModelError) as caught:
        gateway.ask(cancel)
    return caught.value.code


# -- waiting for a slot --------------------------------------------------------------------


def test_a_short_busy_period_is_waited_out(clock: Clock) -> None:
    gateway = Gateway(429, 429, 200)
    assert gateway.ask().text == "June: done"
    assert gateway.requests == 3
    first, second = clock.waits
    assert 0.75 <= first <= 1.25 and 1.5 <= second <= 2.5


def test_the_waits_grow_and_differ_between_callers(clock: Clock) -> None:
    waits = []
    for _ in range(12):
        clock.waits.clear()
        Gateway(429, 429, 429, 429, 200).ask()
        for pause, around in zip(clock.waits, (1, 2, 4, 8), strict=True):
            assert 0.75 * around <= pause <= 1.25 * around
        waits.append(tuple(clock.waits))
    assert len(set(waits)) > 1  # refused together, they do not all come back together


@pytest.mark.parametrize("free_at", [0.5, 3.0, 11.0, 20.0, 29.9])
def test_a_slot_freed_within_the_budget_is_used(clock: Clock, free_at: float) -> None:
    client = client_with(
        lambda _: httpx.Response(200, content=ANSWER)
        if clock.elapsed >= free_at
        else httpx.Response(429, json={"error": {"code": "busy"}})
    )
    assert client.chat(ASK, purpose="sql", max_tokens=5).finish_reason == "stop"
    assert free_at <= clock.elapsed <= BUDGET


def test_a_gateway_that_stays_busy_is_reported_as_busy_within_the_budget(clock: Clock) -> None:
    for _ in range(20):
        gateway, began = Gateway(429), clock.now
        with pytest.raises(mc.ModelError) as caught:
            gateway.ask()
        assert caught.value.code == "busy"
        assert not isinstance(caught.value, mc.GatewayUnavailable)
        assert 20 <= clock.now - began <= BUDGET
        assert gateway.requests <= 9


def test_a_free_model_is_asked_once_without_any_wait(clock: Clock) -> None:
    gateway = Gateway(200)
    gateway.ask()
    assert gateway.requests == 1 and clock.waits == []


# -- Retry-After ---------------------------------------------------------------------------


def test_the_gateways_own_time_is_kept(clock: Clock) -> None:
    gateway = Gateway(busy_for("7"), busy_for("5"), 200)
    gateway.ask()
    assert clock.waits == [7.0, 5.0]


def test_a_time_beyond_the_budget_is_not_waited_for(clock: Clock) -> None:
    gateway = Gateway(busy_for("31"))
    assert failure(gateway) == "busy"
    assert gateway.requests == 1 and clock.waits == []
    # The second one fits the budget alone, but not what the first wait left of it.
    gateway = Gateway(busy_for("20"), busy_for("11"), 200)
    assert failure(gateway) == "busy"
    assert gateway.requests == 2 and clock.waits == [20.0]
    for far in ("9" * 40, "Wed, 21 Oct 2099 07:28:00 GMT"):
        gateway = Gateway(busy_for(far), 200)
        assert failure(gateway) == "busy"
        assert gateway.requests == 1


@pytest.mark.parametrize(
    "value", ["", "soon", "-5", "1.5", "0", "5 seconds", "Wed, 21 Oct 2015 07:28:00 GMT"]
)
def test_an_unusable_time_leaves_the_normal_waits(clock: Clock, value: str) -> None:
    gateway = Gateway(busy_for(value), 200)
    gateway.ask()
    (pause,) = clock.waits
    assert 0.75 <= pause <= 1.25


# -- the original deadline -----------------------------------------------------------------


def test_waiting_never_outlives_the_calls_own_deadline(clock: Clock) -> None:
    gateway = Gateway(429, MODEL_CALL_DEADLINE_SECONDS=10)
    assert failure(gateway) == "busy"
    assert clock.elapsed < 10


def test_waiting_does_not_extend_the_deadline_of_the_answer(clock: Clock) -> None:
    gateway = Gateway(busy_for("9"), answer_of(clock, 20), MODEL_CALL_DEADLINE_SECONDS=20)
    assert failure(gateway) == "timeout"  # the model took the request: no longer "busy"
    assert clock.elapsed <= 21  # 9 s waiting and 11 of the answer, not 9 and 20


def outage(clock: Clock) -> list[Step]:
    """A 6 s outage (the client then pauses 0.5 s) and a 5 s wait for a slot."""

    return [after(clock, 6, httpx.ConnectError("gone")), busy_for("5")]


def wait_first(clock: Clock) -> list[Step]:
    return [busy_for("5"), after(clock, 4, 502)]


MIXED = pytest.mark.parametrize(
    ("trouble", "spent"),
    [(outage, 11.5), (wait_first, 9.5)],
    ids=["outage, then busy", "busy, then outage"],
)


@MIXED
def test_an_outage_and_a_wait_both_count_against_the_one_deadline(
    clock: Clock, trouble: Callable[[Clock], list[Step]], spent: float
) -> None:
    gateway = Gateway(*trouble(clock), answer_of(clock, 60), MODEL_CALL_DEADLINE_SECONDS=20)
    assert failure(gateway) == "timeout"
    assert gateway.requests == 3
    # Seen with the first chunk after 20 s. The answer has what is left, not 15 or 20 s.
    assert 20 < clock.elapsed <= 21, spent


@MIXED
def test_an_answer_that_fits_the_rest_of_the_deadline_is_given(
    clock: Clock, trouble: Callable[[Clock], list[Step]], spent: float
) -> None:
    question = mc.CancelToken()
    gateway = Gateway(*trouble(clock), answer_of(clock, 8), MODEL_CALL_DEADLINE_SECONDS=20)
    assert gateway.ask(question).finish_reason == "stop"
    assert clock.elapsed == spent + 8
    assert question.busy_spent == 5  # the outage is not waiting for a slot


def test_a_wait_that_an_outage_left_no_time_for_is_not_begun(clock: Clock) -> None:
    trouble = after(clock, 6, httpx.ConnectError("gone"))
    gateway = Gateway(trouble, busy_for("14"), 200, MODEL_CALL_DEADLINE_SECONDS=20)
    assert failure(gateway) == "busy"  # 14 s fit the budget, but only 13.5 s are left
    assert clock.elapsed == 6.5 and gateway.requests == 2


# Opening the connection: the transport tries again by itself, within the same deadline.


def reconnecting(handler: Callable[[httpx.Request], httpx.Response], **settings: Any) -> Any:
    client = client_with(handler, **settings)
    client._client = httpx.Client(
        transport=mc.Reconnecting(httpx.MockTransport(handler)), timeout=client._client.timeout
    )
    return client


def test_connection_attempts_and_their_pauses_stay_within_the_deadline(clock: Clock) -> None:
    allowed: list[float] = []

    def no_connection(request: httpx.Request) -> httpx.Response:
        allowed.append(request.extensions["timeout"]["connect"])
        clock.now += allowed[-1]
        raise httpx.ConnectTimeout("no connection", request=request)

    client = reconnecting(no_connection, MODEL_CALL_DEADLINE_SECONDS=20)
    with pytest.raises(mc.GatewayTimeout):
        client.chat(ASK, purpose="plan", max_tokens=5)
    assert allowed[:3] == [5, 5, 5] and allowed[3] == pytest.approx(3.5)  # after 0.5 and 1 s
    assert clock.elapsed == 20


def test_a_request_may_not_wait_longer_than_what_is_left(clock: Clock) -> None:
    asked: list[dict[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(dict(request.extensions["timeout"]))
        return busy_for("17") if len(asked) == 1 else httpx.Response(200, content=ANSWER)

    client = reconnecting(handler, MODEL_CALL_DEADLINE_SECONDS=20, MODEL_READ_TIMEOUT_SECONDS=60)
    client.chat(ASK, purpose="plan", max_tokens=5)
    assert asked[0] == {"connect": 5, "read": 20, "write": 10, "pool": 5}
    assert asked[1] == {"connect": 3, "read": 3, "write": 3, "pool": 3}


def test_a_call_without_a_deadline_reconnects_as_before(clock: Clock) -> None:
    attempts = [0]

    def refused(request: httpx.Request) -> httpx.Response:
        attempts[0] += 1
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(mc.GatewayUnavailable):
        reconnecting(refused).check([("premise", "hypothesis")])
    assert attempts[0] == 7 and clock.waits == [0, 0.5, 1, 2, 4, 8]


@pytest.fixture
def nobody_there() -> Iterator[str]:
    """An address that refuses every connection."""

    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))  # bound, never listening
        yield f"http://127.0.0.1:{closed.getsockname()[1]}"


def test_a_gateway_that_is_gone_is_reported_within_the_deadline(nobody_there: str) -> None:
    """The real transport and the real clock."""

    here = settings(LLM_BASE_URL=nobody_there, MODEL_CALL_DEADLINE_SECONDS=2)
    began = time.monotonic()
    with pytest.raises(mc.GatewayUnavailable):
        mc.GatewayModelClient(here).chat(ASK, purpose="plan", max_tokens=5)
    assert time.monotonic() - began < 2.2


def test_cancelling_ends_the_attempts_to_connect(nobody_there: str) -> None:
    question = mc.CancelToken()
    threading.Timer(1.0, question.cancel).start()  # in the pause of 1 s after 0.5 s
    began = time.monotonic()
    with pytest.raises(mc.InferenceCancelled):
        mc.GatewayModelClient(settings(LLM_BASE_URL=nobody_there)).chat(
            ASK, purpose="plan", max_tokens=5, cancel=question
        )
    assert time.monotonic() - began < 1.4


def test_cancelling_ends_the_pause_after_an_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mc, "RETRY_PAUSE_SECONDS", 5)
    gateway, question = Gateway(502), mc.CancelToken()
    threading.Timer(0.2, question.cancel).start()
    began = time.monotonic()
    assert failure(gateway, question) == "cancelled"
    assert time.monotonic() - began < 1.0 and gateway.requests == 1


# -- one question, several calls -----------------------------------------------------------


def test_the_calls_of_one_question_share_the_budget(clock: Clock) -> None:
    question = mc.CancelToken()
    assert failure(Gateway(429), question) == "busy"
    spent = clock.elapsed
    later = Gateway(429)
    assert failure(later, question) == "busy"  # asked once more, not waited for again
    assert later.requests == 1 and clock.elapsed == spent <= BUDGET


def test_two_calls_that_want_25_seconds_each_do_not_get_50(clock: Clock) -> None:
    question = mc.CancelToken()
    Gateway(busy_for("25"), 200).ask(question)  # the model takes this one
    second = Gateway(busy_for("25"), 200)
    assert failure(second, question) == "busy"
    assert second.requests == 1 and clock.waits == [25.0]
    Gateway(busy_for("5"), 200).ask(question)  # what is left can still be used
    assert clock.waits == [25.0, 5.0]
    assert question.busy_spent == BUDGET and question.busy_rejected == 3


def test_many_short_waits_add_up_to_one_budget(clock: Clock) -> None:
    question, answered = mc.CancelToken(), 0
    for _ in range(60):  # each call is refused once and then taken
        try:
            Gateway(429, 200).ask(question)
            answered += 1
        except mc.GatewayBusy:
            pass
    assert 24 <= answered <= 41  # waits of 0.75 to 1.25 s
    assert clock.elapsed == question.busy_spent == pytest.approx(BUDGET)
    free = Gateway(200)
    free.ask(question)  # an empty budget does not keep a free model from answering
    assert free.requests == 1


def test_a_budget_used_up_in_one_stage_leaves_none_to_the_next(clock: Clock) -> None:
    question = mc.CancelToken()
    Gateway(busy_for("20"), 200).ask(question)
    assert failure(Gateway(429), question) == "busy"  # waits for the last 10 s
    assert clock.elapsed == pytest.approx(BUDGET)
    for _ in range(3):
        later = Gateway(429)
        assert failure(later, question) == "busy"
        assert later.requests == 1
    assert clock.elapsed == pytest.approx(BUDGET)


def test_cancelling_in_a_later_stage_ends_the_question() -> None:
    question = mc.CancelToken(busy_spent=4.0, busy_rejected=2)
    Gateway(200).ask(question)
    threading.Timer(0.2, question.cancel).start()
    second, third = Gateway(busy_for("25")), Gateway(200)
    began = time.monotonic()
    assert failure(second, question) == "cancelled"
    assert time.monotonic() - began < 1.0
    assert failure(third, question) == "cancelled"
    assert (second.requests, third.requests) == (1, 0)
    assert question.busy_rejected == 3 and 4.0 < question.busy_spent < 5.0


def test_the_waiting_and_the_refusals_are_counted(clock: Clock) -> None:
    question = mc.CancelToken(busy_spent=2.5, busy_rejected=1)  # before the run existed
    Gateway(busy_for("3"), busy_for("4"), 200).ask(question)
    Gateway(200).ask(question)
    assert question.busy_rejected == 3
    assert question.busy_spent == pytest.approx(9.5)


def test_the_caller_hears_about_the_wait_until_a_slot_is_given(clock: Clock) -> None:
    told: list[tuple[bool, int]] = []
    gateway = Gateway(429, 429, 200)
    question = mc.CancelToken(lambda waiting: told.append((waiting, gateway.requests)))

    class Watched(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            told.append((question.waiting, -1))  # the model is writing: not waiting any more
            yield ANSWER

    gateway.steps[-1] = httpx.Response(200, stream=Watched())
    gateway.ask(question)
    assert told == [(True, 1), (False, 3), (False, -1)]  # once, not at every refusal
    Gateway(200).ask(question)
    assert len(told) == 3


def test_a_wait_that_ends_in_vain_is_over(clock: Clock) -> None:
    question = mc.CancelToken()
    failure(Gateway(429), question)
    assert question.waiting is False
    failure(Gateway(429, 401), mc.CancelToken())


# -- cancellation --------------------------------------------------------------------------


def test_cancelling_ends_the_wait_within_a_second() -> None:
    gateway = Gateway(busy_for("25"))
    question = mc.CancelToken()
    threading.Timer(0.2, question.cancel).start()
    began = time.monotonic()
    assert failure(gateway, question) == "cancelled"
    assert time.monotonic() - began < 1.0
    assert gateway.requests == 1


def test_a_cancelled_question_is_never_asked(clock: Clock) -> None:
    gateway, question = Gateway(200), mc.CancelToken()
    question.cancel()
    assert failure(gateway, question) == "cancelled"
    assert gateway.requests == 0


# -- everything that is not "busy" stays what it was ---------------------------------------


@pytest.mark.parametrize(
    ("steps", "code", "requests"),
    [
        ([401], "auth_failed", 1),
        ([403], "auth_failed", 1),
        ([400], "protocol_error", 1),
        ([httpx.ReadTimeout("no answer")], "timeout", 1),
        ([httpx.ConnectTimeout("no connection")], "timeout", 1),
        ([503], "unavailable", 2),
        ([404], "unavailable", 2),
        ([httpx.ConnectError("gone")], "unavailable", 2),
        ([429, 401], "auth_failed", 2),
        ([429, httpx.ReadTimeout("no answer")], "timeout", 2),
        # A busy answer in between does not buy an outage more than its one retry.
        ([429, 502, 429, 502], "unavailable", 4),
        ([502, 429], "busy", None),
    ],
)
def test_other_failures_keep_their_class_and_their_attempts(
    clock: Clock, steps: list[Step], code: str, requests: int | None
) -> None:
    gateway = Gateway(*steps)
    assert failure(gateway) == code
    assert requests is None or gateway.requests == requests
    assert clock.elapsed <= BUDGET + mc.RETRY_PAUSE_SECONDS


def test_an_outage_after_a_wait_is_still_tried_once_more(clock: Clock) -> None:
    gateway = Gateway(429, 502, 200)
    assert gateway.ask().text == "June: done"
    assert gateway.requests == 3


def test_an_answer_that_has_started_is_never_asked_for_again_as_busy(clock: Clock) -> None:
    cut = httpx.Response(200, content=f"data: {json.dumps(chunk('half'))}\n\n".encode())
    gateway = Gateway(429, cut, 200)
    assert failure(gateway) == "protocol_error"
    assert gateway.requests == 2


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.embed(["q"]),
        lambda c: c.check([("p", "h")]),
        lambda c: c.served_models(),
        lambda c: c.ready(),
    ],
)
def test_a_refusal_on_any_route_is_busy_not_unreachable(
    clock: Clock, call: Callable[[mc.GatewayModelClient], Any]
) -> None:
    gateway = Gateway(429)
    with pytest.raises(mc.ModelError) as caught:
        call(gateway.client)
    assert caught.value.code == "busy"


# -- the callers do not multiply the waiting -----------------------------------------------


def chat_only(*steps: Step) -> Gateway:
    """The health check answers; only the chat route gives the scripted steps."""

    gateway = Gateway(*steps)
    chat = gateway._answer

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json=HEALTH)
        return chat(request)

    gateway.client = client_with(answer)
    return gateway


def test_the_checked_arabic_answer_is_given_up_after_one_budget(clock: Clock) -> None:
    gateway = chat_only(429)
    reasons: list[str] = []
    assert to_arabic(gateway.client, ["Sales were 50 dollars."], None, reasons.append) is None
    assert reasons == ["busy"]
    assert clock.elapsed <= BUDGET


def test_an_arabic_question_says_that_the_model_is_busy(clock: Clock) -> None:
    with pytest.raises(TranslationFailed) as caught:
        to_english(chat_only(429).client, "ما إجمالي الإيرادات؟")
    assert caught.value.code == "busy"
    assert clock.elapsed <= BUDGET


def test_the_optional_reading_leaves_the_question_to_the_rules(clock: Clock) -> None:
    assert read_question(chat_only(429).client, "Explain the busiest month.") is None
    assert clock.elapsed <= BUDGET


# -- load: the real gateway app with its four slots, and more questions than slots ----------


@pytest.mark.skipif(not GATEWAY_FILE.exists(), reason="ml/ not in this build")
def test_ten_questions_at_once_all_get_an_answer_from_four_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real time, a tenth of the real waits, and a stub chat server of 0.25 s per answer."""

    monkeypatch.setattr(mc, "BUSY_PAUSES", tuple(p / 10 for p in mc.BUSY_PAUSES))
    monkeypatch.setattr(mc, "BUSY_BUDGET_SECONDS", 3.0)
    now, most, answers = [0], [0], [0]

    async def chat_server(request: httpx.Request) -> httpx.Response:
        now[0] += 1
        most[0] = max(most[0], now[0])
        await asyncio.sleep(0.25)
        now[0] -= 1
        answers[0] += 1
        return vllm_stub(request)

    gateway = load_gateway()
    config = gateway.GatewayConfig(token=GATEWAY_TOKEN, vllm_api_key="vllm-local-key")
    assert config.max_concurrent_chats == 4
    transport = httpx.MockTransport(chat_server)
    app = gateway.create_app(config, embedder=None, checker=None, transport=transport)
    tokens = [mc.CancelToken() for _ in range(10)]
    with TestClient(app, base_url=ROOT) as served, ThreadPoolExecutor(10) as pool:
        client = backend_client(served)

        def ask(token: mc.CancelToken) -> str:
            messages = [{"role": "user", "content": "x"}]
            return client.chat(messages, purpose="sql", max_tokens=8, cancel=token).text

        began = time.monotonic()
        texts = list(pool.map(ask, tokens))
        took = time.monotonic() - began
    assert texts == ['{"sql": "SELECT 1"}'] * 10
    assert answers[0] == 10, "one generation per question"
    assert most[0] <= 4
    assert sum(t.busy_rejected for t in tokens) > 0, "some had to wait"
    assert took < 3.0
