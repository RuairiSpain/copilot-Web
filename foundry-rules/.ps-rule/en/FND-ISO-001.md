# FND-ISO-001

## SYNOPSIS

End users can manage every session

## DESCRIPTION

End-user callers hold Foundry User (or equivalent data actions) on the project, so each can list, get, stop and delete every session.

## RECOMMENDATION

Call sessions through a backend that owns user-to-session mapping (FND-HOST-009).

## EXAMPLES

```
Remove the data role from end-user groups.
```

## NOTES

- Severity dev/test/prod: warning/error/error (PSRule: Warning/Error/Error).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-live. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it needs live Azure reads and is evaluated only by Foundry Doctor.
- This rule never reports Pass in PSRule. Use Foundry Doctor with live access.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
