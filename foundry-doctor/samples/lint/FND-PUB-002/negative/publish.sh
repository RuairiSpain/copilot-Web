az rest --method patch --url "$EP/agents/a/endpoint" --body '{"protocols": ["responses"], "authorization": ["AzureRbac", "Teams"]}'
