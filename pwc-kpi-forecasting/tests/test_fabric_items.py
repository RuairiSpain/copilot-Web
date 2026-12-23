import base64
import importlib.util
import json
import re
from types import SimpleNamespace
from unittest.mock import create_autospec

import pytest
from operations_data import SETTINGS

from pwc_kpi_forecasting.environment import NotebookSettings, load_environment
from pwc_kpi_forecasting.operations import jobs as jobs_module
from pwc_kpi_forecasting.scoring_client import NAME

_spec = importlib.util.spec_from_file_location("fabric_deploy", "fabric/deploy.py")
deploy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(deploy)

CONNECTION = "00000000-0000-0000-0000-0000000000aa"
WORKSPACE_ID = "00000000-0000-0000-0000-0000000000bb"
REPORT = "KpiReportFailure"


def _config(**changes):
    return load_environment(
        "config/environments/dev.yaml",
        overrides={
            **SETTINGS,
            "PWC_DEV_FABRIC_NOTEBOOK_CONNECTION_ID": CONNECTION,
            "PWC_DEV_FABRIC_WORKSPACE_ID": WORKSPACE_ID,
            **changes,
        },
    )


@pytest.fixture
def items(tmp_path):
    wheel = tmp_path / "kpi.whl"
    wheel.write_bytes(b"wheel")
    folder = tmp_path / "items"
    deploy.render(_config(), wheel, folder)
    return folder


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _identities(folder):
    platforms = [_json(path) for path in folder.glob("*/.platform")]
    return {p["config"]["logicalId"]: p["metadata"]["displayName"] for p in platforms}


def _cells(folder, name):
    notebook = _json(folder / f"{name}.Notebook" / "notebook-content.ipynb")
    return [cell for cell in notebook["cells"] if cell["cell_type"] == "code"], notebook


def test_item_identities_are_unique_and_match_their_folders(items):
    folders = {path.name.rsplit(".", 1)[0] for path in items.iterdir()}
    identities = _identities(items)
    assert len(identities) == len(list(items.iterdir()))
    assert set(identities.values()) == folders


def test_every_notebook_calls_a_job_that_exists(items, monkeypatch):
    for path in items.glob("*.Notebook"):
        name = path.name.removesuffix(".Notebook")
        cells, notebook = _cells(items, name)
        job = create_autospec(jobs_module.Jobs, instance=True)
        monkeypatch.setattr(jobs_module.Jobs, "open", lambda *_, job=job: job)
        left = []
        space = {
            "spark": None,
            "notebookutils": SimpleNamespace(notebook=SimpleNamespace(exit=left.append)),
        }
        for cell in cells:
            assert not cell["outputs"]
            exec("".join(cell["source"]), space)  # noqa: S102
        assert len(job.method_calls) == len(left) == 1, name
        dependencies = notebook["metadata"]["dependencies"]
        identities = _identities(items)
        assert identities[dependencies["lakehouse"]["default_lakehouse"]] == "KpiLakehouse"
        assert identities[dependencies["environment"]["environmentId"]] == "KpiEnvironment"


def test_pipelines_pass_known_parameters_and_report_every_failure(items):
    identities = _identities(items)
    for path in items.glob("*.DataPipeline"):
        properties = _json(path / "pipeline-content.json")["properties"]
        assert properties["concurrency"] == 1
        activities = {activity["name"]: activity for activity in properties["activities"]}
        reported = set()
        for activity in activities.values():
            for dependency in activity["dependsOn"]:
                assert dependency["activity"] in activities
            if activity["type"] != "TridentNotebook":
                continue
            assert activity["externalReferences"] == {"connection": CONNECTION}
            target = identities[activity["typeProperties"]["notebookId"]]
            cells, _ = _cells(items, target)
            accepted = set()
            if "parameters" in cells[0]["metadata"].get("tags", []):
                accepted = set(re.findall(r"^(\w+) = ", "".join(cells[0]["source"]), re.M))
            assert set(activity["typeProperties"]["parameters"]) == accepted
            if target == REPORT:
                reported |= {d["activity"] for d in activity["dependsOn"]}
        if path.name != "KpiDeadLetters.DataPipeline":
            final = {"KpiWeekly": {"Run scoring", "Deliver notifications"}}
            name = path.name.removesuffix(".DataPipeline")
            assert reported >= final.get(name, {next(iter(activities))})
            assert any(activity["type"] == "Fail" for activity in activities.values())


