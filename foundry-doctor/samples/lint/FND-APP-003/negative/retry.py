for attempt in range(5):
    r = call()
    if r.status_code == 429:
        time.sleep(min(30, 2 ** attempt) + random.random())
        continue
