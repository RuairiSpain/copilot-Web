"""retrieval-lab command line (Suite PRD 10.5)."""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from importlib import resources
from pathlib import Path

import yaml

from . import golden, optimize, run as runmod
from .config import EvalConfig, load_thresholds
from .search import RecordedRetriever, SearchRetriever, service_name, validate_endpoint


def _cfg(path: str) -> EvalConfig:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"{path} not found; run retrieval-lab init")
    return EvalConfig.load(p)


def cmd_init(a) -> int:
    root = Path(a.dir)
    files = {"golden/queries.jsonl": "queries.jsonl", "golden/qrels.jsonl": "qrels.jsonl",
             "golden/thresholds.yaml": "thresholds.yaml", "eval.yaml": "eval.yaml"}
    for dest, tmpl in files.items():
        p = root / dest
        if p.exists() and not a.force:
            print(f"keep {dest} (exists)")
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(resources.files("retrieval_lab.templates").joinpath(tmpl).read_text(encoding="utf-8"), encoding="utf-8")
        print(f"wrote {dest}")
    gi = root / ".gitignore"
    line = ".foundry-doctor/retrieval/debug*\n"
    if not gi.exists() or line.strip() not in gi.read_text(encoding="utf-8"):
        with gi.open("a", encoding="utf-8") as fh:
            fh.write("\n# retrieval-lab debug output contains query text and content\n" + line)
        print("added debug output to .gitignore")
    print("\nLabels: 0 not relevant, 1 marginal, 2 relevant, 3 highly relevant, 4 perfect. Label by document key,\n"
          "not chunk ID, where the index allows. Binary metrics count labels >= 2 as relevant.\nNext: retrieval-lab validate")
    return 0


def _load(cfg: EvalConfig):
    gs, issues = golden.load(Path(cfg.queries), Path(cfg.qrels))
    return gs, issues


def cmd_validate(a) -> int:
    cfg = _cfg(a.config)
    gs, issues = _load(cfg)
    prompts = [p for g in a.prompts for p in Path(".").glob(g)]
    issues += golden.quality(gs, cfg.relevance_threshold, prompts)
    print(f"{len(gs.queries)} queries, {sum(len(v) for v in gs.qrels.values())} labels")
    for i in issues:
        print(i.render())
    return 1 if any(i.severity_hint == "error" for i in issues) else 0


def _retriever(cfg: EvalConfig, index: str | None = None):
    if cfg.recorded:
        return RecordedRetriever(Path(cfg.recorded))
    return SearchRetriever(cfg, index)


def cmd_run(a) -> int:
    cfg = _cfg(a.config)
    gs, issues = _load(cfg)
    if any(i.rule == "FND-RET-002" for i in issues):
        for i in issues:
            print(i.render(), file=sys.stderr)
        return 2
    thresholds = load_thresholds(Path(cfg.thresholds))
    result = runmod.evaluate(gs, _retriever(cfg), cfg, thresholds)
    out = Path(a.out or cfg.results)
    runmod.write(result, out)
    for k, m in result["metrics"].items():
        print(f"@{k}: " + ", ".join(f"{n} {v:.3f}" for n, v in m.items()))
    print(f"wrote {out} (metrics and query IDs only)")
    if a.debug_out:
        dbg = {qid: {"query": gs.queries[qid].query} for qid in gs.queries}
        Path(a.debug_out).write_text(json.dumps(dbg, indent=2), encoding="utf-8")
        print(f"wrote debug file {a.debug_out}: it contains query text; keep it out of git")
    if result["passed"] is False:
        print("below thresholds: " + "; ".join(result["failures"]))
    print(runmod.guidance())
    return 1 if result["passed"] is False else 0


def cmd_compare(a) -> int:
    x = json.loads(Path(a.a).read_text(encoding="utf-8"))
    y = json.loads(Path(a.b).read_text(encoding="utf-8"))
    thresholds = load_thresholds(Path(a.thresholds)) if a.thresholds else {}
    text, ok = runmod.compare(x, y, thresholds)
    print(text)
    return 0 if ok else 1


