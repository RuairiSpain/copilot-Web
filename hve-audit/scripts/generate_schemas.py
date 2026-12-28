from __future__ import annotations

import json
from pathlib import Path

from hve_audit.models import EvidenceSnapshot, PolicyDocument


ROOT = Path(__file__).resolve().parents[1]


def write_schema(filename: str, model: type[PolicyDocument] | type[EvidenceSnapshot]) -> None:
    schema = model.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = filename
    schema["description"] = (
        "Generated from the HVE Audit IQ Pydantic contract. "
        "Runtime behavior is enforced by the package."
    )
    target = ROOT / "schemas" / filename
    target.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> None:
    write_schema("policy.schema.json", PolicyDocument)
    write_schema("evidence.schema.json", EvidenceSnapshot)


if __name__ == "__main__":
    main()
