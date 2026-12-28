"""Bounded retry handling for read-only source requests."""

import math
import random
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import TypeVar

from .errors import SourceError, SourceTransientError

T = TypeVar("T")
MAX_RETRY_AFTER_SECONDS = 1_000_000_000.0


def retry_after_seconds(value: str | None, *, source: str) -> float | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 128:
        raise SourceError(f"{source} returned an invalid Retry-After header")
    if value.isascii() and value.isdigit():
        try:
            seconds = float(int(value))
        except (ValueError, OverflowError):
            raise SourceError(f"{source} returned an invalid Retry-After header") from None
        if seconds > MAX_RETRY_AFTER_SECONDS:
            raise SourceError(f"{source} returned an excessive Retry-After header")
        return seconds
    try:
        when = parsedate_to_datetime(value)
        if when.utcoffset() is None:
            raise ValueError("timezone required")
        seconds = max(0.0, (when - datetime.now(UTC)).total_seconds())
        if seconds > MAX_RETRY_AFTER_SECONDS:
            raise SourceError(f"{source} returned an excessive Retry-After header")
        return seconds
    except SourceError:
        raise
    except (TypeError, ValueError, OverflowError):
        raise SourceError(f"{source} returned an invalid Retry-After header") from None


def retry_transient(
    request: Callable[[], T],
    *,
    max_attempts: int,
    sleep: Callable[[float], None] = time.sleep,
    jitter: Callable[[float, float], float] = random.uniform,
) -> T:
    if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
        raise ValueError("max_attempts must be between 1 and 10")
    for attempt in range(max_attempts):
        try:
            return request()
        except SourceTransientError as exc:
            if attempt + 1 == max_attempts:
                raise
            delay = exc.retry_after
            if delay is not None and (
                type(delay) not in (int, float)
                or not math.isfinite(delay)
                or delay < 0
                or delay > 30
            ):
                raise
            cap = min(30.0, 2.0**attempt)
            backoff = jitter(0.0, cap)
            if not math.isfinite(backoff) or not 0 <= backoff <= cap:
                raise ValueError("jitter must return a finite value within its bounds")
            sleep(max(delay or 0.0, backoff))
    raise AssertionError("unreachable retry state")
