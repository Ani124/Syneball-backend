# Syneball Backend

Flask + Flask-SocketIO backend for Syneball invite-link multiplayer rooms. Room state is stored in memory for local development and in Redis when `REDIS_URL` is configured.

## Requirements

- Python 3.12 recommended
- Redis optional for local development, required for production or shared deployments

## Quick Start

```bash
git clone <repo-url>
cd Syneball-backend
cp .env.example .env
make setup
make run
```

The server runs at:

```text
http://localhost:5000
```

Health check:

```bash
curl http://localhost:5000/health
```

If `make` is not available, run the same steps manually:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

## Environment

Copy `.env.example` to `.env` for local development.

- `PORT`: HTTP port, defaults to `5000`
- `FLASK_DEBUG`: set `1` for local debug mode
- `FRONTEND_ORIGIN`: comma-separated frontend URLs allowed by CORS and Socket.IO
- `REDIS_URL`: Redis connection URL; leave empty locally to use in-memory rooms
- `ROOM_TTL_SECONDS`: room expiry time, defaults to `7200`

## API Smoke Test

Create a room:

```bash
curl -X POST http://localhost:5000/api/rooms
```

Join a room:

```bash
curl -X POST http://localhost:5000/api/rooms/<roomId>/join
```

## Socket.IO Events

Clients authenticate with the returned `roomId`, `player`, and `token`, then use these events:

- `authenticate`
- `choose_team`
- `submit_shot`
- `close_room`

The server broadcasts `room_updated`, `shot_submitted`, and `room_closed`. Public room snapshots never include player tokens.

## Production

Use Redis in production by setting `REDIS_URL`. Without Redis, room state is only stored in the running process and disappears on restart.

Start command:

```bash
gunicorn --worker-class gthread --threads 8 --bind 0.0.0.0:${PORT:-5000} app:app
```

A `Procfile` is included for platforms that detect it.
