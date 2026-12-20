# FND-OPS-017

## SYNOPSIS

Protected log tables without a reader role for dashboards

## DESCRIPTION

Log Analytics tables are protected but dashboard viewers have no reader role, so dashboards show nothing.

## RECOMMENDATION

Grant the dashboard group the required reader role.

## EXAMPLES

```
Add a role assignment.
```

## NOTES

- Severity dev/test/prod: info/warning/warning (PSRule: Information/Warning/Warning).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-live. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it needs live Azure reads and is evaluated only by Foundry Doctor.
- This rule never reports Pass in PSRule. Use Foundry Doctor with live access.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
