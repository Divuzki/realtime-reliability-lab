"""Synthetic voice event reliability service. No actual audio or AI calls."""
import json
import logging
import os
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

log = logging.getLogger("uvicorn.error")


class Event(BaseModel):
    event_id: UUID
    sequence: int = Field(ge=1, le=2**31-1)
    position_ms: int = Field(ge=0, le=2**31-1)


def make_app(db_path: str) -> FastAPI:
    @contextmanager
    def connect():
        db = sqlite3.connect(db_path, timeout=2)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @asynccontextmanager
    async def lifespan(app):
        with connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, sequence INTEGER NOT NULL,
                    position_ms INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    session_id TEXT REFERENCES sessions(id),
                    event_id TEXT, sequence INTEGER, position_ms INTEGER,
                    PRIMARY KEY(session_id, event_id),
                    UNIQUE(session_id, sequence)
                );
            """)
        yield

    app = FastAPI(title="Realtime Reliability Lab", lifespan=lifespan)

    @app.middleware("http")
    async def trace(request: Request, call_next):
        trace_id = str(uuid4())
        request.state.trace_id = trace_id
        response = await call_next(request)
        response.headers["X-Trace-ID"] = trace_id
        log.info(json.dumps({"trace_id": trace_id, "method": request.method,
                             "route": getattr(request.scope.get("route"), "path", "unknown"),
                             "status": response.status_code}))
        return response

    @app.exception_handler(sqlite3.Error)
    async def storage_error(request: Request, exc: sqlite3.Error):
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=503, content={"detail": "storage_unavailable"})

    def read_state(db, sid):
        row = db.execute("SELECT sequence, position_ms FROM sessions WHERE id=?", (sid,)).fetchone()
        if row is None:
            raise HTTPException(404, "session_not_found")
        return dict(row)

    @app.get("/ready")
    def ready():
        with connect() as db:
            db.execute("SELECT id FROM sessions LIMIT 1").fetchone()
            db.execute("SELECT event_id FROM events LIMIT 1").fetchone()
        return {"status": "ready"}

    @app.post("/sessions", status_code=201)
    def create():
        sid = str(uuid4())
        with connect() as db:
            db.execute("INSERT INTO sessions VALUES (?,0,0)", (sid,))
        return {"session_id": sid, "sequence": 0, "position_ms": 0}

    @app.get("/sessions/{session_id}")
    def resume(session_id: UUID):
        with connect() as db:
            return read_state(db, str(session_id))

    @app.post("/sessions/{session_id}/events")
    def ingest(session_id: UUID, event: Event, request: Request):
        sid, eid = str(session_id), str(event.event_id)
        with connect() as db:
            # Acquire write lock before reading, so competing writers cannot both win.
            db.execute("BEGIN IMMEDIATE")
            state = read_state(db, sid)
            prior = db.execute(
                "SELECT sequence, position_ms FROM events WHERE session_id=? AND event_id=?",
                (sid, eid)).fetchone()
            if prior:
                if dict(prior) != {"sequence": event.sequence, "position_ms": event.position_ms}:
                    raise HTTPException(409, "event_id_conflict")
                result = {"duplicate": True, **state}
            else:
                if event.sequence != state["sequence"] + 1:
                    raise HTTPException(409, {"reason": "sequence_mismatch", "expected": state["sequence"]+1})
                if event.position_ms < state["position_ms"]:
                    raise HTTPException(409, "position_regression")
                db.execute("INSERT INTO events VALUES (?,?,?,?)",
                           (sid, eid, event.sequence, event.position_ms))
                db.execute("UPDATE sessions SET sequence=?, position_ms=? WHERE id=?",
                           (event.sequence, event.position_ms, sid))
                result = {"duplicate": False, "sequence": event.sequence, "position_ms": event.position_ms}
        log.info(json.dumps({"trace_id": request.state.trace_id, "event": "ingest",
                             "duplicate": result["duplicate"], "sequence": result["sequence"]}))
        return result

    return app


app = make_app(os.getenv("LAB_DB", "lab.sqlite3"))
