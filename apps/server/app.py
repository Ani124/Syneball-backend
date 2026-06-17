from __future__ import annotations

import copy
import json
import os
import secrets
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
from flask_socketio import SocketIO, emit, join_room
from dotenv import load_dotenv

try:
    import redis
except ImportError:  # pragma: no cover - redis is optional at import time for local checks.
    redis = None


ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")
load_dotenv(Path(__file__).resolve().parent / ".env")
WEB_DIST_DIR = ROOT_DIR / "apps" / "web" / "dist"

ROOM_TTL_SECONDS = int(os.getenv("ROOM_TTL_SECONDS", "7200"))
ROOM_ID_BYTES = 6
TOKEN_BYTES = 24
PLAYERS = {"A", "B"}
STATUSES = {"waiting", "picking", "playing", "finished", "closed"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def make_room_id() -> str:
    return secrets.token_urlsafe(ROOM_ID_BYTES).replace("-", "").replace("_", "")[:8]


def make_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def public_room(room: dict[str, Any] | None) -> dict[str, Any] | None:
    if room is None:
        return None

    snapshot = copy.deepcopy(room)
    snapshot.pop("_expiresFrom", None)
    for player in PLAYERS:
        if snapshot["players"].get(player):
            snapshot["players"][player].pop("token", None)
            snapshot["players"][player].pop("_socketIds", None)
    return snapshot


def error_response(message: str, status: int = 400):
    return jsonify({"error": message}), status


def socket_error(message: str):
    emit("error", {"error": message})


class RoomStore:
    def get(self, room_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def save(self, room: dict[str, Any]) -> None:
        raise NotImplementedError

    @contextmanager
    def locked(self, room_id: str):
        yield

    def cleanup(self) -> None:
        return None


class MemoryRoomStore(RoomStore):
    def __init__(self) -> None:
        self._rooms: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def get(self, room_id: str) -> dict[str, Any] | None:
        with self._lock:
            self.cleanup()
            room = self._rooms.get(room_id)
            return copy.deepcopy(room) if room else None

    def save(self, room: dict[str, Any]) -> None:
        with self._lock:
            self.cleanup()
            room["updatedAt"] = utc_now()
            self._rooms[room["roomId"]] = copy.deepcopy(room)

    @contextmanager
    def locked(self, room_id: str):
        with self._lock:
            self.cleanup()
            yield

    def cleanup(self) -> None:
        now = time.time()
        expired = [
            room_id
            for room_id, room in self._rooms.items()
            if now - float(room.get("_expiresFrom", now)) > ROOM_TTL_SECONDS
        ]
        for room_id in expired:
            self._rooms.pop(room_id, None)


class RedisRoomStore(RoomStore):
    def __init__(self, url: str) -> None:
        if redis is None:
            raise RuntimeError("redis package is not installed")
        self._client = redis.Redis.from_url(url, decode_responses=True)
        self._client.ping()

    def _key(self, room_id: str) -> str:
        return f"syneball:room:{room_id}"

    def get(self, room_id: str) -> dict[str, Any] | None:
        payload = self._client.get(self._key(room_id))
        return json.loads(payload) if payload else None

    def save(self, room: dict[str, Any]) -> None:
        room["updatedAt"] = utc_now()
        self._client.setex(self._key(room["roomId"]), ROOM_TTL_SECONDS, json.dumps(room))

    @contextmanager
    def locked(self, room_id: str):
        lock = self._client.lock(f"syneball:room-lock:{room_id}", timeout=5, blocking_timeout=5)
        acquired = lock.acquire()
        if not acquired:
            raise TimeoutError("Could not acquire room lock")
        try:
            yield
        finally:
            lock.release()


def create_store() -> RoomStore:
    redis_url = os.getenv("REDIS_URL")
    if redis_url:
        return RedisRoomStore(redis_url)
    return MemoryRoomStore()


store = create_store()


def new_room() -> dict[str, Any]:
    now = utc_now()
    room_id = make_room_id()
    while store.get(room_id):
        room_id = make_room_id()

    return {
        "roomId": room_id,
        "status": "waiting",
        "players": {
            "A": {"token": make_token(), "connected": False, "_socketIds": []},
            "B": None,
        },
        "selectedTeams": {"A": None, "B": None},
        "startingTeam": "A",
        "currentTeam": "A",
        "moveIndex": 0,
        "shots": [],
        "closedBy": None,
        "closedAt": None,
        "createdAt": now,
        "updatedAt": now,
        "_expiresFrom": time.time(),
    }


def require_player(room: dict[str, Any], player: Any, token: Any) -> tuple[bool, str]:
    if player not in PLAYERS:
        return False, "Invalid player"
    player_state = room["players"].get(player)
    if not player_state:
        return False, "Player has not joined this room"
    if not token or not secrets.compare_digest(str(player_state["token"]), str(token)):
        return False, "Invalid token"
    return True, ""


def get_request_json() -> dict[str, Any]:
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


def selected_team_for(room: dict[str, Any], player: str) -> str | None:
    return room["selectedTeams"].get(player)


def opponent_for(player: str) -> str:
    return "B" if player == "A" else "A"


def piece_belongs_to_team(piece_id: Any, team_code: str | None) -> bool:
    if not isinstance(piece_id, str) or not piece_id or not team_code:
        return False
    normalized_piece = piece_id.strip().lower()
    normalized_team = team_code.strip().lower()
    if normalized_piece == normalized_team:
        return True
    return normalized_piece.startswith(
        (
            f"{normalized_team}:",
            f"{normalized_team}-",
            f"{normalized_team}_",
            f"{normalized_team}/",
            f"{normalized_team}.",
        )
    )


def validate_shot(shot: Any) -> tuple[bool, str]:
    if not isinstance(shot, dict):
        return False, "shot must be an object"
    if not shot.get("pieceId"):
        return False, "shot.pieceId is required"
    direction = shot.get("dir")
    if not isinstance(direction, dict):
        return False, "shot.dir is required"
    for axis in ("x", "y"):
        if not isinstance(direction.get(axis), (int, float)):
            return False, f"shot.dir.{axis} must be a number"
    power = shot.get("power")
    if not isinstance(power, (int, float)) or power < 0 or power > 1:
        return False, "shot.power must be between 0 and 1"
    return True, ""


def broadcast_room(room: dict[str, Any]) -> None:
    socketio.emit("room_updated", public_room(room), to=room["roomId"])


app = Flask(__name__, static_folder=None)

frontend_origin = os.getenv("FRONTEND_ORIGIN")
allowed_origins = [origin.strip() for origin in frontend_origin.split(",")] if frontend_origin else [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
]

CORS(app, resources={r"/api/*": {"origins": allowed_origins}, r"/health": {"origins": allowed_origins}})
socketio = SocketIO(app, cors_allowed_origins=allowed_origins, async_mode="threading")
authenticated_sockets: dict[str, tuple[str, str]] = {}


@app.get("/health")
def health():
    return jsonify({"ok": True, "storage": "redis" if isinstance(store, RedisRoomStore) else "memory"})


@app.post("/api/rooms")
def create_room():
    room = new_room()
    store.save(room)
    return jsonify(
        {
            "roomId": room["roomId"],
            "player": "A",
            "token": room["players"]["A"]["token"],
            "room": public_room(room),
        }
    ), 201


@app.get("/api/rooms/<room_id>")
def get_room(room_id: str):
    room = store.get(room_id)
    if not room:
        return error_response("Room not found", 404)
    return jsonify({"room": public_room(room)})


@app.post("/api/rooms/<room_id>/join")
def join_existing_room(room_id: str):
    with store.locked(room_id):
        room = store.get(room_id)
        if not room:
            return error_response("Room not found", 404)
        if room["status"] == "closed":
            return error_response("Room is closed", 409)
        if room["players"].get("B"):
            return error_response("Player B already joined", 409)

        room["players"]["B"] = {"token": make_token(), "connected": False, "_socketIds": []}
        if room["status"] == "waiting":
            room["status"] = "picking"
        store.save(room)

    broadcast_room(room)
    return jsonify(
        {
            "roomId": room["roomId"],
            "player": "B",
            "token": room["players"]["B"]["token"],
            "room": public_room(room),
        }
    )


@socketio.on("authenticate")
def on_authenticate(payload):
    payload = payload if isinstance(payload, dict) else {}
    room_id = payload.get("roomId")
    player = payload.get("player")
    token = payload.get("token")

    with store.locked(str(room_id)):
        room = store.get(str(room_id))
        if not room:
            socket_error("Room not found")
            return
        valid, message = require_player(room, player, token)
        if not valid:
            socket_error(message)
            return

        join_room(room["roomId"])
        authenticated_sockets[request.sid] = (room["roomId"], player)
        room["players"][player].setdefault("_socketIds", [])
        if request.sid not in room["players"][player]["_socketIds"]:
            room["players"][player]["_socketIds"].append(request.sid)
        room["players"][player]["connected"] = True
        store.save(room)

    emit("authenticated", {"roomId": room["roomId"], "player": player, "room": public_room(room)})
    broadcast_room(room)


@socketio.on("choose_team")
def on_choose_team(payload):
    payload = payload if isinstance(payload, dict) else {}
    room_id = str(payload.get("roomId"))
    player = payload.get("player")
    team_code = payload.get("teamCode")

    with store.locked(room_id):
        room = store.get(room_id)
        if not room:
            socket_error("Room not found")
            return
        valid, message = require_player(room, player, payload.get("token"))
        if not valid:
            socket_error(message)
            return
        if room["status"] == "closed":
            socket_error("Room is closed")
            return
        if not isinstance(team_code, str) or not team_code.strip():
            socket_error("teamCode is required")
            return

        team_code = team_code.strip()
        opponent_team = selected_team_for(room, opponent_for(player))
        if opponent_team and opponent_team.lower() == team_code.lower():
            socket_error("Opponent already selected that team")
            return

        room["selectedTeams"][player] = team_code
        if room["status"] in {"waiting", "picking"}:
            room["status"] = "picking"
        if room["selectedTeams"]["A"] and room["selectedTeams"]["B"]:
            room["status"] = "playing"
            room["currentTeam"] = room["startingTeam"]
        store.save(room)

    broadcast_room(room)


@socketio.on("submit_shot")
def on_submit_shot(payload):
    payload = payload if isinstance(payload, dict) else {}
    room_id = str(payload.get("roomId"))
    player = payload.get("player")
    move_index = payload.get("moveIndex")
    shot = payload.get("shot")

    with store.locked(room_id):
        room = store.get(room_id)
        if not room:
            socket_error("Room not found")
            return
        valid, message = require_player(room, player, payload.get("token"))
        if not valid:
            socket_error(message)
            return
        if room["status"] != "playing":
            socket_error("Room is not playing")
            return
        if room["currentTeam"] != player:
            socket_error("It is not this player's turn")
            return
        if move_index != room["moveIndex"]:
            socket_error("moveIndex does not match current room state")
            return

        valid, message = validate_shot(shot)
        if not valid:
            socket_error(message)
            return

        team_code = selected_team_for(room, player)
        if not piece_belongs_to_team(shot.get("pieceId"), team_code):
            socket_error("pieceId does not belong to this player's team")
            return

        saved_shot = {
            "moveIndex": room["moveIndex"],
            "player": player,
            "teamCode": team_code,
            "shot": shot,
            "createdAt": utc_now(),
        }
        room["shots"].append(saved_shot)
        room["moveIndex"] += 1
        room["currentTeam"] = opponent_for(player)
        store.save(room)

    socketio.emit("shot_submitted", saved_shot, to=room["roomId"])
    broadcast_room(room)


@socketio.on("close_room")
def on_close_room(payload):
    payload = payload if isinstance(payload, dict) else {}
    room_id = str(payload.get("roomId"))
    player = payload.get("player")

    with store.locked(room_id):
        room = store.get(room_id)
        if not room:
            socket_error("Room not found")
            return

        valid, message = require_player(room, player, payload.get("token"))
        if not valid:
            socket_error(message)
            return

        if room["status"] != "closed":
            room["status"] = "closed"
            room["closedBy"] = player
            room["closedAt"] = utc_now()
            store.save(room)

    socketio.emit("room_closed", public_room(room), to=room["roomId"])
    broadcast_room(room)


@socketio.on("disconnect")
def on_disconnect():
    auth = authenticated_sockets.pop(request.sid, None)
    if not auth:
        return

    room_id, player = auth
    with store.locked(room_id):
        room = store.get(room_id)
        if not room or not room["players"].get(player):
            return
        socket_ids = room["players"][player].setdefault("_socketIds", [])
        if request.sid in socket_ids:
            socket_ids.remove(request.sid)
        room["players"][player]["connected"] = bool(socket_ids)
        store.save(room)

    broadcast_room(room)


def cleanup_loop() -> None:
    while True:
        socketio.sleep(60)
        store.cleanup()


def start_cleanup_task() -> None:
    if isinstance(store, MemoryRoomStore):
        socketio.start_background_task(cleanup_loop)


@app.get("/")
@app.get("/<path:path>")
def serve_frontend(path: str = ""):
    if path.startswith("api/") or path == "health":
        return error_response("Not found", 404)
    if not WEB_DIST_DIR.exists():
        return jsonify({"ok": True, "message": "Syneball backend is running"})

    requested = WEB_DIST_DIR / path
    if path and requested.is_file():
        return send_from_directory(WEB_DIST_DIR, path)
    return send_from_directory(WEB_DIST_DIR, "index.html")


start_cleanup_task()


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "").lower() in {"1", "true", "yes"}
    socketio.run(app, host="0.0.0.0", port=port, debug=debug, allow_unsafe_werkzeug=debug)
