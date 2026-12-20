# FND-MEM-006

## SYNOPSIS

Memory store identity lacks the OpenAI user role

## DESCRIPTION

The memory store's identity lacks the OpenAI user role, so memory writes fail with 401.

## RECOMMENDATION

Assign the role to the memory store identity.

## EXAMPLES

```
Add the role assignment.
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
