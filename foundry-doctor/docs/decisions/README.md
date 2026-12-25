# Architecture decision records

All Foundry Doctor ADRs live in this directory as one numbered series (Suite PRD section 0). ADR-014 to ADR-017, the
V1 product addenda (command, naming and config surface; verified compatibility floors; CLI and environment
authentication; release verification), were moved here from `docs/adr/` on 2026-12-20.

| Numbers | Content |
|---|---|
| ADR-001 to ADR-013 | Phase 0 architecture set and Phase 1 engineering decisions |
| ADR-014 to ADR-017 | V1 product addenda (formerly `docs/adr/`) |
| ADR-018 to ADR-029 | Parameter files, review deferral (ADR-019), PSRule deferral and packs (ADR-020), phase deviations and deferrals (ADR-021 to ADR-028), open-ended azd compatibility (ADR-029) |
| ADR-030 onwards | Foundry Doctor Suite: product line (ADR-030), PSRule exporter location (ADR-031) |

Rules:

- Numbers are unique. A new ADR takes the next free number (the highest in use is ADR-031).
- The deferral of the Go principal and security reviews was first numbered ADR-014 by mistake and was renumbered ADR-019.
