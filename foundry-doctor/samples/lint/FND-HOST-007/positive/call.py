if err.code == "session_quota_exceeded":
    time.sleep(int(resp.headers.get("Retry-After", 1)))
