"""Security rules checked on compiled Bicep, and names shared with the generated jobs."""

import json
import os
import re
import shutil
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from pwc_kpi_forecasting import pipelines, scoring_client
from pwc_kpi_forecasting.config import load_config
from pwc_kpi_forecasting.pipelines import AUTOML_IMAGE

BICEP = os.environ.get("BICEP") or shutil.which("bicep")
IMAGE = "crkpidev00000000.azurecr.io/pwc-kpi-steps@sha256:" + "a" * 64
needs_bicep = pytest.mark.skipif(
    BICEP is None and "CI" not in os.environ, reason="Bicep CLI is not installed"
)


def test_reviewed_infrastructure_and_chart_have_distinct_ranges():
    project = Path(__file__).parents[1]
    portal_bicep = (project / "infra/modules/portal.bicep").read_text()
    storage_bicep = (project / "infra/modules/storage.bicep").read_text()
    chart = (project / "src/pwc_kpi_forecasting/portal/static/chart.js").read_text()
    assert "tier: 'PremiumV3'" in portal_bicep
    assert "logAnalyticsDestinationType: 'Dedicated'" in storage_bicep
    assert "if (low === high)" in chart


def test_lake_and_delivery_alerts_have_independent_guards():
    project = Path(__file__).parents[1]
    main = (project / "infra/main.bicep").read_text()
    roles = (project / "infra/modules/roles.bicep").read_text()
    storage = (project / "infra/modules/storage.bicep").read_text()
    assert "role: 'blobDelegator'" in main
    assert "db58b8e5-c6ad-4a2a-8342-4190687cbf4a" in roles
    assert "'blobDelegator'" in storage


def test_delivery_reports_route_to_a_private_queue():
    project = Path(__file__).parents[1]
    notifications = (project / "infra/modules/notifications.bicep").read_text()
    assert "Microsoft.EventGrid/systemTopics@2023-12-15-preview" in notifications
    assert "Microsoft.Communication.EmailDeliveryReportReceived" in notifications
    assert "endpointType: 'StorageQueue'" in notifications
    assert "publicNetworkAccess: 'Disabled'" in notifications
    assert "974c5e8b-45b9-4653-ba55-5f855dd0fb88" in notifications


def test_retention_keeps_accepted_notifications():
    project = Path(__file__).parents[1]
    schema = (project / "src/pwc_kpi_forecasting/operations/schema.sql").read_text()
    delivery = (project / "src/pwc_kpi_forecasting/operations/delivery.py").read_text()
    assert "('delivered', 'submitted', 'suppressed', 'discarded')" in schema
    retention_clause = schema[schema.index("item.state IN") : schema.index("@notifications int")]
    assert "'accepted'" not in retention_clause
    assert "except StoreConflict:" in delivery


