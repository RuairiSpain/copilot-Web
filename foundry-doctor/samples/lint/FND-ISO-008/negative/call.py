endpoint = os.environ["PROJECT_ENDPOINT"]
url = f"{endpoint}/agents/a/endpoint/protocols/invocations?agent_session_id={sid}"
requests.post(url, json=body)
