from __future__ import annotations

import importlib.util
import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
SERVER_APP_PATH = ROOT_DIR / "apps" / "server" / "app.py"

spec = importlib.util.spec_from_file_location("syneball_server_app", SERVER_APP_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load server app from {SERVER_APP_PATH}")

server_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server_module)

app = server_module.app
socketio = server_module.socketio
application = app


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "").lower() in {"1", "true", "yes"}
    socketio.run(app, host="0.0.0.0", port=port, debug=debug, allow_unsafe_werkzeug=debug)
