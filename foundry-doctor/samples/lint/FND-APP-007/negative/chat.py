messages.append({"role": "user", "content": q})
messages = messages[-20:]
resp = client.chat.completions.create(model=d, messages=messages)
