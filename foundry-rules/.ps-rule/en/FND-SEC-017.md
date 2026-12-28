# FND-SEC-017

## SYNOPSIS

Key Vault secrets or certificates expiring soon

## DESCRIPTION

A Key Vault secret or certificate used by the project expires within 30 days.

## RECOMMENDATION

Rotate before expiry and automate rotation.

## EXAMPLES

```
Set a rotation policy.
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
