conn = pyodbc.connect(conn_str)
resp = client.chat.completions.create(model=d, messages=m)
