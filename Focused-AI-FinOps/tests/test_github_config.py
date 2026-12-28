from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from unified_ai_finops.sources import github
from unified_ai_finops.sources.github_config import (
    GitHubFeed,
    collect_feeds,
    validate_disjoint_feeds,
)


def feed(kind, name, start=1, end=3, report="ai_credit"):
    return GitHubFeed(
        scope_kind=kind,
        scope_name=name,
        report=report,
        effective_from=date(2026, 12, start),
        effective_to=date(2026, 12, end),
    )


def test_potential_enterprise_organization_overlap_rejected():
    with pytest.raises(ValueError, match="overlap"):
        validate_disjoint_feeds([feed("enterprise", "one"), feed("organization", "other")])


def test_duplicate_scopes_are_case_insensitive_and_adjacent_periods_are_allowed():
    with pytest.raises(ValueError, match="overlap"):
        validate_disjoint_feeds([feed("organization", "Org"), feed("organization", "org")])
    validate_disjoint_feeds(
        [feed("organization", "org"), feed("organization", "ORG", start=3, end=4)]
    )


def test_distinct_organizations_and_reports_remain_separate():
    validate_disjoint_feeds(
        [
            feed("organization", "one"),
            feed("organization", "two"),
            feed("enterprise", "example", report="premium_request"),
        ]
    )


def test_invalid_scope_and_empty_interval_rejected():
    with pytest.raises(ValueError):
        feed("organization", "../other")
    with pytest.raises(ValueError):
        feed("organization", "one", start=1, end=1)


def test_feed_collection_isolates_denied_scopes_after_overlap_validation():
    def token(item):
        if item.scope_name == "two":
            raise PermissionError("private")
        return "synthetic-token"

    def fetch(**kwargs):
        assert kwargs["scope_name"] == "one"
        return [{"sku": "demo"}]

    results = collect_feeds(
        feeds=[feed("organization", "one"), feed("organization", "two")],
        day=date(2026, 12, 1),
        token_for_feed=token,
        fetch=fetch,
    )
    assert [result.status for result in results] == ["complete", "denied"]
    assert results[0].day == date(2026, 12, 1)
    assert results[1].rows == ()


def test_unfinished_feed_day_is_rejected_before_credentials_even_with_custom_fetch(monkeypatch):
    class Clock(datetime):
        current = datetime(2026, 12, 1, 23, 59, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.current

    monkeypatch.setattr(github, "datetime", Clock)
    calls = []

    def fetch(**_kwargs):
        calls.append("fetch")
        Clock.current += timedelta(minutes=1)
        return []

    def token(_feed):
        calls.append("token")
        return "token"

    with pytest.raises(ValueError, match="completed UTC day"):
        collect_feeds(
            feeds=[feed("enterprise", "one")],
            day=date(2026, 12, 1),
            token_for_feed=token,
            fetch=fetch,
        )
    assert calls == []
    Clock.current += timedelta(minutes=1)
    result = collect_feeds(
        feeds=[feed("enterprise", "one")],
        day=date(2026, 12, 1),
        token_for_feed=token,
        fetch=fetch,
    )
    assert result[0].status == "complete"
    assert calls == ["token", "fetch"]


def test_overlapping_feeds_rejected_before_fetching_credentials():
    def forbidden(*_args, **_kwargs):
        raise AssertionError("must not request credentials")

    with pytest.raises(ValueError, match="overlap"):
        collect_feeds(
            feeds=[feed("organization", "one"), feed("enterprise", "one")],
            day=date(2026, 12, 1),
            token_for_feed=forbidden,
            fetch=forbidden,
        )


def test_disjoint_enterprise_cost_centers_do_not_overlap():
    first = feed("enterprise", "one").model_copy(
        update={"cost_center_id": UUID("00000000-0000-0000-0000-000000000001")}
    )
    second = first.model_copy(
        update={"cost_center_id": UUID("00000000-0000-0000-0000-000000000002")}
    )
    validate_disjoint_feeds([first, second])
    with pytest.raises(ValueError, match="overlap"):
        validate_disjoint_feeds([feed("enterprise", "one"), first])
    with pytest.raises(ValueError, match="enterprise"):
        GitHubFeed(
            scope_kind="organization",
            scope_name="one",
            report="ai_credit",
            cost_center_id=first.cost_center_id,
            effective_from=date(2026, 12, 1),
            effective_to=date(2026, 12, 3),
        )


def test_unvalidated_model_copy_cannot_bypass_overlap_checks():
    first = feed("enterprise", "one").model_copy(
        update={"cost_center_id": UUID("00000000-0000-0000-0000-000000000001")}
    )
    copied = first.model_copy(update={"cost_center_id": str(first.cost_center_id)})
    with pytest.raises(ValueError, match="overlap"):
        validate_disjoint_feeds([first, copied])

    def forbidden(*_args, **_kwargs):
        raise AssertionError("must not request credentials")

    with pytest.raises(ValueError, match="overlap"):
        collect_feeds(
            feeds=[first, copied],
            day=date(2026, 12, 1),
            token_for_feed=forbidden,
            fetch=forbidden,
        )


def test_collection_revalidates_copied_feed_before_transport():
    invalid = feed("organization", "one").model_copy(
        update={"cost_center_id": UUID("00000000-0000-0000-0000-000000000001")}
    )

    def forbidden(*_args, **_kwargs):
        raise AssertionError("must not request credentials")

    with pytest.raises(ValueError, match="enterprise"):
        collect_feeds(
            feeds=[invalid],
            day=date(2026, 12, 1),
            token_for_feed=forbidden,
            fetch=forbidden,
        )
