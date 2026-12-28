"""Azure ML job definitions, generated so that every reference is pinned and reviewed.

No definition has a ``code`` folder. The code is in the image, so submitting a job needs
only the Azure Resource Manager API and works while the workspace has no public access.
"""

import re
from pathlib import Path

import yaml

from pwc_kpi_forecasting.automl import ASSET_PATTERN
from pwc_kpi_forecasting.config import ForecastConfig
from pwc_kpi_forecasting.pipeline_steps import (
    COMPARISON_MODELS,
    KPIS,
    require_classification,
)

SCHEMA = "https://azuremlschemas.azureedge.net/latest/"
IMAGE_PATTERN = re.compile(r"[a-z0-9]{5,50}\.azurecr\.io/[a-z0-9][a-z0-9/_-]*@sha256:[0-9a-f]{64}")
# Python 3.11, pandas 2.0, azureml-automl-runtime 1.62 (tag 65). Update with a new candidate.
AUTOML_IMAGE = (
    "mcr.microsoft.com/azureml/curated/ai-ml-automl"
    "@sha256:440dc13476b27031cd339b48ac202f0349747f4e581c91c926e4a184357f496e"
)
SCORING_COMPONENT = "kpi_scoring"
MANAGED = {"type": "managed"}


def model_name(classification: str) -> str:
    """The class of training data is part of the name, so it is visible at promotion."""
    return f"kpi-forecast-{classification}"


def _version(value: str) -> str:
    if not ASSET_PATTERN.fullmatch(value) or ".." in value or value.lower() == "latest":
        raise ValueError("Versions must be explicit, safe identifiers")
    return value


def _image(value: str) -> str:
    if not IMAGE_PATTERN.fullmatch(value):
        raise ValueError("The image must be in Azure Container Registry and pinned by digest")
    return value


def _snake(kpi: str) -> str:
    # Also accepts comparison names, for example Revenue-L3 becomes revenue_l3.
    return re.sub(r"(?<!^)(?<!-)(?=[A-Z])", "_", kpi).replace("-", "_").lower()


def _path(datastore: str, *parts: str) -> str:
    return f"azureml://datastores/{datastore}/paths/{'/'.join(parts)}/"


def _folder(path: str | None = None, mode: str = "ro_mount") -> dict:
    return {"type": "uri_folder", "mode": mode} | ({"path": path} if path else {})


def _command(image: str, compute: str, command: list[str], inputs: dict, outputs: dict) -> dict:
    return {
        "type": "command",
        "command": " ".join(command),
        "environment": {"image": image},
        "compute": f"azureml:{compute}",
        "identity": MANAGED,
        "inputs": inputs,
        "outputs": outputs,
    }


def _step(name: str, environment: str) -> list[str]:
    return ["pwc-kpi-forecast", name, "--environment", environment]


def _job(name: str, environment: str, compute: str, **content: object) -> dict:
    return {
        "$schema": f"{SCHEMA}pipelineJob.schema.json",
        "type": "pipeline",
        "display_name": name,
        "experiment_name": f"{name}-{environment}",
        "identity": MANAGED,
        "settings": {"default_compute": f"azureml:{compute}", "continue_on_step_failure": False},
        **content,
    }


def _bind(name: str, direction: str = "inputs") -> str:
    return f"${{{{parent.{direction}.{name}}}}}"


def _result(job: str, output: str) -> str:
    return f"${{{{parent.jobs.{job}.outputs.{output}}}}}"


