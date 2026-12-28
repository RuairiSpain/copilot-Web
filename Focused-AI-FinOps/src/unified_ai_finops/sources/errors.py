"""Errors raised by read-only source adapters."""


class SourceError(RuntimeError):
    """Source request or completeness failure without sensitive response content."""


class SourceTransientError(SourceError):
    """A source request may succeed after a bounded retry."""

    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class SourceIncompleteError(SourceError):
    """The source returned an incomplete result for the requested window."""


class SourceDeniedError(SourceError):
    """The source denied the scoped identity."""
