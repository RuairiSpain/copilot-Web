# FND-GW-009

## SYNOPSIS

Chargeback on streamed calls without an estimate note

## DESCRIPTION

Per-caller chargeback uses gateway token metrics on streamed calls without noting that streamed token counts are estimates.

## RECOMMENDATION

Document that streamed counts are estimates, or reconcile with service usage.

## EXAMPLES

```
Add a note to the chargeback report.
```

## NOTES

- Severity dev/test/prod: info/info/info (PSRule: Information/Information/Information).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-input. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it reads repository files that PSRule does not receive.
- How to feed it: None implemented. Use Foundry Doctor.
- This rule never reports Pass in PSRule.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.
- The catalogue notes contain unverified items; see the catalogue entry notes field.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
