for attempt in range(5):
    r = call()
    if r.status_code == 429:
        time.sleep(2)
        continue
