options = MemoryStoreOptions(user_profile_enabled=True, user_profile_details="Exclude health and financial data")
store = client.memory_stores.create(name=n, options=options)
