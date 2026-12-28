# HVE Audit IQ

HVE Audit IQ is a planned GitHub-native, evidence-driven SDLC governance
accelerator. It is an independent Python project in this monorepo; it does not
modify HVE Core or the Copilot Web application.

## Status

This directory currently contains the project scaffold, a proposed policy
schema, and a phased delivery roadmap. Repository provisioning, archival,
merge enforcement, policy evaluation, and integrations are **not implemented**.
The schema documents the proposed configuration contract; it is not yet a
runtime validator.

## Design boundaries

- GitHub-native; no Azure infrastructure requirement.
- One separately governed audit repository per application repository, with
  centrally managed policy defaults and administrator-controlled overrides.
- No immutable-storage requirement and no HVE tracking files retained on an
  application's `main` branch.
- Server-side GitHub checks are the enforcement boundary; local hooks are not.
- Evidence must be sanitized before transfer, and archival failures must be
  visible and recoverable.
- Governance profiles should scale evidence requirements to change risk.

## Project layout

```text
hve-audit/
├── docs/                 # Product roadmap and design documentation
├── schemas/              # Proposed, versioned policy/evidence contracts
├── src/hve_audit/        # Python package
├── tests/                # Standard-library unit tests
└── pyproject.toml        # Project metadata
```

## Run the scaffold

From this directory:

```bash
PYTHONPATH=src python -m hve_audit --help
PYTHONPATH=src python -m hve_audit --version
python -m unittest discover -s tests -v
```

The CLI currently provides help and version information only. Feature commands
will be added as their corresponding roadmap phases are implemented.
The scaffold uses only the Python standard library. Pydantic models, YAML
loading, and installable packaging remain Phase 0 work; no third-party
dependencies have been added yet.

## Roadmap

See [docs/roadmap.md](docs/roadmap.md) for phase goals and acceptance evidence.
See [docs/requirements.md](docs/requirements.md) for the proposed profiles,
integrations, evidence lifecycle, operational safeguards, and reporting scope.
