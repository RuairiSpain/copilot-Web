# FND-NET-014

## SYNOPSIS

Private inbound with public egress

## DESCRIPTION

A resource has a private inbound endpoint but unrestricted public egress. Related: FND-SEC-011.

## RECOMMENDATION

Restrict egress to approved destinations and enforce the policy in production.

## EXAMPLES

```
Update the network configuration.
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
