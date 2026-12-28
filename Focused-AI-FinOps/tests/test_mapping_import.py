from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from unified_ai_finops.attribution import resolve_cost_center, resolve_verified_entra_caller
from unified_ai_finops.mapping_import import (
    parse_entra_cost_center_proposals,
    parse_github_cost_center_proposals,
)
from unified_ai_finops.models import IdentityRef

HEADER = (
    "tenant_id,identity_kind,subject_id,cost_center,effective_from,effective_to,priority,rule_id\n"
)
ROW = (
    "00000000-0000-0000-0000-000000000001,user,"
    "00000000-0000-0000-0000-000000000002,cc-a,"
    "2026-01-01T00:00:00Z,2027-01-01T00:00:00Z,1,rule-a\n"
)
GITHUB_HEADER = (
    "enterprise,cost_center_id,reporting_center_key,effective_from,effective_to,priority,rule_id\n"
)
GITHUB_ROW = (
    "example,10000000-0000-0000-0000-000000000001,reporting-center,2026-01-01,2027-01-01,1,rule-a\n"
)


def test_imported_proposals_are_not_implicitly_approved():
    proposals = parse_entra_cost_center_proposals(HEADER + ROW)
    assert len(proposals) == 1
    assert not proposals[0].approved
    assert proposals[0].identity.namespace == "entra"
    assert resolve_cost_center(
        [proposals[0].identity], proposals, datetime(2026, 12, 1, tzinfo=UTC)
    ) == (None, "unallocated")


def test_application_proposal_uses_service_principal_object_namespace():
    proposal = parse_entra_cost_center_proposals(HEADER + ROW.replace(",user,", ",application,"))[0]
    assert proposal.identity.namespace == "entra-service-principal-object"
    verified = IdentityRef(
        tenant_id="00000000-0000-0000-0000-000000000001",
        namespace="entra-service-principal-object",
        kind="application",
        subject_id="00000000-0000-0000-0000-000000000002",
    )
    resolved, status = resolve_verified_entra_caller(
        tenant_id=verified.tenant_id,
        caller_object_id=verified.subject_id,
        candidates=[verified],
    )
    assert (resolved, status) == (verified, "resolved")
    assert proposal.identity == verified
    assert not proposal.approved


def test_agent_proposal_requires_an_explicit_agent_object_identity():
    proposal = parse_entra_cost_center_proposals(HEADER + ROW.replace(",user,", ",agent,"))[0]
    assert proposal.identity.namespace == "entra-agent-object"
    verified = IdentityRef(
        tenant_id="00000000-0000-0000-0000-000000000001",
        namespace="entra-agent-object",
        kind="agent",
        subject_id="00000000-0000-0000-0000-000000000002",
    )
    assert resolve_verified_entra_caller(
        tenant_id=verified.tenant_id,
        caller_object_id=verified.subject_id,
        candidates=[verified],
    ) == (verified, "resolved")
    assert proposal.identity == verified
    assert not proposal.approved


def test_caller_resolution_requires_qualified_time_valid_candidate_and_handles_conflicts():
    user = IdentityRef(
        tenant_id="00000000-0000-0000-0000-000000000001",
        namespace="entra",
        kind="user",
        subject_id="00000000-0000-0000-0000-000000000002",
    )
    app = IdentityRef(
        tenant_id=user.tenant_id,
        namespace="entra-service-principal-object",
        kind="application",
        subject_id=user.subject_id,
    )
    other_tenant = user.model_copy(update={"tenant_id": "00000000-0000-0000-0000-000000000003"})
    app_client_id = app.model_copy(update={"namespace": "entra-client-id"})
    assert resolve_verified_entra_caller(
        tenant_id=user.tenant_id,
        caller_object_id=user.subject_id,
        candidates=[other_tenant, app_client_id],
    ) == (None, "unknown")
    assert resolve_verified_entra_caller(
        tenant_id=user.tenant_id, caller_object_id=user.subject_id, candidates=[user, user]
    ) == (user, "resolved")
    assert resolve_verified_entra_caller(
        tenant_id=user.tenant_id, caller_object_id=user.subject_id, candidates=[user, app]
    ) == (None, "ambiguous")
    assert resolve_verified_entra_caller(
        tenant_id=user.tenant_id, caller_object_id=None, candidates=[user]
    ) == (None, "unknown")


@pytest.mark.parametrize(
    "content",
    [
        HEADER,
        HEADER.replace("subject_id", "email") + ROW,
        HEADER + ROW.replace("user,", "group,"),
        HEADER + ROW.replace("00000000-0000-0000-0000-000000000002", "user@example.invalid"),
        HEADER + ROW.replace("2026-01-01T00:00:00Z", "2026-01-01T00:00:00"),
        HEADER + ROW.replace(",1,rule-a", ",-1,rule-a"),
        HEADER + ROW.rstrip() + ",extra\n",
    ],
)
def test_invalid_or_unqualified_mappings_are_rejected(content):
    with pytest.raises(ValueError):
        parse_entra_cost_center_proposals(content)


def test_github_mapping_import_creates_unapproved_qualified_proposal():
    proposal = parse_github_cost_center_proposals(GITHUB_HEADER + GITHUB_ROW)[0]
    assert proposal.enterprise == "example"
    assert proposal.cost_center_id == UUID("10000000-0000-0000-0000-000000000001")
    assert proposal.reporting_center_key == "reporting-center"
    assert proposal.effective_from == date(2026, 1, 1)
    assert proposal.effective_to == date(2027, 1, 1)
    assert proposal.approved is False


@pytest.mark.parametrize(
    "content",
    [
        GITHUB_HEADER,
        GITHUB_HEADER.replace("rule_id", "approved") + GITHUB_ROW,
        GITHUB_HEADER + GITHUB_ROW.replace("example,", "invalid enterprise,"),
        GITHUB_HEADER
        + GITHUB_ROW.replace(
            "10000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000000"
        ),
        GITHUB_HEADER + GITHUB_ROW.replace("2026-01-01", "20260101"),
        GITHUB_HEADER + GITHUB_ROW.replace("2027-01-01", "2026-01-01"),
        GITHUB_HEADER + GITHUB_ROW.replace(",1,rule-a", ",-1,rule-a"),
        GITHUB_HEADER + GITHUB_ROW.rstrip() + ",true\n",
        GITHUB_HEADER + '"unclosed\n',
    ],
)
def test_invalid_github_mapping_proposals_are_rejected(content):
    with pytest.raises(ValueError):
        parse_github_cost_center_proposals(content)


def test_github_mapping_import_has_bounded_rows():
    with pytest.raises(ValueError, match="row limit"):
        parse_github_cost_center_proposals(GITHUB_HEADER + GITHUB_ROW * 10001)
