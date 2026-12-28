import json
import re
from pathlib import Path


def load_template():
    path = Path(__file__).parents[1] / "infrastructure" / "isolated-storage.azuredeploy.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_storage_template_separates_data_plane_permissions():
    template = load_template()
    variables = template["variables"]
    identities = variables["identities"]
    containers = {(item["account"], item["name"]) for item in variables["containers"]}
    assert len(identities) == len(set(identities))
    assert len(variables["accounts"]) == 3
    assert len(containers) == len(variables["containers"])
    account_pattern = re.compile(
        r"^\[format\('\{0\}([cha])\{1\}', parameters\('namePrefix'\), "
        r"variables\('suffix'\)\)\]$"
    )
    markers = [account_pattern.fullmatch(account) for account in variables["accounts"]]
    assert all(markers)
    assert len({match.group(1) for match in markers if match}) == 3
    assert variables["roles"] == {
        "reader": "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1",
        "contributor": "ba92f5b4-2d11-453d-a403-e96b0029c9fe",
    }

    rights = {identity: {} for identity in identities}
    for grant in variables["grants"]:
        identity = identities[grant["identity"]]
        assert grant["role"] in {"reader", "contributor"}
        assert grant["container"]
        targets = {
            target
            for target in containers
            if target[0] == grant["account"] and target[1] == grant["container"]
        }
        assert targets
        access = {"read"} if grant["role"] == "reader" else {"read", "write", "delete"}
        for target in targets:
            rights[identity].setdefault(target, set()).update(access)

    assert rights == {
        "collector": {},
        "augmenter": {
            (0, "evidence"): {"read"},
            (0, "mappings"): {"read"},
            (0, "candidates"): {"read", "write", "delete"},
        },
        "mapper": {(0, "mappings"): {"read", "write", "delete"}},
        "publisher": {
            (0, "candidates"): {"read"},
            (1, "incoming"): {"read", "write", "delete"},
        },
        "approver": {
            (1, "incoming"): {"read"},
            (2, "approved"): {"read", "write", "delete"},
        },
        "analytics": {(2, "approved"): {"read"}},
    }


def test_storage_template_defaults_to_private_entra_access():
    template = load_template()
    resources = {resource["type"]: resource for resource in template["resources"]}
    assert len(resources) == len(template["resources"]) == 5
    storage = resources["Microsoft.Storage/storageAccounts"]
    assert storage["copy"]["count"] == "[length(variables('accounts'))]"
    properties = storage["properties"]
    assert properties["isHnsEnabled"] is True
    assert properties["allowBlobPublicAccess"] is False
    assert properties["allowSharedKeyAccess"] is False
    assert properties["allowCrossTenantReplication"] is False
    assert properties["publicNetworkAccess"] == "Disabled"
    assert properties["networkAcls"] == {"bypass": "None", "defaultAction": "Deny"}
    assert properties["supportsHttpsTrafficOnly"] is True
    assert properties["minimumTlsVersion"] == "TLS1_2"
    assert (
        resources["Microsoft.Storage/storageAccounts/blobServices/containers"]["properties"][
            "publicAccess"
        ]
        == "None"
    )
    assert (
        resources["Microsoft.Storage/storageAccounts/blobServices/containers"]["copy"]["count"]
        == "[length(variables('containers'))]"
    )
    assert resources["Microsoft.ManagedIdentity/userAssignedIdentities"]["copy"]["count"] == (
        "[length(variables('identities'))]"
    )
    assignment = resources["Microsoft.Authorization/roleAssignments"]
    assert assignment["copy"]["count"] == "[length(variables('grants'))]"
    assert "Microsoft.Storage/storageAccounts/blobServices/containers" in assignment["scope"]
    assert "if(" not in assignment["scope"]
    assert "variables('grants')[copyIndex()].account" in assignment["scope"]
    assert "variables('grants')[copyIndex()].container" in assignment["scope"]
    assert "variables('grants')[copyIndex()].identity" in assignment["properties"]["principalId"]
    assert "variables('grants')[copyIndex()].role" in assignment["properties"]["roleDefinitionId"]
    policy_type = "Microsoft.Storage/storageAccounts/blobServices/containers/immutabilityPolicies"
    policy = resources[policy_type]
    assert "/default/evidence/default" in policy["name"]
    assert policy["properties"] == {
        "immutabilityPeriodSinceCreationInDays": "[parameters('evidenceRetentionDays')]",
        "allowProtectedAppendWrites": False,
    }
    assert any(policy_type in dependency for dependency in assignment["dependsOn"])
    assert template["parameters"]["evidenceRetentionDays"]["minValue"] == 1
    assert template["parameters"]["evidenceRetentionDays"]["maxValue"] == 146000
    assert "defaultValue" not in template["parameters"]["evidenceRetentionDays"]


def test_complete_powerbi_measure_ignores_coverage_and_quantity_filters():
    path = (
        Path(__file__).parents[1]
        / "powerbi"
        / "FocusedAIFinOps.SemanticModel"
        / "definition"
        / "tables"
        / "Usage.tmdl"
    )
    text = path.read_text(encoding="utf-8")
    measure = text.split("measure 'Complete quantity' =", 1)[1].split("\n\t\tformatString:", 1)[0]
    guard = measure.split("VAR InvalidRows =", 1)[1].split("RETURN", 1)[0]
    for column in (
        "coverage_status",
        "precision_status",
        "known_count",
        "missing_count",
        "known_subtotal",
        "complete_quantity",
        "known_quantity_text",
    ):
        assert f"Usage[{column}]" in guard
    assert "ALL (" in guard