@pytest.fixture(scope="module")
def templates():
    compiled = {}
    for name in ("bootstrap", "main", "shared"):
        result = subprocess.run(
            [BICEP, "build", f"infra/{name}.bicep", "--stdout"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert not result.stderr, result.stderr
        compiled[name] = json.loads(result.stdout)
    return compiled


def _resources(template):
    items = template["resources"]
    for item in items.values() if isinstance(items, dict) else items:
        yield item
        properties = item.get("properties")
        nested = properties.get("template") if isinstance(properties, dict) else None
        if nested:
            yield from _resources(nested)


def _of_type(templates, name):
    found = [
        item
        for template in templates.values()
        for item in _resources(template)
        if item["type"] == name and not item.get("existing")
    ]
    assert found
    return found


def _module(template, name):
    return next(
        item
        for item in _resources(template)
        if item["type"] == "Microsoft.Resources/deployments" and item["name"] == name
    )


@needs_bicep
def test_no_service_is_public_or_accepts_shared_keys(templates):
    for item in _of_type(templates, "Microsoft.Storage/storageAccounts"):
        properties = item["properties"]
        assert properties["publicNetworkAccess"] == "Disabled"
        assert properties["allowSharedKeyAccess"] is False
        assert properties["allowBlobPublicAccess"] is False
        assert properties["networkAcls"]["defaultAction"] == "Deny"
        assert properties["networkAcls"]["bypass"] == "None"
    for item in _of_type(templates, "Microsoft.KeyVault/vaults"):
        assert item["properties"]["publicNetworkAccess"] == "Disabled"
        assert item["properties"]["enablePurgeProtection"] is True
        assert item["properties"]["enableRbacAuthorization"] is True
    for item in _of_type(templates, "Microsoft.ContainerRegistry/registries"):
        assert item["properties"]["publicNetworkAccess"] == "Disabled"
        assert item["properties"]["adminUserEnabled"] is False
    for item in _of_type(templates, "Microsoft.MachineLearningServices/workspaces"):
        assert item["properties"]["publicNetworkAccess"] == "Disabled"
        network = item["properties"]["managedNetwork"]
        assert network["isolationMode"] == "AllowOnlyApprovedOutbound"
        assert "'FQDN'" not in network["outboundRules"]
        assert "'ServiceTag'" not in network["outboundRules"]
    for item in _of_type(templates, "Microsoft.MachineLearningServices/workspaces/computes"):
        assert item["properties"]["disableLocalAuth"] is True
        assert item["properties"]["properties"]["enableNodePublicIp"] is False


@needs_bicep
def test_portal_email_and_language_model_are_locked_down(templates):
    (site,) = _of_type(templates, "Microsoft.Web/sites")
    properties = site["properties"]
    assert properties["publicNetworkAccess"] == "Disabled"
    assert properties["httpsOnly"] is True and properties["sshEnabled"] is False
    assert properties["outboundVnetRouting"] == {"allTraffic": True}
    assert "@sha256:" in properties["siteConfig"]["linuxFxVersion"]
    assert properties["siteConfig"]["acrUseManagedIdentityCreds"] is True
    passwords = _of_type(templates, "Microsoft.Web/sites/basicPublishingCredentialsPolicies")
    assert len(passwords) == 2
    assert all(item["properties"]["allow"] is False for item in passwords)
    (sign_in,) = _of_type(templates, "Microsoft.Web/sites/config")
    validation = sign_in["properties"]["globalValidation"]
    assert validation["requireAuthentication"] is True
    assert validation["excludedPaths"] == ["/healthz"]

    (model,) = _of_type(templates, "Microsoft.CognitiveServices/accounts")
    assert model["properties"]["disableLocalAuth"] is True
    assert model["properties"]["publicNetworkAccess"] == "Disabled"
    (email,) = _of_type(templates, "Microsoft.Communication/communicationServices")
    assert email["properties"]["disableLocalAuth"] is True
    (role,) = _of_type(templates, "Microsoft.Authorization/roleDefinitions")
    actions = role["properties"]["permissions"][0]["actions"]
    assert all(re.fullmatch(r"Microsoft\.Communication/\w+/(Read|Write)", item) for item in actions)


@needs_bicep
def test_the_portal_identity_can_only_pull_its_image(templates):
    main = templates["main"]
    names = {
        item["name"]
        for item in _resources(main)
        if item["type"] == "Microsoft.Resources/deployments"
        and "portalIdentity" in _principals(item["properties"].get("parameters", {}))
    }
    assert names == {"registry"}
    grants = json.dumps(_module(main, "registry")["properties"]["parameters"])
    assert re.findall(r"portalIdentity'\)\.principalId\S*\", \"role\": \"(\w+)", grants) == [
        "acrPull"
    ]


@pytest.mark.parametrize("environment", ["dev", "stage", "prod"])
def test_workflow_passes_every_deployment_parameter(environment):
    parameters = Path(f"infra/parameters/{environment}.bicepparam").read_text(encoding="utf-8")
    used = set(re.findall(r"readEnvironmentVariable\('(\w+)'", parameters))
    workflow = Path("../.github/workflows/pwc-kpi-infrastructure.yml").read_text(encoding="utf-8")
    assert used and not {name for name in used if name not in workflow}


def _principals(value):
    return set(re.findall(r"reference\('(\w+)'\)\.principalId", json.dumps(value)))


@needs_bicep
def test_only_the_evaluator_can_reach_the_holdout(templates):
    main = templates["main"]
    storage = _module(main, "evaluator-storage")["properties"]["parameters"]
    assert _principals(storage) == {"evaluator", "evaluatorWorkspaceIdentity"}
    assert "fabricWorkspaceIds" not in storage
    training = _module(main, "workspace")["properties"]["parameters"]
    assert "evaluator" not in json.dumps(training)
    submitters = _module(main, "evaluator-workspace")["properties"]["parameters"]["jobSubmitters"]
    assert _principals(submitters) == {"githubEvaluator"}


@needs_bicep
def test_the_deployer_cannot_grant_administration(templates):
    deployer = next(
        item["properties"]["template"]
        for item in _resources(templates["bootstrap"])
        if item["type"] == "Microsoft.Resources/deployments"
        and "assignable" in item["properties"]["template"].get("variables", {})
    )
    allowed = set(re.findall(r"roles'\)\.(\w+)", json.dumps(deployer["variables"]["assignable"])))
    assert "blobContributor" in allowed
    assert not allowed & {"rbacAdministrator", "managedIdentityOperator"}
    grants = [
        item["properties"]
        for item in _resources(deployer)
        if "rbacAdministrator" in item["properties"].get("roleDefinitionId", "")
    ]
    assert len(grants) == 1
    assert "'write'" in grants[0]["condition"] and "'delete'" in grants[0]["condition"]


@needs_bicep
def test_generated_jobs_use_names_that_the_infrastructure_creates(templates):
    forecasting = load_config("config/forecasting.yaml")
    common = {"environment": "stage", "image": IMAGE, "classification": "approved"}
    operations = [
        pipelines.build_training(
            **common,
            dataset_version="d1",
            cutoff="2025-05-01",
            version="1",
            forecast_origin="2026-12-03T00:00:00+00:00",
            forecasting=forecasting,
        ),
        pipelines.build_comparison(
            **common,
            dataset_version="d1",
            cutoff="2024-05-01",
            version="1",
            forecasting=forecasting,
        ),
        pipelines.build_scoring_component(environment="stage", image=IMAGE, version="1"),
        pipelines.build_release(
            environment="stage", image=IMAGE, direction="export", version="1", digest="b" * 64
        ),
        _scoring_request()["properties"],
    ]
    evaluation = [
        pipelines.build_intake(**common, dataset_version="d1"),
        pipelines.build_holdout(**common, dataset_version="d1", version="1"),
    ]
    for module, jobs in (("workspace", operations), ("evaluator-workspace", evaluation)):
        parameters = json.dumps(_module(templates["main"], module)["properties"]["parameters"])
        used = json.dumps(jobs)
        stores = set(re.findall(r"datastores/([a-z]+)/", used))
        clusters = set(re.findall(r"(?:azureml:|computes/)(trainer|scorer|evaluator)", used))
        assert stores and clusters
        for name in stores | clusters:
            assert re.search(rf"""name['"][:,] ['"]{name}['"]""", parameters), name


def _scoring_request():
    target = scoring_client.ScoringTarget(
        "00000000-0000-0000-0000-000000000001", "rg-kpi-stage", "mlw-kpi-stage", "stage",
        "1", "kpi-forecast-approved", "4",
    )  # fmt: skip
    return scoring_client.build_request(
        target,
        run_id="run-1",
        cutoff=date(2026, 11, 1),
        forecast_origin=datetime(2026, 12, 3, tzinfo=UTC),
    )


def test_generated_images_are_pinned_and_no_job_needs_a_code_upload():
    component = pipelines.build_scoring_component(environment="prod", image=IMAGE, version="1")
    for step in component["jobs"].values():
        assert step["environment"]["image"] in {IMAGE, AUTOML_IMAGE}
        assert "@sha256:" in step["environment"]["image"]
        assert "code" not in step
    component_id = _scoring_request()["properties"]["componentId"]
    assert component_id.endswith(f"/components/{component['name']}/versions/{component['version']}")
    # The inputs of the launcher and of the component must stay the same.
    assert set(_scoring_request()["properties"]["inputs"]) == set(component["inputs"])
    assert set(_scoring_request()["properties"]["outputs"]) == set(component["outputs"])
    with pytest.raises(ValueError, match="pinned by digest"):
        pipelines.build_scoring_component(
            environment="prod", image="crkpi.azurecr.io/pwc-kpi-steps:latest", version="1"
        )
    with pytest.raises(ValueError, match="exported from Stage"):
        pipelines.build_release(
            environment="dev", image=IMAGE, direction="export", version="1", digest="b" * 64
        )
