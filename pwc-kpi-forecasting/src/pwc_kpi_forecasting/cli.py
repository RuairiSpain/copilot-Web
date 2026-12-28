"""Command-line entry point."""

import argparse
import json
import os
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path

import pandas as pd

from pwc_kpi_forecasting import pipeline_steps, pipelines
from pwc_kpi_forecasting.automl import (
    build_forecasting_job,
    write_job_specification,
    write_kpi_mltables,
)
from pwc_kpi_forecasting.config import load_config
from pwc_kpi_forecasting.environment import (
    ENVIRONMENTS,
    export_notebook_parameters,
    load_environment,
)
from pwc_kpi_forecasting.hierarchical_forecast import reconcile_customer_forecasts
from pwc_kpi_forecasting.ingestion import ingest_workbook
from pwc_kpi_forecasting.observability import configure_logging
from pwc_kpi_forecasting.pipeline_steps import CLASSIFICATIONS, COMPARISON_MODELS, StepError
from pwc_kpi_forecasting.schema import ALL_KPIS
from pwc_kpi_forecasting.synthetic import generate_synthetic_workbook
from pwc_kpi_forecasting.validation import DataValidationError

# These commands read configuration only, so their messages cannot contain data values.
CONFIG_COMMANDS = {
    "validate-config",
    "validate-environment",
    "export-notebook-parameters",
    "build-automl-job",
    "build-pipeline",
}


def _describe_failure(command: str, error: Exception) -> str:
    """Name the failure without repeating messages that may quote source values."""
    name = type(error).__name__
    if isinstance(error, DataValidationError):
        issues = (
            f"{issue.code} ({issue.count})" for issue in error.issues if issue.severity == "error"
        )
        return f"{name}: {', '.join(issues)}"
    if isinstance(error, StepError):
        return f"{name}: {error}"
    if command in CONFIG_COMMANDS and not isinstance(error, OSError):
        return f"{name}: {error}"
    package = Path(__file__).parent
    frames = [
        frame
        for frame in traceback.extract_tb(error.__traceback__)
        if Path(frame.filename).parent == package
    ]
    location = f" at {Path(frames[-1].filename).stem}.{frames[-1].name}:{frames[-1].lineno}"
    detail = f": {error.strerror}" if isinstance(error, OSError) and error.strerror else ""
    return f"{name}{detail}{location} (use --debug for details; they may contain source data)"


