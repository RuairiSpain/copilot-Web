"""Publish the Fabric items of one environment, its settings and its database schema.

Run it with the identity of the ``<env>-fabric`` GitHub environment, after ``az login``:

    python fabric/deploy.py --environment dev --wheel dist/<name>.whl
"""

import argparse
import json
import re
import shutil
import tempfile
import time
import urllib.request
from pathlib import Path
from uuid import UUID

from pwc_kpi_forecasting.config import load_config
from pwc_kpi_forecasting.environment import EnvironmentConfig, load_environment
from pwc_kpi_forecasting.operations.store import SQL_AUDIENCE, Store, connect, open_with_retry

PROJECT = Path(__file__).resolve().parents[1]
WORKSPACE = Path(__file__).with_name("workspace")
FABRIC_API = "https://api.fabric.microsoft.com/v1"
FABRIC_AUDIENCE = "https://api.fabric.microsoft.com/.default"
SHELLS = ["Lakehouse", "SQLDatabase"]
ITEMS = ["VariableLibrary", "Environment", "Notebook", "DataPipeline"]
SCHEMAS = "https://developer.microsoft.com/json-schemas/fabric"
MINUTES_PER_DAY = 24 * 60


def variables(config: EnvironmentConfig) -> dict[str, str]:
    rounding = load_config(PROJECT / config.automl.config_path).rounding_units()
    return {**config.notebook_parameters(), "rounding_units": json.dumps(rounding)}


def intervals(config: EnvironmentConfig) -> dict[str, int]:
    """Minutes between two runs. KpiDeadLetters is absent: only people start it."""
    return {
        "KpiWeekly": config.fabric.inference_interval_days * MINUTES_PER_DAY,
        "KpiDelivery": 60,
        "KpiRetention": MINUTES_PER_DAY,
    }


def render(config: EnvironmentConfig, wheel: Path | None, folder: Path) -> None:
    """Write the items of this environment to an empty folder."""
    shutil.copytree(WORKSPACE, folder, dirs_exist_ok=True)
    _write(
        folder / "KpiSettings.VariableLibrary" / "variables.json",
        {
            "$schema": f"{SCHEMAS}/item/variableLibrary/definition/variables/1.0.0/schema.json",
            "variables": [
                {"name": name, "note": "", "type": "String", "value": value}
                for name, value in variables(config).items()
            ],
        },
    )
    for name, minutes in intervals(config).items():
        # A disabled schedule is published too: that is how a running one stops.
        schedule = {
            "enabled": config.fabric.schedule_enabled,
            "jobType": "Execute",
            "configuration": {
                "type": "Cron",
                "startDateTime": "2026-01-05T04:00:00",
                "endDateTime": "2099-12-31T00:00:00",
                "localTimeZoneId": "UTC",
                "interval": minutes,
            },
        }
        _write(
            folder / f"{name}.DataPipeline" / ".schedules",
            {
                "$schema": f"{SCHEMAS}/gitIntegration/schedules/1.0.0/schema.json",
                "schedules": [schedule],
            },
        )
    if config.fabric.notebook_connection_id:
        for path in folder.glob("*.DataPipeline/pipeline-content.json"):
            pipeline = json.loads(path.read_text())
            for activity in pipeline["properties"]["activities"]:
                if activity["type"] == "TridentNotebook":
                    activity["externalReferences"] = {
                        "connection": str(config.fabric.notebook_connection_id)
                    }
            _write(path, pipeline)
    if wheel:
        libraries = folder / "KpiEnvironment.Environment" / "Libraries" / "CustomLibraries"
        libraries.mkdir(parents=True)
        shutil.copy(wheel, libraries)


def _write(path: Path, content: dict) -> None:
    path.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")


def require_deployable(config: EnvironmentConfig) -> None:
    """A schedule needs every approval. Without one, the items may be deployed and tested."""
    if config.fabric.workspace_id is None:
        raise ValueError("fabric.workspace_id is required")
    if config.fabric.schedule_enabled:
        config.require_activation_ready()


def _get(path: str, token: str) -> dict:
    request = urllib.request.Request(
        f"{FABRIC_API}/{path}", headers={"Authorization": f"Bearer {token}"}
    )
    with urllib.request.urlopen(request, timeout=60) as answer:  # noqa: S310
        return json.load(answer)


def find_database(workspace: UUID, token: str) -> tuple[str, str]:
    """The address of the database. Fabric chooses it when it creates the item."""
    for attempt in range(20):
        if attempt:
            time.sleep(15)
        for item in _get(f"workspaces/{workspace}/sqlDatabases", token)["value"]:
            if item["displayName"] == "KpiOperations":
                details = _get(f"workspaces/{workspace}/sqlDatabases/{item['id']}", token)
                properties = details.get("properties") or {}
                if properties.get("serverFqdn") and properties.get("databaseName"):
                    # The name may carry a port, which the driver wants after a comma.
                    server = re.split(r"[,:]", properties["serverFqdn"])[0]
                    return server, properties["databaseName"]
    raise RuntimeError("The SQL database did not become available")


def deploy(config: EnvironmentConfig, wheel: Path, *, portal: tuple[str, UUID] | None) -> None:
    import mssql_python
    from azure.identity import AzureCliCredential
    from fabric_cicd import FabricWorkspace, publish_all_items

    credential = AzureCliCredential()

    def token(scope: str) -> str:
        return credential.get_token(scope).token

    def publish(kinds: list[str]) -> None:
        with tempfile.TemporaryDirectory() as folder:
            render(config, wheel, Path(folder))
            publish_all_items(
                FabricWorkspace(
                    workspace_id=str(config.fabric.workspace_id),
                    repository_directory=folder,
                    item_type_in_scope=kinds,
                    token_credential=credential,
                )
            )

    # First what holds data, because the settings contain the address of the database.
    publish(SHELLS)
    server, database = find_database(config.fabric.workspace_id, token(FABRIC_AUDIENCE))
    if config.fabric.sql_server not in (None, server) or config.fabric.sql_database not in (
        None,
        database,
    ):
        raise ValueError("fabric.sql_server or fabric.sql_database names another database")
    config.fabric.sql_server, config.fabric.sql_database = server, database
    store = Store(
        open_with_retry(
            lambda: connect(server, database, token(SQL_AUDIENCE), driver=mssql_python), time.sleep
        )
    )
    store.apply_schema()
    if config.fabric.app_client_id:
        store.grant_application("kpi-notebooks", config.fabric.app_client_id, "kpi_job")
    if portal:
        store.grant_application(portal[0], portal[1], "kpi_portal")
    # The first kinds stay in scope, so that references to them resolve.
    publish([*SHELLS, *ITEMS])
    print(f"SQL server: {server}\nSQL database: {database}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--environment", required=True, choices=("dev", "stage", "prod"))
    parser.add_argument("--env-file", type=Path, help="A filled copy of .env.<environment>.example")
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--portal-client-id", type=UUID, help="Client ID of the portal identity")
    parser.add_argument("--render", type=Path, help="Only write the items to this new folder")
    arguments = parser.parse_args()
    config = load_environment(
        PROJECT / f"config/environments/{arguments.environment}.yaml", env_file=arguments.env_file
    )
    if arguments.render:
        render(config, arguments.wheel, arguments.render)
        return
    require_deployable(config)
    if arguments.wheel is None:
        parser.error("--wheel is required")
    portal = ("kpi-portal", arguments.portal_client_id) if arguments.portal_client_id else None
    deploy(config, arguments.wheel, portal=portal)


if __name__ == "__main__":
    main()
