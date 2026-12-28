resp = client.chat.completions.create(model=os.environ["MODEL_DEPLOYMENT"], messages=msgs)
