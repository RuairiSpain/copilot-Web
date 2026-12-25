options = MemoryStoreOptions(user_profile_enabled=True)
store = client.memory_stores.create(name=n, options=options)
