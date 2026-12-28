@app.get("/files/{session_id}/{name}")
def get(session_id, name, user=Depends(auth)):
    if store.owner(session_id) != user.oid:
        raise HTTPException(403)
    return FileResponse(f"/mnt/data/{session_id}/{name}")
