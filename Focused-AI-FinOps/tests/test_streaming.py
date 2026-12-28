from datetime import UTC, datetime

import pytest

from unified_ai_finops.models import SourceScope
from unified_ai_finops.streaming import AnthropicStreamUsage

SCOPE = SourceScope(tenant_id="t", resource_id="r", source="foundry")
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def test_streaming_counts_are_cumulative_not_added():
    stream = AnthropicStreamUsage()
    stream.ingest(
        {
            "type": "message_start",
            "message": {
                "usage": {
                    "input_tokens": 2,
                    "cache_read_input_tokens": 3,
                    "cache_creation_input_tokens": 0,
                    "output_tokens": 0,
                },
                "content": "not retained",
            },
        }
    )
    stream.ingest({"type": "message_delta", "usage": {"output_tokens": 5}})
    stream.ingest({"type": "message_delta", "usage": {"output_tokens": 7}})
    assert not stream.result(scope=SCOPE, native_id="id", observed_at=NOW).usage_complete
    stream.ingest({"type": "message_stop"})
    result = stream.result(scope=SCOPE, native_id="id", observed_at=NOW)
    assert result.stream_completed and result.usage_complete
    assert result.observation.input_tokens == 5
    assert result.observation.output_tokens == 7
    assert result.observation.total_tokens == 12


def test_stream_incomplete_and_decreasing_counts_are_not_treated_as_complete():
    stream = AnthropicStreamUsage()
    stream.ingest({"type": "message_start", "message": {"usage": {"output_tokens": 5}}})
    with pytest.raises(ValueError, match="decreased"):
        stream.ingest({"type": "message_delta", "usage": {"output_tokens": 3}})
    result = stream.result(scope=SCOPE, native_id="id", observed_at=NOW)
    assert not result.usage_complete
    assert result.observation.input_tokens is None
    assert result.observation.output_tokens == 5


def test_stream_requires_accepted_output_delta_and_keeps_model_metadata():
    stream = AnthropicStreamUsage()
    stream.ingest(
        {
            "type": "message_start",
            "message": {"usage": {"input_tokens": 2, "output_tokens": 5}},
        }
    )
    stream.ingest({"type": "message_stop"})
    started_usage = stream.result(scope=SCOPE, native_id="id", observed_at=NOW)
    assert not started_usage.usage_complete

    stream = AnthropicStreamUsage()
    stream.ingest(
        {"type": "message_start", "message": {"usage": {"input_tokens": 2, "output_tokens": 1}}}
    )
    stream.ingest({"type": "message_delta", "usage": {"output_tokens": 3}})
    with pytest.raises(ValueError, match="decreased"):
        stream.ingest({"type": "message_delta", "usage": {"output_tokens": 2}})
    stream.ingest({"type": "message_stop"})
    result = stream.result(
        scope=SCOPE,
        native_id="id",
        observed_at=NOW,
        model="claude-test",
        deployment="deployment-a",
    )
    assert not result.usage_complete
    assert result.observation.model == "claude-test"
    assert result.observation.deployment == "deployment-a"
