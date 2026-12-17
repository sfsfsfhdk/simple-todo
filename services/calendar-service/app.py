
import os
import sqlite3
from datetime import datetime
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

DATABASE_URL = os.getenv("DATABASE_URL", "/data/calendar.db")
os.makedirs(os.path.dirname(DATABASE_URL), exist_ok=True)

app = FastAPI(title="Simple TODO Calendar Service")


def get_db():
    connection = sqlite3.connect(DATABASE_URL)
    connection.row_factory = sqlite3.Row
    return connection


def init_db():
    with get_db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                event_date TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)


init_db()


class EventCreate(BaseModel):
    title: str
    description: str = ""
    event_date: str


@app.get("/health")
def health():
    return {"status": "ok", "service": "calendar-service"}


@app.post("/events")
def create_event(event: EventCreate):
    try:
        datetime.fromisoformat(event.event_date)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Use date format YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS"
        )

    with get_db() as db:
        cursor = db.execute(
            """INSERT INTO events
            (title, description, event_date, created_at)
            VALUES (?, ?, ?, ?)""",
            (
                event.title,
                event.description,
                event.event_date,
                datetime.now().isoformat()
            )
        )
        event_id = cursor.lastrowid

    return {"id": event_id, **event.model_dump()}


@app.get("/events")
def get_events():
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM events ORDER BY event_date"
        ).fetchall()
    return [dict(row) for row in rows]


@app.delete("/events/{event_id}")
def delete_event(event_id: int):
    with get_db() as db:
        cursor = db.execute(
            "DELETE FROM events WHERE id = ?", (event_id,)
        )
    if cursor.rowcount == 0:
        raise HTTPException(status_code=404, detail="Event not found")
    return {"message": "Event deleted"}


@app.get("/calendar/export.ics", response_class=PlainTextResponse)
def export_calendar():
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM events ORDER BY event_date"
        ).fetchall()

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Simple TODO//Calendar//EN"
    ]

    for event in rows:
        try:
            date = datetime.fromisoformat(event["event_date"])
        except ValueError:
            continue

        lines.extend([
            "BEGIN:VEVENT",
            f"UID:todo-{event['id']}@simple-todo",
            f"DTSTAMP:{datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')}",
            f"DTSTART:{date.strftime('%Y%m%dT%H%M%S')}",
            f"SUMMARY:{event['title']}",
            f"DESCRIPTION:{event['description']}",
            "END:VEVENT"
        ])

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
