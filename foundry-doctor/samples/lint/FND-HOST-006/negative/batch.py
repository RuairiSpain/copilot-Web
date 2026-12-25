s = client.sessions.create(agent=a)
for item in items:
    run(s, item)
