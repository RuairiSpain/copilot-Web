cred = OnBehalfOfCredential(tid, cid, client_secret=s, user_assertion=t)
r = requests.get("https://graph.microsoft.com/v1.0/me/drive")
