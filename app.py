"""Compatibility entrypoint using the same routes and worker as run.py."""
from run import app, create_app
from config.settings import HOST, PORT, DEBUG
from modules.scanner.delta_sync import delta_worker

if __name__ == "__main__":
    delta_worker.start()
    app.run(host=HOST, port=PORT, debug=DEBUG, use_reloader=False)
