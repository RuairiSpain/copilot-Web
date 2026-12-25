endpoint = os.environ["PROJECT_ENDPOINT"]
url = f"{endpoint}/agents/a/endpoint/protocols/invocations"
requests.post(url, json=body)
