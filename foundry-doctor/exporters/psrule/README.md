# PSRule exporter

Generates the PSRule rule set in `foundry-rules/` from the Foundry Doctor catalogue (Suite PRD 10.7, ADR-031).

```
python3 foundry-doctor/exporters/psrule/generate.py   # rewrite foundry-rules/ from rules/catalog
python3 foundry-doctor/exporters/psrule/verify.py     # static consistency checks
```

- Only `product: doctor` rules are exported. A rule's PSRule logic exists only when it is listed in
  `rulespec.py` (`SUBSET`) and `rulelogic.py`; every other Doctor rule becomes a `Foundry.NotEvaluated` placeholder.
- The output is labelled partial: the README in `foundry-rules/` states the evaluated count.
- CI (`.github/workflows/foundry-rules.yml`) regenerates on every catalogue change and fails on drift.
