for job in jobs:
    s = client.sessions.create(agent=a)
    run(s, job)
