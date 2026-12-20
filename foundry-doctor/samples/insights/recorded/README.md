# Recorded Insights results

Aggregated query results (no user identifiers except hashes, no content) used by the Insights tests and for offline demos:

```
foundry-doctor insights check --recorded samples/insights/recorded/unhealthy --idle-timeout 60 --vcpu 1 --memory-gib 2
foundry-doctor insights report --audience manager --recorded samples/insights/recorded/unhealthy
```

`unhealthy` triggers every telemetry rule that Insights evaluates; `healthy` triggers none.
