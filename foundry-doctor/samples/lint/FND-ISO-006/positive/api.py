@app.get("/files/{session_id}/{name}")
def get(session_id, name):
    return FileResponse(f"/mnt/data/{session_id}/{name}")
