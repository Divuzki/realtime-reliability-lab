# Realtime Reliability Lab

A small, **AI-assisted portfolio prototype** prepared to explore reliable event processing for a simulated voice-session backend. It is not a production voice system, a commercial implementation, or a claim of independent authorship by the repository owner. All events are invented; no audio, API keys, customer data or external providers.

## Problem

A client sends progress events over an unreliable network. The server commits event 1, but its acknowledgement is lost. When the client reconnects, the same event arrives again. Retrying must not advance progress twice; a genuinely new event must be next in sequence.

```mermaid
sequenceDiagram
  participant C as Simulated client
  participant A as FastAPI
  participant D as SQLite
  C->>A: Event 1, offset 500ms
  A->>D: Commit event + session cursor atomically
  A--xC: Acknowledgement lost
  C->>A: GET session after reconnect
  A-->>C: Sequence 1, offset 500ms
  C->>A: Retry same event ID
  A-->>C: Duplicate, current cursor unchanged
  C->>A: Event 2, offset 900ms
  A->>D: Commit next cursor
  A-->>C: Accepted
```

**Invariant:** per session, each immutable event ID is recorded once. Sequences advance exactly one at a time; position never decreases. The event insert and cursor update commit together. Exact duplicate retries return the latest cursor, conflicting event-ID reuse and sequence gaps return 409, missing sessions return 404 and invalid payloads return 422.

## Run locally (Python 3.11+)

```sh
python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m unittest -v
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Visit http://127.0.0.1:8000/docs for interactive API docs. Use POST /sessions and copy the UUID. POST /sessions/{session_id}/events with the body below, send the same payload again, then GET /sessions/{session_id}. Change sequence to 3 with a new UUID and observe 409 with expected sequence 2. Restart the server and GET the same session again.

```json
{"event_id":"12345678-1234-4234-8234-123456789abc","sequence":1,"position_ms":500}
```

## Architecture decision

FastAPI validates the API boundary. SQLite stores a single cursor and an immutable event table per session. A BEGIN IMMEDIATE transaction obtains the write lock before reading the cursor, avoiding lost updates between competing writers. Unique constraints add a last line of defense. A new connection per operation stays local to its executing thread. This favors understandable correctness over distributed throughput. A production system would need authentication, ownership checks, rate limits, retention, real streaming protocol, distributed concurrency design and load testing.

Trace IDs are generated server-side and returned in X-Trace-ID. JSON log messages correlate the status with accepted event sequence and duplicate decision. No event IDs, session IDs, or payloads are logged by the custom logger. The default Uvicorn access log may contain request paths including synthetic session IDs; disable with --no-access-log if desired. /ready checks that both tables are queryable; this is a read-level readiness signal, not proof of write availability. Storage errors return 503 without leaking database details.

## Local verification

Python 3.12, FastAPI 0.141.1, HTTPX 0.28.1, Uvicorn 0.52.1. Six tests passed using the exact command above in an isolated local sandbox. The installed Starlette TestClient emitted a deprecation warning for the HTTPX adapter; no test failed. Tests cover read readiness and trace ID, idempotency and conflicting duplicate, ordering and position regression, restart/lost acknowledgement, concurrent duplicates, unknown sessions and invalid input. No throughput, latency, production readiness or cloud deployment claim is made.

## Owner review checklist

Before including this project in a portfolio or discussing it in an interview:
- Run the command and reproduce each failure/recovery flow.
- Explain why a unique event ID alone is not enough to maintain ordering.
- Explain why the write lock begins before reading the cursor and why the two writes must commit together.
- Identify what happens to the event history without a retention policy; describe a safe migration to Postgres.
- Be clear which parts were generated with AI, which were personally inspected and which changes were personally written.

**Independent exercise (20 minutes):** without asking a coding agent, add a test that sends two different event IDs with sequence 1 concurrently. Exactly one request should succeed and one should receive 409. Confirm the final cursor remains 1. Then explain aloud what would go wrong if the write lock were acquired after the first cursor read. This exercise is intentionally not included in the baseline six tests.

## Scope

Local synthetic lab, HTTP requests simulate transport behavior. It does not implement actual WebSocket delivery or call an AI service. Do not expose the local server to the internet as-is.