def test_a_run_without_an_id_gets_one_that_the_jobs_accept(items):
    text = (items / "KpiWeekly.DataPipeline" / "pipeline-content.json").read_text()
    assert "'yyyyMMdd-HHmmss'" in text
    assert NAME.fullmatch("20261207-040000")


def test_the_notebooks_can_read_the_published_settings(items):
    content = _json(items / "KpiSettings.VariableLibrary" / "variables.json")
    values = {variable["name"]: variable["value"] for variable in content["variables"]}
    settings = NotebookSettings.from_variables(values.__getitem__)
    assert settings.environment == "dev"
    assert json.loads(values["rounding_units"])["Revenue"] > 0
    assert (items / "KpiEnvironment.Environment/Libraries/CustomLibraries/kpi.whl").exists()


def test_schedules_follow_the_interval_and_start_disabled(items, tmp_path):
    schedule = _json(items / "KpiWeekly.DataPipeline" / ".schedules")["schedules"][0]
    assert not schedule["enabled"]
    assert schedule["configuration"]["interval"] == 7 * 24 * 60
    assert not (items / "KpiDeadLetters.DataPipeline" / ".schedules").exists()

    daily = _config(PWC_DEV_FABRIC_INFERENCE_INTERVAL_DAYS="1")
    deploy.render(daily, None, tmp_path / "daily")
    schedule = _json(tmp_path / "daily" / "KpiWeekly.DataPipeline" / ".schedules")["schedules"][0]
    assert schedule["configuration"]["interval"] == 24 * 60


def test_a_schedule_needs_every_approval():
    deploy.require_deployable(_config())
    with pytest.raises(ValueError, match="readiness"):
        deploy.require_deployable(_config(PWC_DEV_FABRIC_SCHEDULE_ENABLED="true"))
    with pytest.raises(ValueError, match="workspace_id"):
        deploy.require_deployable(load_environment("config/environments/dev.yaml", overrides={}))


def test_the_database_address_is_found_when_fabric_has_created_it(monkeypatch):
    listed = {"value": [{"displayName": "KpiOperations", "id": "1"}]}
    ready = {"properties": {"serverFqdn": "x.database.fabric.microsoft.com,1433"}}
    ready["properties"]["databaseName"] = "KpiOperations-1"
    answers = iter([{"value": []}, listed, {"properties": {}}, listed, ready])
    monkeypatch.setattr(deploy, "_get", lambda *_: next(answers))
    monkeypatch.setattr(deploy.time, "sleep", lambda _: None)
    found = deploy.find_database(WORKSPACE_ID, "token")
    assert found == ("x.database.fabric.microsoft.com", "KpiOperations-1")


def test_the_deployment_library_accepts_the_items(items, monkeypatch):
    """Every file goes through fabric-cicd; only its calls to Fabric are recorded."""
    fabric_cicd = pytest.importorskip("fabric_cicd")
    from azure.core.credentials import AccessToken
    from fabric_cicd._common._fabric_endpoint import FabricEndpoint

    sent = {}

    def invoke(self, method, url, body="{}", **_):
        if method == "POST" and url.endswith("/items"):
            sent[body["displayName"]] = body
            return {"body": {"id": f"guid-{len(sent):04}"}, "header": {}, "status_code": 201}
        published = {
            "properties": {
                "publishDetails": {"state": "Success"},
                "sqlEndpointProperties": {"provisioningStatus": "Success"},
            }
        }
        value = [{"displayName": "KpiEnvironment", **published}] if "environments" in url else []
        return {"body": {"value": value, "capacityId": "c", **published}, "header": {}}

    monkeypatch.setattr(FabricEndpoint, "invoke", invoke)
    credential = SimpleNamespace(get_token=lambda *_, **__: AccessToken("t", 9999999999))
    fabric_cicd.publish_all_items(
        fabric_cicd.FabricWorkspace(
            workspace_id=WORKSPACE_ID,
            repository_directory=str(items),
            item_type_in_scope=[*deploy.SHELLS, *deploy.ITEMS],
            token_credential=credential,
        )
    )
    assert set(sent) == set(_identities(items).values())
    parts = sent["KpiWeekly"]["definition"]["parts"]
    files = {part["path"]: base64.b64decode(part["payload"]).decode() for part in parts}
    pipeline = json.loads(files["pipeline-content.json"])
    first = pipeline["properties"]["activities"][0]["typeProperties"]
    assert first["workspaceId"] == WORKSPACE_ID
    assert first["notebookId"].startswith("guid-")
    assert ".schedules" in files
