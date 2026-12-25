messages.append({"role": "user", "content": q})
resp = client.chat.completions.create(model=d, messages=messages)
