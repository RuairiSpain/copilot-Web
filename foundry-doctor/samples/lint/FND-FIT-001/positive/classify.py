prompt = "Classify the ticket. Return one label: billing, tech, other."
resp = client.chat.completions.create(model=deployment, messages=[{"role": "user", "content": prompt}])
