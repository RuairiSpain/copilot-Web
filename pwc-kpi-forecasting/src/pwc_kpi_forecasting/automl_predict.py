"""Score AutoML forecasting models inside Microsoft's AutoML image.

This file is copied into the job and run on its own: the AutoML runtime pins old pandas
and numpy versions, so it must not import the rest of this package.
"""

import argparse
import re
from importlib import metadata
from pathlib import Path

import pandas as pd

TIME, SERIES, TARGET = "month_start", "node_id", "actual_value"
AUTOML_TARGET = "_automl_target_col"
RUNTIME = "azureml-automl-runtime"


def find_model(root):
    """AutoML may write the MLflow model at the output root or one level below."""
    matches = sorted(Path(root).glob("MLmodel")) or sorted(Path(root).glob("*/MLmodel"))
    if len(matches) != 1:
        raise ValueError(f"Expected one MLflow model, found {len(matches)}")
    return matches[0].parent


def require_matching_runtime(model, installed):
    """A pickled model loaded by another runtime release can fail or forecast wrongly."""
    pinned = set()
    for name in ("conda.yaml", "requirements.txt"):
        if (model / name).exists():
            text = (model / name).read_text(encoding="utf-8")
            pinned |= set(re.findall(rf"{RUNTIME}==(\d+\.\d+)", text))
    current = ".".join(installed.split(".")[:2])
    if pinned and pinned != {current}:
        raise RuntimeError(
            f"Model needs {RUNTIME} {', '.join(sorted(pinned))} but the image has {current}; "
            "update the AutoML image and re-evaluate"
        )


def forecast(model, frame):
    """Rows with a known target are context; rows without one are forecast."""
    frame = frame.sort_values([SERIES, TIME]).reset_index(drop=True)
    future = frame[frame[TARGET].isna()]
    target = frame[TARGET].to_numpy(dtype=float)
    # Series with a gap or a changed start only warn here; the caller applies a fallback.
    _, result = model.forecast(frame.drop(columns=[TARGET]), target, ignore_data_errors=True)
    # Row order is not guaranteed, so match on keys instead of position.
    result = result.reset_index()[[SERIES, TIME, AUTOML_TARGET]]
    result[TIME] = pd.to_datetime(result[TIME])
    result[SERIES] = result[SERIES].astype(str)
    if result.duplicated([SERIES, TIME]).any():
        raise ValueError("AutoML returned duplicate series and months")
    keys = future[[SERIES, TIME]].assign(**{SERIES: future[SERIES].astype(str)})
    merged = keys.merge(result, on=[SERIES, TIME], how="left")
    return merged.rename(columns={AUTOML_TARGET: "forecast"})


def main():
    import mlflow

    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, help="Folder with models/<KPI>")
    parser.add_argument("--model", action="append", default=[], help="KPI=path")
    args = parser.parse_args()
    if bool(args.bundle) == bool(args.model):
        parser.error("Use either --bundle or --model")
    if args.bundle:
        models = {path.name: path for path in (args.bundle / "models").iterdir()}
    else:
        models = dict(item.split("=", 1) for item in args.model)
    installed = metadata.version(RUNTIME)
    args.output.mkdir(parents=True, exist_ok=True)
    for source in sorted(args.inputs.glob("*.parquet")):
        kpi = source.stem
        frame = pd.read_parquet(source)
        # Newer pandas writes microseconds; this image's AutoML expects nanoseconds.
        frame[TIME] = frame[TIME].astype("datetime64[ns]")
        if frame.empty:
            continue
        model = find_model(models[kpi])
        require_matching_runtime(model, installed)
        result = forecast(mlflow.sklearn.load_model(str(model)), frame)
        result.assign(kpi=kpi).to_parquet(args.output / source.name, index=False)
        missing = int(result["forecast"].isna().sum())
        print(f"{kpi}: {len(result)} forecasts, {missing} missing")


if __name__ == "__main__":
    main()
