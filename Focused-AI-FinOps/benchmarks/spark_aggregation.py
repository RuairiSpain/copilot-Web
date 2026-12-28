"""Synthetic, local-only Spark aggregation measurement; not an ingestion SLA."""

import argparse
import json
import time
from datetime import date
from decimal import Decimal

from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from unified_ai_finops.fabric_delta import aggregate_curated_usage


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, nargs="+", default=[100_000, 1_000_000])
    args = parser.parse_args()
    if any(count < 1 for count in args.rows):
        parser.error("row counts must be positive")

    spark = (
        SparkSession.builder.master("local[1]")
        .appName("synthetic-finops-aggregation")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.shuffle.partitions", "2")
        .getOrCreate()
    )
    try:
        for count in args.rows:
            frame = spark.range(count).select(
                F.when(F.col("id") % 2 == 0, "synthetic-tenant-a")
                .otherwise("synthetic-tenant-b")
                .alias("tenant_key"),
                F.lit("synthetic-resource").alias("resource_key"),
                F.lit(None).cast("string").alias("subscription_key"),
                F.lit(None).cast("string").alias("resource_group_key"),
                F.lit(None).cast("string").alias("project_key"),
                F.lit("unknown").alias("owner_kind"),
                F.lit(None).cast("string").alias("owner_key"),
                F.lit(None).cast("string").alias("cost_center_key"),
                F.lit("unallocated").alias("allocation_status"),
                F.when(F.col("id") % 2 == 0, "foundry").otherwise("otel").alias("source"),
                F.when(F.col("id") % 2 == 0, "foundry-series")
                .otherwise("otel-series")
                .alias("series_key"),
                F.lit("request").alias("grain"),
                F.lit(date(2026, 12, 1)).alias("usage_date"),
                F.lit("usage").alias("measure_kind"),
                F.lit("input").alias("measure"),
                F.lit("token").alias("unit"),
                F.lit(None).cast("string").alias("currency"),
                F.lit(None).cast("string").alias("rate_snapshot_key"),
                F.lit(None).cast("string").alias("pricing_method"),
                F.lit(1).cast("decimal(38,12)").alias("quantity"),
            )
            start = time.perf_counter()
            grouped = aggregate_curated_usage(frame).collect()
            elapsed = time.perf_counter() - start
            if sum(row.known_quantity for row in grouped) != Decimal(count):
                raise RuntimeError("aggregate did not preserve the synthetic token total")
            if sum(row.known_count for row in grouped) != count:
                raise RuntimeError("aggregate did not preserve the synthetic row count")
            print(
                json.dumps(
                    {
                        "input_rows": count,
                        "output_groups": len(grouped),
                        "elapsed_seconds": round(elapsed, 3),
                        "scope": "local synthetic Spark aggregation only; no ingestion or Delta",
                    },
                    sort_keys=True,
                )
            )
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
