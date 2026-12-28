user_id = request.headers["x-user-id"]
client.memory_stores.search_memories(name=s, scope=user_id)
