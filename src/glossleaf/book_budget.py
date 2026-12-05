"""Per-conversion reservations for contextual hint requests."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass


class BudgetExceeded(OSError):
    """The next request would exceed a limit for this book."""


@dataclass(frozen=True)
class Limits:
    requests: int | None
    nanodollars: int
    seconds: float | None
    output_tokens: int

    def __post_init__(self) -> None:
        if min(self.nanodollars, self.output_tokens) <= 0 or (
            self.requests is not None and self.requests <= 0
        ):
            raise ValueError("Request, cost and output limits must be positive.")
        if self.seconds is not None and (
            not math.isfinite(self.seconds) or self.seconds <= 0
        ):
            raise ValueError("The time limit must be finite and positive.")


@dataclass(frozen=True)
class Price:
    """Conservative bounds for one pinned model route, in billionths of a dollar."""

    input_per_token: int
    output_per_token: int
    per_request: int = 0

    def __post_init__(self) -> None:
        if min(self.input_per_token, self.output_per_token, self.per_request) < 0:
            raise ValueError("Provider rates cannot be negative.")

    def cost(self, input_tokens: int, output_tokens: int) -> int:
        return (
            self.per_request
            + input_tokens * self.input_per_token
            + output_tokens * self.output_per_token
        )


@dataclass(frozen=True)
class Reply:
    text: str
    input_tokens: int | None
    output_tokens: int | None


class BookBudget:
    """Count requests before dispatch and retain reservations with unknown usage."""

    def __init__(
        self,
        limits: Limits,
        price: Price,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limits = limits
        self._price = price
        self._clock = clock
        self._deadline = None if limits.seconds is None else clock() + limits.seconds
        self._spent = 0
        self._requests = 0
        self._dispatched = 0
        self._lock = threading.Lock()
        self._unpriced = False

    @property
    def usage(self) -> tuple[int, int]:
        """Return attempted requests and their charged or reserved nanodollars."""
        with self._lock:
            return self._requests, self._spent

    @property
    def dispatched(self) -> int:
        """Return transports entered after a successful budget reservation."""
        with self._lock:
            return self._dispatched

    def send(self, body: bytes, transport: Callable[[bytes, float], Reply]) -> str:
        # Allow for UTF-8 input and provider message framing.
        input_bound = len(body) + 1024
        reserve = self._price.cost(input_bound, self.limits.output_tokens)
        with self._lock:
            request_limit = self.limits.requests
            timeout = (
                60.0
                if self._deadline is None
                else min(60.0, self._deadline - self._clock())
            )
            if timeout <= 0 or (
                request_limit is not None and self._requests >= request_limit
            ):
                raise BudgetExceeded("The book reached its request or time limit.")
            if self._unpriced or self._spent + reserve > self.limits.nanodollars:
                raise BudgetExceeded("The book reached its estimated cost limit.")
            self._requests += 1
            self._spent += reserve
            self._dispatched += 1
        reply = transport(body, timeout)
        used_input, used_output = reply.input_tokens, reply.output_tokens
        if used_input is not None and used_output is not None:
            if (
                type(used_input) is not int
                or type(used_output) is not int
                or min(used_input, used_output) < 0
            ):
                raise OSError("Provider reported invalid token usage.")
            charge = self._price.cost(used_input, used_output)
            with self._lock:
                self._spent += charge - reserve
                if used_input > input_bound or used_output > self.limits.output_tokens:
                    self._unpriced = True
                    raise BudgetExceeded(
                        "Provider usage exceeded the reserved token bound."
                    )
        if self._deadline is not None and self._clock() > self._deadline:
            raise BudgetExceeded("The response arrived after the book's deadline.")
        return reply.text
