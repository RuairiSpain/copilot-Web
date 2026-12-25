prompt = "Summarise the ticket in two sentences."
resp = client.chat.completions.create(model=deployment, messages=[{"role": "user", "content": prompt}])
