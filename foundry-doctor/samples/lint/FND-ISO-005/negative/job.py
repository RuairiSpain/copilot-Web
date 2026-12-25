open(os.path.join(SESSION_DIR, "out.csv"), "w").write(data)
shutil.rmtree(SESSION_DIR)
