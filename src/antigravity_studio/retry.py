"""Bounded retry with full-jitter exponential backoff. Only RETRYABLE failures are retried."""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from antigravity_studio.errors import (
    ErrorClass,
    StudioError,
    StudioFailure,
    classify_exception,
    with_detail,
)

T = TypeVar("T")


@dataclass(frozen=True)
class RetryPolicy:
    """How many times, how fast and for how long an operation may be retried."""

    max_attempts: int = 4
    base_delay_sec: float = 1.0
    max_delay_sec: float = 60.0
    total_budget_sec: float = 300.0


DEFAULT_POLICY = RetryPolicy()


def backoff_delay(attempt: int, policy: RetryPolicy, rng: random.Random) -> float:
    """Full-jitter exponential delay: uniform(0, min(max_delay, base * 2**(attempt-1)))."""
    if attempt < 1:
        raise ValueError("attempt must be >= 1")
    exponent = min(attempt - 1, 62)  # keeps the float power finite for absurd attempt counts
    ceiling = min(policy.max_delay_sec, policy.base_delay_sec * 2**exponent)
    return rng.uniform(0.0, ceiling)


def _final(failure: StudioFailure, attempts: int, reason: str) -> StudioFailure:
    return with_detail(failure, f"attempts={attempts}; {reason}")


def run_with_retry(
    fn: Callable[[], T],
    *,
    policy: RetryPolicy = DEFAULT_POLICY,
    classify: Callable[[Exception], StudioFailure] = classify_exception,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    rng: random.Random | None = None,
    on_attempt: Callable[[int, StudioFailure, float], None] | None = None,
) -> T:
    """Call ``fn`` until it succeeds, a non-retryable failure occurs, or the policy is spent.

    ``on_attempt(attempt, failure, delay)`` fires before each wait. When giving up, a StudioError
    is raised whose ``failure.detail`` records the attempt count.
    """
    jitter = rng if rng is not None else random.Random()
    started = clock()
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn()
        except Exception as exc:
            failure = classify(exc)
            elapsed = clock() - started
            remaining = policy.total_budget_sec - elapsed
            if failure.error_class is not ErrorClass.RETRYABLE:
                raise StudioError(_final(failure, attempt, "not retryable")) from exc
            if attempt >= policy.max_attempts:
                raise StudioError(_final(failure, attempt, "max attempts reached")) from exc
            if remaining <= 0:
                raise StudioError(_final(failure, attempt, "time budget exhausted")) from exc
            delay = max(failure.retry_after_sec or 0.0, backoff_delay(attempt, policy, jitter))
            delay = min(delay, remaining)
            if on_attempt is not None:
                on_attempt(attempt, failure, delay)
            sleep(delay)

