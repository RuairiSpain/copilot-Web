"""A small source system for the Fabric tests, built from the synthetic workbook."""

from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from pwc_kpi_forecasting.config import load_config
from pwc_kpi_forecasting.environment import NotebookSettings, load_environment
from pwc_kpi_forecasting.ingestion import ingest_workbook
from pwc_kpi_forecasting.schema import SOURCE_OBSERVATION_COLUMNS
from pwc_kpi_forecasting.synthetic import generate_synthetic_workbook

ROUNDING = load_config("config/forecasting.yaml").rounding_units()
NOW = datetime(2026, 12, 7, 6, tzinfo=UTC)
CLOSED = pd.Timestamp("2026-11-01")


@cache
def _source():
    with TemporaryDirectory() as folder:
        root = Path(folder)
        generate_synthetic_workbook(
            root / "source.xlsx", profit_centres_per_line=1, customers_per_centre=2
        )
        ingest_workbook(
            root / "source.xlsx",
            root / "out",
            restricted_root=root / "restricted",
            rounding=ROUNDING,
        )
        published = root / "out" / "processed"
        observations = pd.concat(
            pd.read_parquet(published / f"{name}.mltable" / f"{name}.parquet")
            for name in ("train", "validation", "test", "score")
        )
        hierarchy = pd.read_parquet(published / "hierarchy.parquet")
    return (
        observations[list(SOURCE_OBSERVATION_COLUMNS)].reset_index(drop=True),
        hierarchy,
    )


def source():
    observations, hierarchy = _source()
    return observations.copy(), hierarchy.copy()


def restate(observations, hierarchy, leaf, kpi, month, factor):
    """Change one customer and every total above it, as a source system would."""
    parents = hierarchy.set_index("node_id")["parent_node_id"]
    here = observations["kpi"].eq(kpi) & observations["month_start"].eq(month)
    at_leaf = here & observations["node_id"].eq(leaf)
    difference = round(observations.loc[at_leaf, "actual_value"].item() * (factor - 1), 2)
    node = leaf
    while isinstance(node, str) and node:
        observations.loc[here & observations["node_id"].eq(node), "actual_value"] += difference
        node = parents[node]
    return observations


SETTINGS = {
    "PWC_DEV_AZURE_TENANT_ID": "00000000-0000-0000-0000-000000000001",
    "PWC_DEV_AZURE_SUBSCRIPTION_ID": "00000000-0000-0000-0000-000000000002",
    "PWC_DEV_AZURE_RESOURCE_GROUP": "rg-kpi-dev",
    "PWC_DEV_AZURE_WORKSPACE_NAME": "mlw-kpi-dev",
    "PWC_DEV_FABRIC_SOURCE_OBSERVATIONS_TABLE": "erp_actuals",
    "PWC_DEV_FABRIC_SOURCE_HIERARCHY_TABLE": "erp_hierarchy",
    "PWC_DEV_FABRIC_SOURCE_COLUMNS": '{"actual_value": "Amount"}',
    "PWC_DEV_FABRIC_SCORING_COMPONENT_VERSION": "1",
    "PWC_DEV_FABRIC_SCORING_MODEL_VERSION": "7",
}


def notebook_settings():
    """What the notebooks read from the Variable Library after a deployment to Dev."""
    config = load_environment("config/environments/dev.yaml", overrides=SETTINGS)
    return NotebookSettings.from_variables(config.notebook_parameters().__getitem__)
