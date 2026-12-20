url = f"{endpoint}/invocations?agent_session_id={sid}"
requests.post(url, json=body)