def build_intake(
    *,
    environment: str,
    image: str,
    classification: str,
    dataset_version: str,
) -> dict:
    """Runs in the evaluator workspace, the only place that may read the workbook."""
    require_classification(classification, environment)
    version = _version(dataset_version)
    command = [*_step("step-intake", environment), "--classification", classification]
    inputs = {}
    if classification == "approved":
        inputs["workbook"] = _folder(_path("intake", version))
        command += ["--workbook", "${{inputs.workbook}}"]
    command += ["--published", "${{outputs.published}}", "--truth", "${{outputs.truth}}"]
    step = _command(
        _image(image),
        "evaluator",
        command,
        {name: _bind(name) for name in inputs},
        {name: _bind(name, "outputs") for name in ("published", "truth")},
    )
    return _job(
        "kpi-intake",
        environment,
        "evaluator",
        inputs=inputs,
        outputs={
            "published": _folder(_path("published", version), "upload"),
            "truth": _folder(_path("truth", version), "upload"),
        },
        jobs={"intake": step},
    )


def _predict(compute: str, inputs: dict, arguments: list[str]) -> dict:
    return _command(
        AUTOML_IMAGE,
        compute,
        [
            "python ${{inputs.prepared}}/automl_predict.py --inputs ${{inputs.prepared}}/inputs",
            "--output ${{outputs.predictions}}",
            *arguments,
        ],
        {"prepared": _result("prepare", "prepared"), **inputs},
        {"predictions": _folder(mode="upload")},
    )


def _automl(name: str, forecasting: ForecastConfig) -> dict:
    limits = forecasting.training
    return {
        "type": "automl",
        "task": "forecasting",
        "compute": "azureml:trainer",
        "identity": MANAGED,
        "training_data": _result("prepare", f"train_{_snake(name)}"),
        "target_column_name": forecasting.target_column,
        "primary_metric": forecasting.primary_metric,
        "n_cross_validations": limits.cv_folds,
        "forecasting": {
            "time_column_name": forecasting.time_column,
            # Not a list: SDK 1.36 turns a list into its text form inside pipelines.
            "time_series_id_column_names": forecasting.series_id_column,
            "forecast_horizon": forecasting.forecast_horizon,
            "frequency": forecasting.frequency,
            "cv_step_size": limits.cv_step_months,
        },
        "limits": {
            "timeout_minutes": limits.timeout_minutes,
            "trial_timeout_minutes": limits.trial_timeout_minutes,
            "max_trials": limits.max_trials,
            "max_concurrent_trials": limits.max_concurrent_trials,
            "enable_early_termination": True,
        },
        "training": {"enable_model_explainability": False},
        "outputs": {"best_model": {"type": "mlflow_model"}},
    }


def _fit(
    names: tuple[str, ...],
    step: str,
    environment: str,
    image: str,
    cutoff: str,
    config: ForecastConfig,
) -> tuple[dict, dict, list[str]]:
    """The jobs from preparation to prediction, the model inputs and their arguments."""
    jobs = {
        "prepare": _command(
            image,
            "trainer",
            [
                *_step(step, environment),
                "--dataset ${{inputs.dataset}} --cutoff",
                cutoff,
                f"--config-fingerprint {config.fingerprint()}",
                "--output ${{outputs.prepared}}",
                *(f"--training {name}=${{{{outputs.train_{_snake(name)}}}}}" for name in names),
            ],
            {"dataset": _bind("dataset")},
            {
                "prepared": _folder(mode="upload"),
                **{
                    f"train_{_snake(name)}": {"type": "mltable", "mode": "upload"} for name in names
                },
            },
        )
    }
    models = {}
    for name in names:
        jobs[f"automl_{_snake(name)}"] = _automl(name, config)
        models[f"model_{_snake(name)}"] = _result(f"automl_{_snake(name)}", "best_model")
    arguments = [f"--model {name}=${{{{inputs.model_{_snake(name)}}}}}" for name in names]
    jobs["predict"] = _predict("trainer", models, arguments)
    return jobs, models, arguments


