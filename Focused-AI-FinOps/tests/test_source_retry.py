from io import BytesIO
from urllib.error import HTTPError

import pytest

from unified_ai_finops.sources import directory, github, m365, retail
from unified_ai_finops.sources.errors import (
    SourceDeniedError,
    SourceError,
    SourceIncompleteError,
    SourceTransientError,
)
from unified_ai_finops.sources.http import read_bounded
from unified_ai_finops.sources.retry import retry_after_seconds, retry_transient


@pytest.mark.parametrize(
    "module,code,headers,expected,delay",
    [
        (github, 403, {"Retry-After": "4"}, SourceTransientError, 4),
        (github, 403, {}, SourceDeniedError, None),
        (github, 429, {"Retry-After": "7"}, SourceTransientError, 7),
        (m365, 403, {}, SourceDeniedError, None),
        (m365, 429, {"Retry-After": "5"}, SourceTransientError, 5),
    ],
)
def test_http_error_classification(monkeypatch, module, code, headers, expected, delay):
    class Opener:
        def open(self, request, timeout):
            raise HTTPError(request.full_url, code, "synthetic", headers, None)

    monkeypatch.setattr(module, "build_opener", lambda *_args: Opener())
    with pytest.raises(expected) as result:
        module._request("https://example.invalid", "synthetic-token")
    if delay is not None:
        assert result.value.retry_after == delay


def test_denial_is_not_retried():
    calls = []

    def request():
        calls.append(1)
        raise SourceDeniedError("denied")

    with pytest.raises(SourceDeniedError):
        retry_transient(request, max_attempts=3, sleep=lambda _: pytest.fail("must not sleep"))
    assert len(calls) == 1


def test_github_rate_limit_without_reset_is_deferred(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise HTTPError(
                request.full_url, 403, "synthetic", {"X-RateLimit-Remaining": "0"}, None
            )

    monkeypatch.setattr(github, "build_opener", lambda *_args: Opener())
    with pytest.raises(SourceTransientError) as result:
        github._request("https://example.invalid", "synthetic-token")
    assert result.value.retry_after == 31


def test_invalid_retry_headers_fail_closed():
    assert retry_after_seconds("0003", source="test") == 3
    assert retry_after_seconds("3600", source="test") == 3600
    assert retry_after_seconds("3601", source="test") == 3601
    for header in ("invalid", "9" * 129):
        with pytest.raises(SourceError, match="Retry-After"):
            retry_after_seconds(header, source="test")
    with pytest.raises(SourceError, match="excessive Retry-After"):
        retry_after_seconds("1000000001", source="test")


def test_retry_after_is_never_shortened_to_the_local_retry_budget():
    delay = retry_after_seconds("100", source="test")
    assert delay == 100
    error = SourceTransientError("throttled", retry_after=delay)
    with pytest.raises(SourceTransientError) as raised:
        retry_transient(
            lambda: (_ for _ in ()).throw(error),
            max_attempts=2,
            sleep=lambda _: pytest.fail("must not retry before Retry-After"),
            jitter=lambda _a, _b: 0.0,
        )
    assert raised.value.retry_after == 100


def test_excessive_retry_after_http_date_is_rejected():
    from datetime import UTC, datetime, timedelta
    from email.utils import format_datetime

    future = datetime.now(UTC) + timedelta(days=36525)
    with pytest.raises(SourceError, match="excessive Retry-After"):
        retry_after_seconds(format_datetime(future, usegmt=True), source="test")


@pytest.mark.parametrize("module", [directory, github, m365, retail])
def test_short_valid_json_is_not_accepted_as_a_complete_response(monkeypatch, module):
    class Opener:
        def open(self, request, timeout):
            response = BytesIO(b"{}")
            response.headers = {"Content-Length": "5"}
            return response

    monkeypatch.setattr(module, "build_opener", lambda *_args: Opener())
    with pytest.raises(SourceTransientError, match="truncated"):
        if module is retail:
            module._request("https://example.invalid")
        else:
            module._request("https://example.invalid", "synthetic-token")


def test_bounded_read_rejects_bad_or_oversized_content_lengths():
    response = BytesIO(b"{}")
    response.headers = {"Content-Length": "bad"}
    with pytest.raises(SourceError, match="Content-Length"):
        read_bounded(response, source="test", limit=10)
    response.headers = {"Content-Length": "11"}
    with pytest.raises(SourceIncompleteError, match="size limit"):
        read_bounded(response, source="test", limit=10)