def main(arguments: Sequence[str] | None = None) -> int:
    configure_logging()
    args = _parser().parse_args(arguments)
    try:
        _run(args)
    except Exception as error:
        if args.debug:
            raise
        print(_describe_failure(args.command, error), file=sys.stderr)
        return 1
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pwc-kpi-forecast")
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Show full errors, which may contain source data; do not use in shared logs",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest = subparsers.add_parser("ingest", help="Validate and convert the workbook to Parquet")
    ingest.add_argument("--workbook", type=Path, required=True)
    ingest.add_argument(
        "--data-root", type=Path, required=True, help="New versioned publication root"
    )
    ingest.add_argument(
        "--restricted-root",
        type=Path,
        required=True,
        help="Separate evaluator-only output root; run intake only with a trusted identity",
    )
    ingest.add_argument(
        "--forecasting-config",
        type=Path,
        default=Path("config/forecasting.yaml"),
        help="Supplies the rounding unit of each KPI's source values",
    )

    validate_config = subparsers.add_parser("validate-config", help="Validate forecasting YAML")
    validate_config.add_argument("--config", type=Path, default=Path("config/forecasting.yaml"))

    synthetic = subparsers.add_parser(
        "generate-synthetic",
        help="Generate a synthetic workbook, without overwriting existing files",
    )
    synthetic.add_argument("--output", type=Path, required=True)

    prepare = subparsers.add_parser(
        "prepare-automl-data", help="Create one KPI's training and validation MLTable assets"
    )
    prepare.add_argument("--train", type=Path, required=True)
    prepare.add_argument("--validation", type=Path, required=True)
    prepare.add_argument("--kpi", required=True)
    prepare.add_argument("--level", choices=("L3", "L4"), default="L4")
    prepare.add_argument(
        "--unseen-validation-nodes",
        choices=("error", "exclude"),
        default="error",
        help="Exclude lists new nodes in the output so their fallback is evaluated separately",
    )
    prepare.add_argument("--output", type=Path, required=True)

    job = subparsers.add_parser(
        "build-automl-job", help="Create a standard Azure ML forecasting job YAML"
    )
    job.add_argument("--kpi", required=True)
    job.add_argument("--level", choices=("L3", "L4"), default="L4")
    job.add_argument("--train-name", required=True)
    job.add_argument("--train-version", required=True)
    job.add_argument("--validation-name", required=True)
    job.add_argument("--validation-version", required=True)
    job.add_argument("--compute", required=True)
    job.add_argument("--experiment", required=True)
    job.add_argument("--forecasting-config", type=Path, default=Path("config/forecasting.yaml"))
    job.add_argument("--timeout-minutes", type=int, required=True)
    job.add_argument("--trial-timeout-minutes", type=int, required=True)
    job.add_argument("--max-trials", type=int, required=True)
    job.add_argument("--max-concurrent-trials", type=int, required=True)
    job.add_argument("--output", type=Path, required=True)

    reconcile = subparsers.add_parser(
        "reconcile-forecasts", help="Aggregate complete customer forecasts to four levels"
    )
    reconcile.add_argument("--forecasts", type=Path, required=True)
    reconcile.add_argument("--available-hours", type=Path, required=True)
    reconcile.add_argument("--hierarchy", type=Path, required=True)
    reconcile.add_argument("--utilisation-tolerance", type=float, default=1e-8)
    reconcile.add_argument("--utilisation", choices=("strict", "derive"), default="strict")
    reconcile.add_argument(
        "--negative-revenue", choices=("reject", "zero_weight"), default="reject"
    )
    reconcile.add_argument("--undefined-debtor-days", choices=("reject", "null"), default="reject")
    reconcile.add_argument("--output", type=Path, required=True)

    for name in ("validate-environment", "export-notebook-parameters"):
        environment = subparsers.add_parser(name)
        environment.add_argument("--config", type=Path, required=True)
        environment.add_argument("--for-activation", action="store_true")
        environment.add_argument(
            "--env-file",
            type=Path,
            default=None,
            help="Optional dotenv-style file; process environment overrides file values",
        )

    _add_pipeline_commands(subparsers)
    return parser


def _add_pipeline_commands(subparsers: argparse._SubParsersAction) -> None:
    build = subparsers.add_parser("build-pipeline", help="Write one Azure ML job definition")
    build.add_argument(
        "kind",
        choices=("intake", "compare", "train", "scoring-component", "holdout", "export", "import"),
    )
    build.add_argument("--environment", choices=ENVIRONMENTS, required=True)
    build.add_argument(
        "--image", required=True, help="<registry>.azurecr.io/<name>@sha256:<digest>"
    )
    build.add_argument("--classification", choices=CLASSIFICATIONS)
    build.add_argument("--dataset-version")
    build.add_argument("--version", help="Version of the model or component")
    build.add_argument("--cutoff", help="Last month of actuals used for training")
    build.add_argument("--forecast-origin", help="Timestamp with a timezone")
    build.add_argument("--approved-version", help="Candidate that a refit is based on")
    build.add_argument("--digest", help="Approved bundle digest")
    build.add_argument("--output", type=Path, required=True)

    steps = {}
    for name in (
        "intake",
        "prepare",
        "finalise",
        "prepare-comparison",
        "compare",
        "holdout",
        "release",
    ):
        step = steps[name] = subparsers.add_parser(
            f"step-{name}", help="Runs inside an Azure ML job"
        )
        step.add_argument("--environment", choices=ENVIRONMENTS, required=True)
        step.add_argument(
            "--config-root", type=Path, default=Path(os.environ.get("PWC_CONFIG_ROOT", "config"))
        )
    for name, required, optional in (
        ("intake", ("published", "truth"), ("workbook",)),
        ("prepare", ("dataset", "output"), ("bundle",)),
        (
            "finalise",
            ("prepared", "predictions", "output"),
            ("bundle-output", "approved", "archive"),
        ),
        ("prepare-comparison", ("dataset", "output"), ()),
        ("compare", ("prepared", "predictions", "output"), ()),
        ("holdout", ("forecasts", "dataset", "truth", "output"), ()),
        ("release", ("source", "output"), ()),
    ):
        for option in (*required, *optional):
            steps[name].add_argument(f"--{option}", type=Path, required=option in required)
    steps["intake"].add_argument("--classification", choices=CLASSIFICATIONS, required=True)
    steps["prepare"].add_argument("--cutoff", required=True)
    steps["prepare-comparison"].add_argument("--cutoff", required=True)
    steps["prepare-comparison"].add_argument(
        "--training", action="append", type=_model_path, metavar="KPI-LEVEL=PATH", required=True
    )
    steps["prepare"].add_argument("--training", action="append", type=_kpi_path, metavar="KPI=PATH")
    steps["finalise"].add_argument("--model", action="append", type=_kpi_path, metavar="KPI=PATH")
    for name in ("prepare", "prepare-comparison", "finalise"):
        steps[name].add_argument("--config-fingerprint")
    steps["finalise"].add_argument("--forecast-origin", required=True)
    steps["finalise"].add_argument("--model-version", required=True)
    steps["release"].add_argument("--digest", required=True)


