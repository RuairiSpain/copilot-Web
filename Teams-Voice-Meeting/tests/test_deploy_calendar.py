import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[1] / "infra" / "deploy-calendar.sh"
GRAPH_APP = "00000003-0000-0000-c000-000000000000"
GRAPH_SP = "graph-sp-id"


def graph_service_principal():
    return {
        "id": GRAPH_SP,
        "appRoles": [
            {"id": "role-read", "value": "Calendars.Read", "allowedMemberTypes": ["Application"]},
            {"id": "role-write", "value": "Calendars.ReadWrite", "allowedMemberTypes": ["Application"]},
            {"id": "role-basic", "value": "Calendars.ReadBasic.All", "allowedMemberTypes": ["Application"]},
            {"id": "role-read-delegated", "value": "Calendars.Read", "allowedMemberTypes": ["User"]},
        ],
    }


FAKE_AZ = """\
#!/bin/sh
printf '%s\\n' "$*" >> "$AZ_LOG"
case "$*" in
  "account show --query tenantId -o tsv") echo tenant-1 ;;
  *"app list --filter"*) echo app-1 ;;
  *"Calls.JoinGroupCall.All"*) echo role-call ;;
  *"Calendars.Read"*) echo role-read ;;
  *"sp show --id app-1 --query id"*) echo app-sp-id ;;
  *"sp show --id 00000003-0000-0000-c000-000000000000 -o json"*) printf '%s\\n' "$GRAPH_SP_JSON" ;;
  *"app permission list --id"*) printf '%s\\n' "$APP_PERMISSIONS_JSON" ;;
  *"credential reset"*) echo generated-secret ;;
  *"servicePrincipals/app-sp-id/appRoleAssignments"*)
    if [ "$REST_ERROR" = true ]; then
      echo "Graph unavailable" >&2
      exit 42
    fi
    printf '%s\\n' "$APP_ROLE_ASSIGNMENTS_JSON"
    ;;
esac
exit 0
"""


def deployment(tmp_path, *, permissions="[]", assignments='{"value":[]}',
               service_principal=None, rest_error=False):
    root = tmp_path
    infra = root / "infra"
    infra.mkdir()
    script = infra / "deploy-calendar.sh"
    shutil.copy2(SCRIPT, script)

    fake_bin = root / "bin"
    fake_bin.mkdir()
    az = fake_bin / "az"
    az.write_text(FAKE_AZ)
    az.chmod(0o755)

    venv_python = root / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("#!/bin/sh\nexit 0\n")
    venv_python.chmod(0o755)

    env = os.environ.copy()
    env.update(
        PATH=f"{fake_bin}{os.pathsep}{env['PATH']}",
        AZ_LOG=str(root / "az.log"),
        GRAPH_SP_JSON=json.dumps(service_principal or graph_service_principal()),
        APP_PERMISSIONS_JSON=permissions,
        APP_ROLE_ASSIGNMENTS_JSON=assignments,
        REST_ERROR=str(rest_error).lower(),
    )
    return script, env, root / "az.log"


def run_deployment(tmp_path, *args, **kwargs):
    script, env, log = deployment(tmp_path, **kwargs)
    result = subprocess.run(
        [
            str(script),
            "--agent-mailbox", "agent@example.com",
            "--callback-url", "https://bot.example/api/calling",
            *args,
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    return result, log


@pytest.mark.parametrize(
    ("permissions", "assignments", "detected"),
    [
        (
            json.dumps([{
                "resourceAppId": GRAPH_APP,
                "resourceAccess": [{"id": "role-read", "type": "Role"}],
            }]),
            '{"value":[]}',
            "Calendars.Read",
        ),
        (
            "[]",
            json.dumps({"value": [{
                "appRoleId": "role-write", "resourceId": GRAPH_SP,
            }]}),
            "Calendars.ReadWrite",
        ),
        (
            "[]",
            json.dumps({"value": [{
                "appRoleId": "role-basic", "resourceId": GRAPH_SP,
            }]}),
            "Calendars.ReadBasic.All",
        ),
    ],
)
def test_default_rbac_requires_explicit_migration_for_existing_calendar_permissions(
    tmp_path, permissions, assignments, detected
):
    result, log = run_deployment(
        tmp_path, permissions=permissions, assignments=assignments
    )

    assert result.returncode != 0
    assert detected in result.stderr
    commands = log.read_text()
    assert "app permission delete" not in commands
    assert "app permission add" not in commands


def test_paginated_calendar_grants_fail_closed(tmp_path):
    result, log = run_deployment(
        tmp_path,
        assignments=json.dumps({
            "value": [],
            "@odata.nextLink": "https://graph.microsoft.com/v1.0/next",
        }),
    )

    assert result.returncode != 0
    assert "paginated" in result.stderr
    assert "app permission add" not in log.read_text()


def test_calendar_grant_read_error_fails_closed(tmp_path):
    result, log = run_deployment(tmp_path, rest_error=True)

    assert result.returncode != 0
    assert "Could not inspect existing Entra application grants" in result.stderr
    assert "app permission add" not in log.read_text()


@pytest.mark.parametrize(
    ("permissions", "assignments", "error"),
    [
        ("not-json", '{"value":[]}', "Could not parse requested Entra permissions"),
        ("[]", '{"value":{}}', "Could not parse existing Entra application grants"),
    ],
)
def test_malformed_permission_responses_fail_closed(
    tmp_path, permissions, assignments, error
):
    result, log = run_deployment(
        tmp_path, permissions=permissions, assignments=assignments
    )

    assert result.returncode != 0
    assert error in result.stderr
    assert "app permission add" not in log.read_text()


def test_uninspectable_calendar_role_metadata_fails_closed(tmp_path):
    result, log = run_deployment(
        tmp_path, service_principal={"id": GRAPH_SP, "appRoles": []}
    )

    assert result.returncode != 0
    assert "Could not identify Graph Calendars.* application roles" in result.stderr
    assert "app permission add" not in log.read_text()


def test_calendar_consent_and_grant_flags_are_rejected_before_azure_calls(tmp_path):
    result, log = run_deployment(
        tmp_path, "--entra-calendar-read", "--grant-consent"
    )

    assert result.returncode == 2
    assert "cannot be combined" in result.stderr
    assert not log.exists()


def test_clean_default_deploy_can_grant_consent(tmp_path):
    result, log = run_deployment(tmp_path, "--grant-consent")

    assert result.returncode == 0, result.stderr
    commands = log.read_text()
    add_command = next(
        line for line in commands.splitlines() if "app permission add" in line
    )
    assert "role-call=Role" in add_command
    assert "role-read=Role" not in add_command
    assert "app permission admin-consent" in commands