def build_comparison(
    *,
    environment: str,
    image: str,
    classification: str,
    dataset_version: str,
    cutoff: str,
    version: str,
    forecasting: ForecastConfig,
) -> dict:
    """Fit each additive KPI at four levels and report the strategies; registers nothing."""
    require_classification(classification, environment)
    image, version = _image(image), _version(version)
    jobs, _, _ = _fit(
        COMPARISON_MODELS, "step-prepare-comparison", environment, image, cutoff, forecasting
    )
    jobs["compare"] = _command(
        image,
        "trainer",
        [
            *_step("step-compare", environment),
            "--prepared ${{inputs.prepared}} --predictions ${{inputs.predictions}}",
            "--output ${{outputs.report}}",
        ],
        {
            "prepared": _result("prepare", "prepared"),
            "predictions": _result("predict", "predictions"),
        },
        {"report": _bind("report", "outputs")},
    )
    return _job(
        "kpi-comparison",
        environment,
        "trainer",
        inputs={"dataset": _folder(_path("published", _version(dataset_version)))},
        outputs={"report": _folder(_path("forecasts", "comparisons", version), "upload")},
        jobs=jobs,
    )


def build_training(
    *,
    environment: str,
    image: str,
    classification: str,
    dataset_version: str,
    cutoff: str,
    version: str,
    forecast_origin: str,
    forecasting: ForecastConfig,
    approved_version: str | None = None,
) -> dict:
    """Fit all six KPIs, forecast, apply the gates and register one model bundle.

    The bundle is a named output, so Azure ML registers it only if every step succeeds.
    A cutoff that leaves later actuals gives a candidate; otherwise it is a refit and
    needs ``approved_version``.
    """
    require_classification(classification, environment)
    image, name = _image(image), model_name(classification)
    version = _version(version)
    inputs = {"dataset": _folder(_path("published", _version(dataset_version)))}
    if approved_version:
        inputs["approved"] = {
            "type": "custom_model",
            "path": f"azureml:{name}:{_version(approved_version)}",
            "mode": "ro_mount",
        }
    jobs, models, model_arguments = _fit(
        KPIS, "step-prepare", environment, image, cutoff, forecasting
    )
    finalise = [
        *_step("step-finalise", environment),
        "--prepared ${{inputs.prepared}} --predictions ${{inputs.predictions}}",
        "--output ${{outputs.forecasts}} --bundle-output ${{outputs.bundle}}",
        f"--forecast-origin {forecast_origin} --model-version {name}:{version}",
        f"--config-fingerprint {forecasting.fingerprint()}",
        *model_arguments,
    ]
    finalise_inputs = {
        "prepared": _result("prepare", "prepared"),
        "predictions": _result("predict", "predictions"),
        **models,
    }
    if approved_version:
        finalise.append("--approved ${{inputs.approved}}")
        finalise_inputs["approved"] = _bind("approved")
    jobs["finalise"] = _command(
        image,
        "trainer",
        finalise,
        finalise_inputs,
        {"forecasts": _bind("forecasts", "outputs"), "bundle": _bind("bundle", "outputs")},
    )
    return _job(
        "kpi-training",
        environment,
        "trainer",
        inputs=inputs,
        outputs={
            "forecasts": _folder(_path("forecasts", "training", name, version), "upload"),
            "bundle": {"type": "custom_model", "mode": "upload", "name": name, "version": version},
        },
        jobs=jobs,
    )


