"""Rebuild a bounded local source range from its latest recorded revisions."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from .ledger import Snapshot, SnapshotLedger
from .sources import foundry_checkpoint, github_checkpoint, m365_checkpoint
from .sources.foundry_scopes import ScopeResult
from .sources.github_config import GitHubFeedResult
from .sources.m365_checkpoint import M365UserFeedResult

RecoverySource = Literal["foundry", "github", "m365"]
RecoveryResult = ScopeResult | GitHubFeedResult | M365UserFeedResult


@dataclass(frozen=True)
class RecoveredWindow:
    snapshot: Snapshot
    result: RecoveryResult


def read_recovery_range(
    ledger: SnapshotLedger,
    *,
    source: RecoverySource,
    partition_id: str,
    start: datetime,
    end: datetime,
) -> tuple[RecoveredWindow, ...]:
    """Select one revalidated latest revision per exactly covered local window.

    The caller must independently verify completeness, permissions, source event
    deduplication and approval. Recompute the entire selected range rather than
    adding a correction to its earlier revision.
    """
    if source not in ("foundry", "github", "m365"):
        raise ValueError("unsupported recovery source")
    modules = {
        "foundry": foundry_checkpoint,
        "github": github_checkpoint,
        "m365": m365_checkpoint,
    }
    decoder = modules[source]
    recovered = []
    for snapshot, payload in ledger.read_inline_range(source, partition_id, start, end):
        result = decoder._decode_result(payload)
        if decoder._snapshot_for(result, snapshot.artifact_id, snapshot.revision) != snapshot:
            raise ValueError("recovery artifact does not match snapshot metadata")
        recovered.append(RecoveredWindow(snapshot, result))
    return tuple(recovered)
