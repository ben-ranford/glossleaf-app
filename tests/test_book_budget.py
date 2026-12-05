import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from glossleaf.book_budget import BookBudget, BudgetExceeded, Limits, Price, Reply

LIMITS = Limits(requests=2, nanodollars=1200, seconds=5, output_tokens=20)
PRICE = Price(input_per_token=1, output_per_token=5, per_request=4)


def test_concurrent_reservation_and_reconciliation() -> None:
    entered = threading.Event()
    release = threading.Event()
    book = BookBudget(LIMITS, PRICE)

    def receive(body: bytes, timeout: float) -> Reply:
        assert body == b"payload" and 0 < timeout <= 5
        entered.set()
        assert release.wait(3)
        return Reply("accepted", 10, 2)

    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(book.send, b"payload", receive)
        assert entered.wait(3)
        with pytest.raises(BudgetExceeded, match="cost"):
            book.send(b"retry", receive)
        release.set()
        assert first.result() == "accepted"
    assert book.usage == (1, 24)
    assert book.send(b"payload", receive) == "accepted"
    with pytest.raises(BudgetExceeded, match="request"):
        book.send(b"payload", receive)


def test_timeout_retains_reservation() -> None:
    book = BookBudget(LIMITS, PRICE)

    def timeout(body: bytes, seconds: float) -> Reply:
        raise TimeoutError

    with pytest.raises(TimeoutError):
        book.send(b"x", timeout)
    assert book.usage == (1, 1129)
    with pytest.raises(BudgetExceeded, match="cost"):
        book.send(b"x", timeout)
    assert book.dispatched == 1


def test_preflight_rejection_does_not_enter_transport() -> None:
    book = BookBudget(replace(LIMITS, requests=1), PRICE)
    assert book.send(b"x", lambda *_: Reply("ok", 1, 1)) == "ok"
    with pytest.raises(BudgetExceeded):
        book.send(b"x", lambda *_: Reply("unused", 1, 1))
    assert book.dispatched == 1


@pytest.mark.parametrize(
    "reply", [Reply("ok", None, None), Reply("ok", None, 2), Reply("ok", 1, None)]
)
def test_missing_usage_retains_full_reservation(reply: Reply) -> None:
    book = BookBudget(LIMITS, PRICE)
    assert book.send(b"x", lambda *_: reply) == "ok"
    assert book.usage == (1, 1129)


@pytest.mark.parametrize("value", [(-1, 0), (0, -1), (True, 1), (1, True)])
def test_invalid_usage_retains_reservation(value: tuple[int, int]) -> None:
    book = BookBudget(LIMITS, PRICE)
    with pytest.raises(OSError, match="invalid"):
        book.send(b"x", lambda *_: Reply("unexpected", *value))
    assert book.usage == (1, 1129)


@pytest.mark.parametrize("usage", [(4000, 1), (1, 21)])
def test_unexpected_usage_disables_future_requests(usage: tuple[int, int]) -> None:
    book = BookBudget(replace(LIMITS, nanodollars=9000), PRICE)
    with pytest.raises(BudgetExceeded, match="reserved"):
        book.send(b"x", lambda *_: Reply("ignored", *usage))
    assert book.usage == (1, PRICE.cost(*usage))
    with pytest.raises(BudgetExceeded, match="cost"):
        book.send(b"x", lambda *_: Reply("unused", 0, 0))


def test_elapsed_time_before_and_after_dispatch() -> None:
    now = [0.0]
    book = BookBudget(LIMITS, PRICE, clock=lambda: now[0])

    def late(body: bytes, timeout: float) -> Reply:
        assert timeout == 5
        now[0] = 6
        return Reply("late", 1, 1)

    with pytest.raises(BudgetExceeded, match="arrived"):
        book.send(b"body", late)
    with pytest.raises(BudgetExceeded, match="time"):
        book.send(b"body", late)
    assert book.usage == (1, 10)


def test_uncapped_book_can_continue_past_previous_deadline_and_request_count() -> None:
    now = [0.0]
    book = BookBudget(
        replace(LIMITS, requests=None, seconds=None), Price(0, 0), clock=lambda: now[0]
    )

    def receive(body: bytes, timeout: float) -> Reply:
        assert timeout == 60
        now[0] += 20
        return Reply("ok", 1, 1)

    for _ in range(5):
        assert book.send(b"x", receive) == "ok"
    assert now[0] == 100
    assert book.dispatched == 5


def test_invalid_configuration() -> None:
    with pytest.raises(ValueError):
        replace(LIMITS, requests=0)
    for seconds in (0, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            replace(LIMITS, seconds=seconds)
    with pytest.raises(ValueError):
        replace(PRICE, per_request=-1)