def _kpi_path(value: str) -> tuple[str, Path]:
    kpi, separator, path = value.partition("=")
    if kpi not in ALL_KPIS or not separator or not path:
        raise argparse.ArgumentTypeError("expected KPI=PATH")
    return kpi, Path(path)


def _model_path(value: str) -> tuple[str, Path]:
    name, separator, path = value.partition("=")
    if name not in COMPARISON_MODELS or not separator or not path:
        raise argparse.ArgumentTypeError("expected KPI-LEVEL=PATH")
    return name, Path(path)


def _build_pipeline(args: argparse.Namespace) -> None:
    common = {"environment": args.environment, "image": args.image}
    builders = {
        "intake": (pipelines.build_intake, ("classification", "dataset_version")),
        "compare": (
            pipelines.build_comparison,
            ("classification", "dataset_version", "version", "cutoff"),
        ),
        "train": (
            pipelines.build_training,
            ("classification", "dataset_version", "version", "cutoff", "forecast_origin"),
        ),
        "scoring-component": (pipelines.build_scoring_component, ("version",)),
        "holdout": (pipelines.build_holdout, ("classification", "dataset_version", "version")),
        "export": (pipelines.build_release, ("version", "digest")),
        "import": (pipelines.build_release, ("version", "digest")),
    }
    builder, names = builders[args.kind]
    missing = [name for name in names if not getattr(args, name)]
    if missing:
        raise ValueError(f"{args.kind} also needs: {', '.join(missing)}")
    options = {name: getattr(args, name) for name in names}
    if args.kind in {"train", "compare"}:
        # Validate here, because these values become part of a command line.
        options["cutoff"] = pd.Timestamp(args.cutoff).date().isoformat()
        options["forecasting"] = load_config("config/forecasting.yaml")
    if args.kind == "train":
        options["forecast_origin"] = pd.Timestamp(args.forecast_origin).isoformat()
        options["approved_version"] = args.approved_version
    if args.kind in {"export", "import"}:
        options["direction"] = args.kind
    pipelines.write_definition(builder(**common, **options), args.output)
    print(args.output)


def _require_promotion_enabled(environment) -> None:
    if not (environment.governance.promotion_enabled and environment.workflows.promotion_enabled):
        raise pipeline_steps.StepError("Promotion switches must both be enabled")


