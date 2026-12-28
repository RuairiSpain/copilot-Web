"""Accumulate usage-only Anthropic streaming metadata without retaining content."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .models import SourceScope, UsageObservation
from .normalization import normalize_api_usage

FIELDS = frozenset(
    {"input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"}
)


@dataclass(frozen=True)
class StreamResult:
    observation: UsageObservation
    stream_completed: bool
    usage_complete: bool


class AnthropicStreamUsage:
    """Track cumulative reported usage; events after completion are invalid."""

    def __init__(self) -> None:
        self._usage: dict[str, int] = {}
        self._started = False
        self._completed = False
        self._output_delta_accepted = False
        self._usage_invalid = False

    def ingest(self, event: Mapping[str, Any]) -> None:
        event_type = event.get("type")
        if self._completed:
            raise ValueError("stream has already completed")
        if event_type == "message_start":
            if self._started:
                raise ValueError("duplicate message start")
            message = event.get("message")
            if not isinstance(message, Mapping):
                raise ValueError("message start lacks a message object")
            self._update(message.get("usage"))
            self._started = True
        elif event_type == "message_delta":
            if not self._started:
                raise ValueError("message delta before start")
            usage = event.get("usage")
            self._update(usage)
            if isinstance(usage, Mapping) and usage.get("output_tokens") is not None:
                self._output_delta_accepted = True
        elif event_type == "message_stop":
            if not self._started:
                raise ValueError("message stop before start")
            self._completed = True

    def _update(self, usage: Any) -> None:
        if usage is None:
            return
        if not isinstance(usage, Mapping):
            self._usage_invalid = True
            raise TypeError("usage must be an object")
        updates: dict[str, int] = {}
        try:
            for field in FIELDS:
                value = usage.get(field)
                if value is None:
                    continue
                if type(value) is not int or value < 0:
                    raise ValueError("usage counts must be nonnegative integers")
                if field in self._usage and value < self._usage[field]:
                    raise ValueError("cumulative usage decreased")
                updates[field] = value
        except ValueError:
            self._usage_invalid = True
            raise
        self._usage.update(updates)

    def result(
        self,
        *,
        scope: SourceScope,
        native_id: str,
        observed_at: datetime,
        model: str | None = None,
        deployment: str | None = None,
    ) -> StreamResult:
        if not self._started:
            raise ValueError("stream has not started")
        observation = normalize_api_usage(
            protocol="anthropic-messages-v1",
            usage=self._usage,
            scope=scope,
            native_id=native_id,
            observed_at=observed_at,
            model=model,
            deployment=deployment,
        )
        return StreamResult(
            observation=observation,
            stream_completed=self._completed,
            usage_complete=(
                self._completed
                and self._output_delta_accepted
                and not self._usage_invalid
                and observation.input_tokens is not None
                and observation.output_tokens is not None
            ),
        )
