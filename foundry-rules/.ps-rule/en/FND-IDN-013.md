# FND-IDN-013

## SYNOPSIS

Toolbox user-token flow without project role for end users

## DESCRIPTION

Toolbox OAuth or user-token flows are configured but end users do not hold the required project role.

## RECOMMENDATION

Grant end users the required role, or use a different flow.

## EXAMPLES

```
Assign the role to the user group.
```

## NOTES

- Severity dev/test/prod: info/info/info (PSRule: Information/Information/Information).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-live. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it needs live Azure reads and is evaluated only by Foundry Doctor.
- This rule never reports Pass in PSRule. Use Foundry Doctor with live access.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.
- The catalogue notes contain unverified items; see the catalogue entry notes field.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
