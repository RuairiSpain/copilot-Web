if err.code == "session_quota_exceeded":
    time.sleep(min(60, 2 ** attempt) + random.random())