def cmd_optimize(a) -> int:
    cfg = _cfg(a.config)
    idx = json.loads(Path(a.index_definition).read_text(encoding="utf-8"))
    base = a.base or idx.get("name") or cfg.index
    exps = optimize.plan(idx, base)
    out = Path(a.out)
    if a.plan or not a.run:
        paths = optimize.write_plan(exps, out)
        for e in exps:
            where = "query-time" if e.definition is None else e.definition["name"]
            print(f"- {e.variant} ({where}): {e.change}\n    expected: {e.expected}\n    risk: {e.risk}")
        print(f"\nwrote {len(paths)} variant definitions to {out}. Nothing was created.")
        return 0
    gs, _ = _load(cfg)
    thresholds = load_thresholds(Path(cfg.thresholds))
    if a.apply_to_dev:
        service = service_name(cfg.endpoint)
        dev, why = optimize.is_dev_service(service, a.dev_service or [], a.service_resource_id)
        if not dev:
            print(f"refusing --apply-to-dev: service {service} is not a dev service ({why})", file=sys.stderr)
            return 2
        names = [e.definition["name"] for e in exps if e.definition is not None]
        print(f"About to create {len(names)} indexes in {service} ({why}): {', '.join(names)}.\n"
              "Each index adds storage and indexing cost until deleted.")
        if not a.yes and input("Create them? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Nothing created.")
            return 0
        from azure.identity import DefaultAzureCredential  # noqa: PLC0415  # pragma: no cover
        from azure.search.documents.indexes import SearchIndexClient  # noqa: PLC0415
        from azure.search.documents.indexes.models import SearchIndex  # noqa: PLC0415
        client = SearchIndexClient(validate_endpoint(cfg.endpoint), DefaultAzureCredential())
        for e in exps:
            if e.definition is not None:
                client.create_index(SearchIndex.from_dict(e.definition))
        print("Created. Load documents into each index, then rerun with --run. Clean up with:")
        for n in names:
            print(f"  az rest --method delete --url \"{cfg.endpoint}/indexes/{n}?api-version=2024-07-01\" --resource https://search.azure.com")
    rows = []
    for e in exps:
        if e.definition is None and e.query is None:
            rows.append(f"{e.variant:<26} skipped: no execution path yet")
            continue
        if e.definition is None and cfg.recorded:
            rows.append(f"{e.variant:<26} skipped: recorded rankings cannot vary query-time settings")
            continue
        if e.query and e.query.get("mode") == "hybrid" and not cfg.semantic_configuration:
            rows.append(f"{e.variant:<26} skipped: needs semantic_configuration in eval.yaml")
            continue
        vcfg = dataclasses.replace(cfg, **(e.query or {}))
        name = cfg.index if e.definition is None else e.definition["name"]
        try:
            r = runmod.evaluate(gs, _retriever(vcfg, name), vcfg, thresholds)
        except Exception as exc:  # noqa: BLE001 - an experiment index may not exist yet
            rows.append(f"{e.variant:<26} skipped: {exc.__class__.__name__}")
            continue
        k = str(min(r["k"]))
        m = r["metrics"][k]
        rows.append(f"{e.variant:<26} ndcg@{k} {m['ndcg']:.3f}  recall@{k} {m['recall']:.3f}  passed={r['passed']}")
    print("\n".join(rows))
    return 0


def cmd_stale(a) -> int:
    cfg = _cfg(a.config)
    gs, _ = _load(cfg)
    keys = sorted({k for v in gs.qrels.values() for k in v})
    if a.existing_keys:
        existing = set(Path(a.existing_keys).read_text(encoding="utf-8").split())
    else:  # pragma: no cover - live
        existing = SearchRetriever(cfg).existing_keys(keys)
    missing = [k for k in keys if k not in existing]
    print(f"{len(missing)} of {len(keys)} labelled document keys no longer exist in the index (FND-RET-007)")
    for k in missing[:50]:
        print(f"  {k}")
    return 1 if missing else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="retrieval-lab", description="Measure retrieval quality against a golden set.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init", help="scaffold golden set, thresholds and eval.yaml")
    s.add_argument("--dir", default=".")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_init)
    for name, fn, hlp in (("validate", cmd_validate, "check the golden set (FND-RET-002..004)"),
                          ("run", cmd_run, "query the index (read-only) and compute metrics"),
                          ("stale-labels", cmd_stale, "labelled keys missing from the index (FND-RET-007)")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("--config", default="eval.yaml")
        s.set_defaults(fn=fn)
        if name == "validate":
            s.add_argument("--prompts", nargs="*", default=["**/*.prompty", "prompts/**/*", "agents/**/*.md"])
        if name == "run":
            s.add_argument("--out")
            s.add_argument("--debug-out", help="opt-in file with query text (git-ignored by init)")
        if name == "stale-labels":
            s.add_argument("--existing-keys", help="offline: a file of existing keys, one per line")
    s = sub.add_parser("compare", help="side-by-side deltas of two result files")
    s.add_argument("a")
    s.add_argument("b")
    s.add_argument("--thresholds")
    s.set_defaults(fn=cmd_compare)
    s = sub.add_parser("optimize", help="plan or run index experiments")
    s.add_argument("--config", default="eval.yaml")
    s.add_argument("--index-definition", required=True, help="index definition JSON")
    s.add_argument("--base")
    s.add_argument("--out", default=".foundry-doctor/retrieval/experiments")
    s.add_argument("--plan", action="store_true")
    s.add_argument("--run", action="store_true")
    s.add_argument("--apply-to-dev", action="store_true")
    s.add_argument("--dev-service", action="append", help="dev service name (retrieval.devServices)")
    s.add_argument("--service-resource-id", default="", help="read environment tag with az (read-only)")
    s.add_argument("--yes", action="store_true")
    s.set_defaults(fn=cmd_optimize)
    a = p.parse_args(argv)
    if a.cmd == "optimize" and a.apply_to_dev and not a.run:
        p.error("--apply-to-dev needs --run")
    return a.fn(a)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
