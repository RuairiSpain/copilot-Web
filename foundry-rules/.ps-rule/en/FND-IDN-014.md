# FND-IDN-014

## SYNOPSIS

Required data roles missing

## DESCRIPTION

Required data roles are missing: memory store identity, toolbox end users, the impersonation role for x-ms-user-identity, or dashboard readers. Related: FND-IDN-002, FND-RUN-001.

## RECOMMENDATION

Assign the missing roles.

## EXAMPLES

```
Add the role assignments in Bicep.
```

## NOTES

- Severity dev/test/prod: info/info/info (PSRule: Information/Information/Information).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-live. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it needs live Azure reads and is evaluated only by Foundry Doctor.
- This rule never reports Pass in PSRule. Use Foundry Doctor with live access.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
