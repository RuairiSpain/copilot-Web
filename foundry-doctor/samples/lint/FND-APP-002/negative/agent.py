rows = data_api.query(token)
resp = client.chat.completions.create(model=d, messages=m)
