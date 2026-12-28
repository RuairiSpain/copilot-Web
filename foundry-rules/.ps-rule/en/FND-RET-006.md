# FND-RET-006

## SYNOPSIS

Retrieval Lab result below thresholds

## DESCRIPTION

The latest Retrieval Lab result file is below the thresholds in the thresholds file.

## RECOMMENDATION

Fix retrieval quality, or update the thresholds with a recorded reason.

## EXAMPLES

```
retrieval-lab run --config eval.yaml
```

## NOTES

- Severity dev/test/prod: warning/error/error (PSRule: Warning/Error/Error).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-input. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it reads repository files that PSRule does not receive.
- How to feed it: None implemented. Use Foundry Doctor.
- This rule never reports Pass in PSRule.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
