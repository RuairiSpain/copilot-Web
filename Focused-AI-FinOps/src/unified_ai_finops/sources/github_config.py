"""Prevent accidentally combining potentially overlapping GitHub billing feeds."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from ..models import StrictModel
from .errors import SourceDeniedError, SourceError, SourceIncompleteError, SourceTransientError
from .github import SLUG, ReportKind, ScopeKind, _validate_completed_day, fetch_usage


class GitHubFeed(StrictModel):
    scope_kind: ScopeKind
    scope_name: str
    report: ReportKind
    cost_center_id: UUID | None = None
    effective_from: Annotated[date, Field(strict=True)]
    effective_to: Annotated[date, Field(strict=True)]

    @model_validator(mode="after")
    def validate_feed(self) -> "GitHubFeed":
        if not SLUG.fullmatch(self.scope_name):
            raise ValueError("invalid GitHub scope name")
        if self.cost_center_id is not None and self.scope_kind != "enterprise":
            raise ValueError("cost-center filtering requires an enterprise scope")
        if self.effective_from >= self.effective_to:
            raise ValueError("feed interval must be nonempty")
        return self


class GitHubCostCenterAssignment(StrictModel):
    """A customer-approved association from one enterprise center to a reporting key."""

    enterprise: str
    cost_center_id: UUID
    reporting_center_key: Annotated[str, Field(min_length=1, max_length=256)]
    effective_from: Annotated[date, Field(strict=True)]
    effective_to: Annotated[date, Field(strict=True)]
    priority: Annotated[int, Field(strict=True, ge=0)]
    rule_id: Annotated[str, Field(min_length=1, max_length=256)]
    approved: Annotated[bool, Field(strict=True)]

    @model_validator(mode="after")
    def validate_assignment(self) -> "GitHubCostCenterAssignment":
        if not SLUG.fullmatch(self.enterprise):
            raise ValueError("invalid GitHub enterprise name")
        if self.cost_center_id.int == 0:
            raise ValueError("cost center ID must not be nil")
        if self.effective_from >= self.effective_to:
            raise ValueError("assignment interval must be nonempty")
        for value in (self.reporting_center_key, self.rule_id):
            if not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
                raise ValueError(
                    "assignment keys must be nonempty and contain no control characters"
                )
        return self


def _validated_feeds(feeds: Sequence[GitHubFeed]) -> tuple[GitHubFeed, ...]:
    if any(not isinstance(feed, GitHubFeed) for feed in feeds):
        raise TypeError("feeds must contain GitHubFeed values")
    validated = tuple(
        GitHubFeed.model_validate({name: getattr(feed, name) for name in GitHubFeed.model_fields})
        for feed in feeds
    )
    for index, first in enumerate(validated):
        for second in validated[index + 1 :]:
            if first.report != second.report:
                continue
            if (
                first.effective_from >= second.effective_to
                or second.effective_from >= first.effective_to
            ):
                continue
            same_scope = first.scope_name.casefold() == second.scope_name.casefold()
            overlapping_centers = (
                first.cost_center_id is None
                or second.cost_center_id is None
                or first.cost_center_id == second.cost_center_id
            )
            if first.scope_kind != second.scope_kind or (same_scope and overlapping_centers):
                raise ValueError("GitHub feeds overlap for the same report")
    return validated


def validate_disjoint_feeds(feeds: Sequence[GitHubFeed]) -> None:
    """Reject same-report scope overlaps without assuming organization membership."""
    _validated_feeds(feeds)


@dataclass(frozen=True)
class GitHubFeedResult:
    feed: GitHubFeed
    day: date
    status: Literal["complete", "denied", "incomplete", "failed"]
    rows: tuple[dict[str, object], ...]
    retry_after: float | None = None


def collect_feeds(
    *,
    feeds: Sequence[GitHubFeed],
    day: date,
    token_for_feed: Callable[[GitHubFeed], str],
    fetch: Callable[..., list[dict[str, object]]] = fetch_usage,
) -> tuple[GitHubFeedResult, ...]:
    """Validate all feed overlaps before collecting each active feed independently."""
    validated = _validated_feeds(feeds)
    _validate_completed_day(day)
    results: list[GitHubFeedResult] = []
    for feed in validated:
        if not feed.effective_from <= day < feed.effective_to:
            continue
        try:
            token = token_for_feed(feed)
            rows = fetch(
                scope_kind=feed.scope_kind,
                scope_name=feed.scope_name,
                report=feed.report,
                day=day,
                token=token,
                cost_center_id=str(feed.cost_center_id) if feed.cost_center_id else None,
            )
        except (PermissionError, SourceDeniedError):
            results.append(GitHubFeedResult(feed, day, "denied", ()))
        except SourceIncompleteError:
            results.append(GitHubFeedResult(feed, day, "incomplete", ()))
        except SourceTransientError as exc:
            results.append(GitHubFeedResult(feed, day, "failed", (), retry_after=exc.retry_after))
        except (SourceError, TimeoutError, ConnectionError):
            results.append(GitHubFeedResult(feed, day, "failed", ()))
        else:
            results.append(GitHubFeedResult(feed, day, "complete", tuple(rows)))
    return tuple(results)
