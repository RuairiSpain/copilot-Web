user_id = claims["oid"]
client.memory_stores.search_memories(name=s, scope=user_id)