def _run_step(args: argparse.Namespace) -> None:
    forecasting = load_config(args.config_root / "forecasting.yaml")
    expected = getattr(args, "config_fingerprint", None)
    if expected is not None and expected != forecasting.fingerprint():
        raise StepError("The job and image use different forecasting configurations")
    environment = load_environment(args.config_root / "environments" / f"{args.environment}.yaml")
    if args.command == "step-intake":
        pipeline_steps.intake(
            workbook=args.workbook,
            published=args.published,
            truth=args.truth,
            classification=args.classification,
            environment=args.environment,
            forecasting=forecasting,
        )
    elif args.command == "step-prepare":
        pipeline_steps.prepare(
            dataset=args.dataset,
            output=args.output,
            training=dict(args.training) if args.training else None,
            bundle=args.bundle,
            cutoff=args.cutoff,
            environment=args.environment,
            forecasting=forecasting,
        )
    elif args.command == "step-prepare-comparison":
        pipeline_steps.prepare_comparison(
            dataset=args.dataset,
            output=args.output,
            training=dict(args.training),
            cutoff=args.cutoff,
            environment=args.environment,
            forecasting=forecasting,
        )
    elif args.command == "step-compare":
        pipeline_steps.compare_strategies(
            prepared=args.prepared,
            predictions=args.predictions,
            output=args.output,
            environment=args.environment,
        )
    elif args.command == "step-finalise":
        pipeline_steps.finalise(
            prepared=args.prepared,
            predictions=args.predictions,
            output=args.output,
            environment=environment,
            forecasting=forecasting,
            origin=args.forecast_origin,
            model_version=args.model_version,
            models=dict(args.model) if args.model else None,
            bundle_output=args.bundle_output,
            approved=args.approved,
            archive=args.archive,
        )
    elif args.command == "step-holdout":
        pipeline_steps.evaluate_holdout(
            forecasts=args.forecasts,
            truth=args.truth,
            dataset=args.dataset,
            output=args.output,
            environment=environment,
        )
    else:
        _require_promotion_enabled(environment)
        pipeline_steps.copy_release(
            source=args.source,
            output=args.output,
            environment=args.environment,
            expected_digest=args.digest,
        )


def _run(args: argparse.Namespace) -> None:
    if args.command == "build-pipeline":
        _build_pipeline(args)
    elif args.command.startswith("step-"):
        _run_step(args)
    elif args.command == "ingest":
        outputs = ingest_workbook(
            args.workbook,
            args.data_root,
            restricted_root=args.restricted_root,
            rounding=load_config(args.forecasting_config).rounding_units(),
        )
        print(json.dumps({key: str(path) for key, path in outputs.items()}, indent=2))
    elif args.command == "validate-config":
        config = load_config(args.config)
        print(f"Configuration valid: {len(config.kpis)} configured KPIs")
    elif args.command == "generate-synthetic":
        print(generate_synthetic_workbook(args.output))
    elif args.command == "prepare-automl-data":
        paths = write_kpi_mltables(
            pd.read_parquet(args.train),
            pd.read_parquet(args.validation),
            args.output,
            kpi=args.kpi,
            level=args.level,
            unseen_validation_nodes=args.unseen_validation_nodes,
        )
        print(json.dumps({key: str(path) for key, path in paths.items()}, indent=2))
    elif args.command == "build-automl-job":
        specification = build_forecasting_job(
            kpi=args.kpi,
            level=args.level,
            train_name=args.train_name,
            train_version=args.train_version,
            validation_name=args.validation_name,
            validation_version=args.validation_version,
            compute_name=args.compute,
            experiment_name=args.experiment,
            forecasting=load_config(args.forecasting_config),
            timeout_minutes=args.timeout_minutes,
            trial_timeout_minutes=args.trial_timeout_minutes,
            max_trials=args.max_trials,
            max_concurrent_trials=args.max_concurrent_trials,
        )
        write_job_specification(specification, args.output)
        print(args.output)
    elif args.command == "reconcile-forecasts":
        result = reconcile_customer_forecasts(
            pd.read_parquet(args.forecasts),
            pd.read_parquet(args.available_hours),
            pd.read_parquet(args.hierarchy),
            tolerance=args.utilisation_tolerance,
            utilisation_policy=args.utilisation,
            negative_revenue_policy=args.negative_revenue,
            undefined_debtor_days_policy=args.undefined_debtor_days,
        )
        with args.output.open("xb") as handle:
            result.to_parquet(handle, index=False)
        print(args.output)
    elif args.command in {"validate-environment", "export-notebook-parameters"}:
        config = load_environment(
            args.config,
            for_activation=args.for_activation,
            env_file=args.env_file,
        )
        if args.command == "export-notebook-parameters":
            print(export_notebook_parameters(config))
        else:
            print(f"Environment configuration valid: {config.environment}")


if __name__ == "__main__":
    raise SystemExit(main())
