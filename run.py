from app import create_app

app = create_app()

if app.config.get("REMOTE_MODE") and "postgres_pool" in app.extensions:
    pool_lock = app.extensions["postgres_pool_lock"]
    pool = app.extensions["postgres_pool"]
    with pool_lock:
        if pool.closed:
            pool.open(wait=False)

if __name__ == "__main__":
    if app.config["REMOTE_MODE"]:
        try:
            from waitress import serve
        except ImportError:
            app.run(debug=False, port=5000, threaded=True)
        else:
            print("Menjalankan SiRaJa-RME dengan Waitress di http://127.0.0.1:5000")
            serve(app, host="127.0.0.1", port=5000, threads=8)
    else:
        app.run(debug=True, port=5000, threaded=True)
