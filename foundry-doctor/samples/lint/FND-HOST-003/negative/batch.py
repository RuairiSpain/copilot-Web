for job in jobs:
    s = client.sessions.create(agent=a)
    run(s, job)
    client.sessions.stop(s.id)
