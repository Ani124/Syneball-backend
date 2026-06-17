# Syneball Flask Backend

Lightweight Flask + Flask-SocketIO backend for invite-link multiplayer rooms.

## Setup

```bash
cd apps/server
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Environment

- `PORT`: HTTP port. Defaults to `5000`.
- `FRONTEND_ORIGIN`: comma-separated allowed browser origins. Defaults to local Vite preview/dev origins.
- `REDIS_URL`: enables Redis room storage. Without it, rooms are stored in memory for local development.
- `ROOM_TTL_SECONDS`: room expiry in seconds. Defaults to `7200` (2 hours).
- `FLASK_DEBUG`: set to `1` for local debug mode.

## Local Run

From the project root, this also works with IntelliJ/PyCharm Flask debug configs that use `FLASK_APP=app.py`:

```bash
source venv/bin/activate
flask run
```

For Socket.IO development, prefer running the server module directly:

```bash
cd apps/server
python app.py
```

Health check:

```bash
curl http://localhost:5000/health
```

Create and join a room:

```bash
curl -X POST http://localhost:5000/api/rooms
curl -X POST http://localhost:5000/api/rooms/<roomId>/join
```

## Frontend Connection

The React app should call the HTTP API on this backend and open Socket.IO against the same base URL:

```ts
import { io } from "socket.io-client";

const apiBaseUrl = import.meta.env.VITE_API_URL ?? "";
const socket = io(apiBaseUrl);
```

Use the returned `roomId`, `player`, and `token` to emit:

- `authenticate`
- `choose_team`
- `submit_shot`
- `close_room`

`close_room` marks the room as `closed` and broadcasts both `room_closed` and `room_updated`.

Room snapshots sent to clients never include player tokens.

Piece ownership is validated by convention: submitted `shot.pieceId` must start with the selected `teamCode` followed by `:`, `-`, `_`, `/`, or `.`.

## Deployment Notes

For one-service deployment, build the React app to `apps/web/dist`. This Flask app serves that directory and falls back to `index.html` for non-API routes.

Use Redis in production by setting `REDIS_URL`, so room state survives process restarts and can be shared across workers. Run with one Socket.IO-capable worker unless you also configure a Socket.IO message queue layer.

Example:

```bash
cd apps/server
gunicorn --worker-class gthread --threads 8 --bind 0.0.0.0:${PORT:-5000} app:app
```
