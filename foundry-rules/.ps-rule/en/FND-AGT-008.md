# FND-AGT-008

## SYNOPSIS

Skill default version promoted without evaluation

## DESCRIPTION

A skill's default version was promoted without an evaluation record.

## RECOMMENDATION

Evaluate before promoting a skill version.

## EXAMPLES

```
Run evaluations in the promotion step.
```

## NOTES

- Severity dev/test/prod: info/warning/error (PSRule: Information/Warning/Error).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-live. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it needs live Azure reads and is evaluated only by Foundry Doctor.
- This rule never reports Pass in PSRule. Use Foundry Doctor with live access.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
