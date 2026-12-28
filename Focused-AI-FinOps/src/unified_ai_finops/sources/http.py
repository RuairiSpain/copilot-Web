"""Bounded response reads with explicit truncated-content detection."""

from typing import Protocol

from .errors import SourceError, SourceIncompleteError, SourceTransientError


class Headers(Protocol):
    def get(self, name: str) -> str | None: ...


class Response(Protocol):
    headers: Headers

    def read(self, amount: int) -> bytes: ...


def read_bounded(response: Response, *, source: str, limit: int) -> bytes:
    length = response.headers.get("Content-Length")
    expected: int | None = None
    if length is not None:
        if not length.isascii() or not length.isdigit():
            raise SourceError(f"{source} returned an invalid Content-Length")
        digits = length.lstrip("0") or "0"
        if len(digits) > len(str(limit)) or int(digits) > limit:
            raise SourceIncompleteError(f"{source} response exceeds the configured size limit")
        expected = int(digits)
    data = response.read(limit + 1)
    if len(data) > limit:
        raise SourceIncompleteError(f"{source} response exceeds the configured size limit")
    if expected is not None and len(data) != expected:
        raise SourceTransientError(f"{source} returned a truncated response")
    return data
