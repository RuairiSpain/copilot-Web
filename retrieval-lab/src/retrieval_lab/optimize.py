"""optimize --plan / --run / --apply-to-dev (RL-05, RL-06).

Planning reads an index definition (a committed JSON file, or with --live the
service's index definition: metadata only, L2) and writes one variant definition
per experiment. Index property names follow the Azure AI Search REST API
(2024-07-01 and later) and are marked [VERIFY] in the plan: confirm them against
your API version before --apply-to-dev.

--apply-to-dev creates indexes named exp-<base>-<variant>, only in a service tagged
environment=dev or listed in retrieval.devServices, only after confirmation.
"""
from __future__ import annotations

import copy
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Experiment:
    variant: str
    change: str
    expected: str
    risk: str
    definition: dict | None  # None = query-time experiment (no new index)
    # Query-time settings applied to the eval config (mode, semantic_configuration).
    # A query-time experiment with no settings has no execution path yet.
    query: dict | None = None


def _vector_fields(idx: dict) -> list[dict]:
    return [f for f in idx.get("fields", []) if str(f.get("type", "")).startswith("Collection(Edm.Single") or f.get("dimensions")]


def plan(idx: dict, base: str) -> list[Experiment]:
    out: list[Experiment] = []
    vfs = _vector_fields(idx)
    vs = idx.get("vectorSearch") or {}
    compressions = vs.get("compressions") or []
    kinds = {c.get("kind") for c in compressions}
    out.append(Experiment("hybrid-semantic", "query-time: hybrid (text + vector) with the semantic ranker",
                          "usually higher precision and NDCG than vector-only", "semantic ranker cost per query; adopt vector-only only with no metric loss beyond thresholds", None,
                          {"mode": "hybrid"}))
    out.append(Experiment("vector-only", "query-time: vector queries only, no semantic ranker",
                          "lower latency and cost", "recall and precision may drop; compare with retrieval-lab compare", None,
                          {"mode": "vector", "semantic_configuration": ""}))
    if vfs and "scalarQuantization" not in kinds:
        d = copy.deepcopy(idx)
        d.setdefault("vectorSearch", {}).setdefault("compressions", []).append({"name": "sq", "kind": "scalarQuantization", "rerankWithOriginalVectors": True})
        _profile_compression(d, "sq")
        out.append(Experiment("scalar-quantization", "add scalarQuantization compression [VERIFY property names]", "about 4x smaller vector index", "small recall loss; rescoring mitigates", d))
    big = [f for f in vfs if int(f.get("dimensions") or 0) >= 1024]
    if big and "binaryQuantization" not in kinds:
        d = copy.deepcopy(idx)
        d.setdefault("vectorSearch", {}).setdefault("compressions", []).append({"name": "bq", "kind": "binaryQuantization", "rerankWithOriginalVectors": True})
        _profile_compression(d, "bq")
        out.append(Experiment("binary-quantization", "add binaryQuantization on fields with 1,024+ dimensions [VERIFY]", "about 28x smaller vector index", "recall loss on small dimensions (FND-IQ-014); keep rescoring on", d))
    for f in vfs:
        dims = int(f.get("dimensions") or 0)
        if dims > 1024:
            d = copy.deepcopy(idx)
            for g in d["fields"]:
                if g.get("name") == f.get("name"):
                    g["dimensions"] = dims // 2
            out.append(Experiment(f"mrl-{dims // 2}", f"truncate {f.get('name')} to {dims // 2} dimensions (text-embedding-3 MRL) [VERIFY]",
                                  "half the vector storage", "needs re-embedding with the dimensions parameter; recall may drop", d))
            break
    if any(f.get("type") == "Collection(Edm.Single)" for f in vfs):
        d = copy.deepcopy(idx)
        for g in d["fields"]:
            if g.get("type") == "Collection(Edm.Single)":
                g["type"] = "Collection(Edm.Half)"
        out.append(Experiment("half-precision", "Collection(Edm.Half) for vector fields", "half the vector storage", "tiny precision loss", d))
    if any(f.get("retrievable", True) for f in vfs):
        d = copy.deepcopy(idx)
        for g in d["fields"]:
            if g in vfs or g.get("name") in {v.get("name") for v in vfs}:
                g["retrievable"] = False
        out.append(Experiment("vectors-not-retrievable", "retrievable: false on vector fields", "smaller responses and storage", "breaks clients that read vectors back", d))
    for alg in vs.get("algorithms") or []:
        if alg.get("kind") == "hnsw":
            d = copy.deepcopy(idx)
            for a in d["vectorSearch"]["algorithms"]:
                if a.get("name") == alg.get("name"):
                    a.setdefault("hnswParameters", {}).update({"m": 8, "efConstruction": 400, "efSearch": 500})
            out.append(Experiment("hnsw-tuned", "HNSW m=8, efConstruction=400, efSearch=500 [VERIFY ranges]", "higher recall at some latency cost", "index build time and query latency rise", d))
            break
    out.append(Experiment("kb-reasoning-low", "query-time: knowledge base retrieval reasoning effort low vs medium [VERIFY]", "lower latency and cost", "fewer sources routed", None))
    out.append(Experiment("kb-multi-source", "query-time: one knowledge base over several sources vs direct index queries", "simpler app code, merged results", "agentic retrieval cost per query", None))
    for e in out:
        if e.definition is not None:
            e.definition["name"] = exp_name(base, e.variant)
    return out


def _profile_compression(d: dict, name: str) -> None:
    for p in (d.get("vectorSearch") or {}).get("profiles") or []:
        p["compression"] = name


def exp_name(base: str, variant: str) -> str:
    n = re.sub(r"[^a-z0-9-]", "-", f"exp-{base}-{variant}".lower())
    return n[:128].strip("-")


def write_plan(exps: list[Experiment], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for e in exps:
        if e.definition is not None:
            p = out_dir / f"{e.definition['name']}.json"
            p.write_text(json.dumps(e.definition, indent=2) + "\n", encoding="utf-8")
            paths.append(p)
    return paths


def is_dev_service(service: str, dev_services: list[str], resource_id: str = "", run=subprocess.run) -> tuple[bool, str]:
    """True when the service is listed in retrieval.devServices, or when its ARM
    tags (read with az, read-only) carry environment=dev. The resource ID must name
    the same service as the endpoint, so another service's tags cannot vouch for it."""
    if service.lower() in {d.lower() for d in dev_services}:
        return True, "listed in retrieval.devServices"
    if not resource_id:
        return False, "not in retrieval.devServices and no --service-resource-id to read tags from"
    m = re.fullmatch(r"/subscriptions/[^/]+/resourceGroups/[^/]+/providers/Microsoft\.Search/searchServices/([A-Za-z0-9-]+)", resource_id, re.I)
    if not m:
        return False, "invalid --service-resource-id"
    if m.group(1).lower() != service.lower():
        return False, f"--service-resource-id names service {m.group(1)}, not {service}"
    proc = run(["az", "resource", "show", "--ids", resource_id, "--query", "tags", "-o", "json"], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return False, "could not read service tags with az"
    tags = json.loads(proc.stdout or "{}") or {}
    env = {str(k).lower(): str(v).lower() for k, v in tags.items()}.get("environment")
    return env == "dev", f"tag environment={env}"