def build_scoring_component(*, environment: str, image: str, version: str) -> dict:
    """The component Fabric starts; the caller supplies the snapshot, model and origin."""
    prepare = _command(
        _image(image),
        "scorer",
        [
            *_step("step-prepare", environment),
            "--dataset ${{inputs.dataset}} --bundle ${{inputs.bundle}}",
            "--cutoff ${{inputs.cutoff}} --output ${{outputs.prepared}}",
        ],
        {name: _bind(name) for name in ("dataset", "bundle", "cutoff")},
        {"prepared": _folder(mode="upload")},
    )
    predict = _predict("scorer", {"bundle": _bind("bundle")}, ["--bundle ${{inputs.bundle}}"])
    finalise = _command(
        image,
        "scorer",
        [
            *_step("step-finalise", environment),
            "--prepared ${{inputs.prepared}} --predictions ${{inputs.predictions}}",
            "--output ${{outputs.forecasts}} --archive ${{outputs.archive}}",
            "--forecast-origin ${{inputs.forecast_origin}}",
            "--model-version ${{inputs.model_version}}",
        ],
        {
            "prepared": _result("prepare", "prepared"),
            "predictions": _result("predict", "predictions"),
            **{name: _bind(name) for name in ("forecast_origin", "model_version")},
        },
        {name: _bind(name, "outputs") for name in ("forecasts", "archive")},
    )
    return {
        "$schema": f"{SCHEMA}pipelineComponent.schema.json",
        "type": "pipeline",
        "name": SCORING_COMPONENT,
        "version": _version(version),
        "display_name": "KPI scoring",
        "inputs": {
            "dataset": {"type": "uri_folder"},
            "bundle": {"type": "custom_model"},
            "cutoff": {"type": "string"},
            "forecast_origin": {"type": "string"},
            "model_version": {"type": "string"},
        },
        "outputs": {"forecasts": {"type": "uri_folder"}, "archive": {"type": "uri_folder"}},
        "jobs": {"prepare": prepare, "predict": predict, "finalise": finalise},
    }


def build_holdout(
    *,
    environment: str,
    image: str,
    dataset_version: str,
    classification: str,
    version: str,
) -> dict:
    """Runs in the evaluator workspace against the forecasts of one refitted model."""
    require_classification(classification, environment)
    dataset_version, version = _version(dataset_version), _version(version)
    name = model_name(classification)
    inputs = {
        "forecasts": _folder(_path("forecasts", "training", name, version)),
        "dataset": _folder(_path("published", dataset_version)),
        "truth": _folder(_path("truth", dataset_version)),
    }
    step = _command(
        _image(image),
        "evaluator",
        [
            *_step("step-holdout", environment),
            "--forecasts ${{inputs.forecasts}} --dataset ${{inputs.dataset}}",
            "--truth ${{inputs.truth}} --output ${{outputs.report}}",
        ],
        {key: _bind(key) for key in inputs},
        {"report": _bind("report", "outputs")},
    )
    return _job(
        "kpi-holdout",
        environment,
        "evaluator",
        inputs=inputs,
        outputs={"report": _folder(_path("truth", "reports", name, version), "upload")},
        jobs={"evaluate": step},
    )


def build_release(
    *,
    environment: str,
    image: str,
    direction: str,
    version: str,
    digest: str,
) -> dict:
    """Export a bundle from Stage to the release store, or import it into Prod."""
    if (environment, direction) not in {("stage", "export"), ("prod", "import")}:
        raise ValueError("Releases are exported from Stage and imported into Prod")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("The approved digest must be a SHA-256 value")
    # Only bundles trained on approved data have this name, so synthetic ones cannot leave.
    name, version = model_name("approved"), _version(version)
    asset = {"type": "custom_model"}
    store = _folder(_path("releases", name, version))
    if direction == "export":
        source = {**asset, "path": f"azureml:{name}:{version}", "mode": "ro_mount"}
        target = {**store, "mode": "upload"}
    else:
        source = store
        target = {**asset, "name": name, "version": version, "mode": "upload"}
    step = _command(
        _image(image),
        "trainer",
        [
            *_step("step-release", environment),
            "--source ${{inputs.source}} --output ${{outputs.target}} --digest",
            digest,
        ],
        {"source": _bind("source")},
        {"target": _bind("target", "outputs")},
    )
    return _job(
        f"kpi-release-{direction}",
        environment,
        "trainer",
        inputs={"source": source},
        outputs={"target": target},
        jobs={"release": step},
    )


def write_definition(definition: dict, output: Path) -> None:
    class Dumper(yaml.SafeDumper):
        def ignore_aliases(self, data: object) -> bool:
            return True

    with Path(output).open("x", encoding="utf-8") as handle:
        yaml.dump(definition, handle, Dumper=Dumper, sort_keys=False, width=1000)
