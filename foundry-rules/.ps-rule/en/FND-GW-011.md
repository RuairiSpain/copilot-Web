# FND-GW-011

## SYNOPSIS

Semantic cache without a vector-capable Redis

## DESCRIPTION

An AI API calls llm-semantic-cache-lookup, but its API Management instance has no external cache backed by Azure Managed Redis with the RediSearch module. Semantic caching requires that cache; RediSearch can be enabled only when the Redis is created.

## RECOMMENDATION

Create an Azure Managed Redis instance with the RediSearch module and configure it as the external cache of the API Management instance.

## EXAMPLES

```
Create Microsoft.Cache/redisEnterprise with a database whose modules include RediSearch (only possible at creation), then add Microsoft.ApiManagement/service/caches with resourceId pointing to it.
```

## NOTES

- Severity dev/test/prod: error/error/error (PSRule: Error/Error/Error).
- Catalogue status: verified. Catalogue decision: native.
- Evaluation class: needs-input. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it reads repository files that PSRule does not receive.
- How to feed it: None implemented. Use Foundry Doctor.
- This rule never reports Pass in PSRule.

## LINKS

- [https://learn.microsoft.com/azure/api-management/azure-openai-enable-semantic-caching](https://learn.microsoft.com/azure/api-management/azure-openai-enable-semantic-caching) (last verified 2026-12-20)
- [https://learn.microsoft.com/azure/api-management/llm-semantic-cache-lookup-policy](https://learn.microsoft.com/azure/api-management/llm-semantic-cache-lookup-policy) (last verified 2026-12-20)
- [https://learn.microsoft.com/azure/templates/microsoft.cache/redisenterprise/databases](https://learn.microsoft.com/azure/templates/microsoft.cache/redisenterprise/databases) (last verified 2026-12-20)
- [https://learn.microsoft.com/azure/templates/microsoft.apimanagement/service/caches](https://learn.microsoft.com/azure/templates/microsoft.apimanagement/service/caches) (last verified 2026-12-20)
