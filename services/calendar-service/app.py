
import os
import sqlite3
import json
import time
import logging
import threading

from datetime import datetime, timezone

import pika

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel


DATABASE_URL = os.getenv("DATABASE_URL", "/data/calendar.db")

RABBITMQ_URL = os.getenv(
    "RABBITMQ_URL",
    "amqp://todo:todo_password@rabbitmq:5672/"
)

CALENDAR_EVENT_QUEUE = "calendar_task_events"

os.makedirs(os.path.dirname(DATABASE_URL), exist_ok=True)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("calendar-service")

app = FastAPI(title="Simple TODO Calendar Service")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8080"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Підключення до бази даних
def get_db():
    connection = sqlite3.connect(DATABASE_URL)
    connection.row_factory = sqlite3.Row
    return connection


# Створення таблиці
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

        columns = [
            row["name"]
            for row in db.execute(
                "PRAGMA table_info(events)"
            ).fetchall()
        ]

        if "source_task_id" not in columns:
            db.execute(
                "ALTER TABLE events ADD COLUMN source_task_id INTEGER"
            )

        db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
            idx_events_source_task
            ON events(source_task_id)
            WHERE source_task_id IS NOT NULL
        """)


init_db()


# Модель події
class EventCreate(BaseModel):
    title: str
    description: str = ""
    event_date: str


# Синхронізація завдань із календарем
def sync_task_event(event):
    event_type = event.get("event_type")
    task = event.get("task") or {}
    task_id = event.get("task_id")

    if not task_id:
        return

    with get_db() as db:

        # Видалення календарної події
        if event_type == "task.deleted":
            db.execute(
                "DELETE FROM events WHERE source_task_id = ?",
                (task_id,)
            )

            logger.info(
                "Calendar event deleted for task %s",
                task_id
            )
            return

        # Якщо немає дати виконання, подію не додаємо
        due_date = task.get("due_date")

        if not due_date:
            db.execute(
                "DELETE FROM events WHERE source_task_id = ?",
                (task_id,)
            )
            return

        try:
            datetime.fromisoformat(due_date)
        except (ValueError, TypeError):
            logger.warning(
                "Invalid due date for task %s: %s",
                task_id,
                due_date
            )
            return

        title = task.get("title", "Завдання Simple TODO")
        description = task.get("description") or ""

        status = (
            "Виконано"
            if task.get("completed")
            else "Не виконано"
        )

        description = (
            f"{description}\n"
            f"Статус: {status}\n"
            f"Пріоритет: {task.get('priority', 'medium')}"
        )

        existing = db.execute(
            "SELECT id FROM events WHERE source_task_id = ?",
            (task_id,)
        ).fetchone()

        if existing:
            db.execute("""
                UPDATE events
                SET title = ?, description = ?, event_date = ?
                WHERE source_task_id = ?
            """, (
                title,
                description,
                due_date,
                task_id
            ))
        else:
            db.execute("""
                INSERT INTO events
                (title, description, event_date, created_at, source_task_id)
                VALUES (?, ?, ?, ?, ?)
            """, (
                title,
                description,
                due_date,
                datetime.now().isoformat(),
                task_id
            ))

        logger.info(
            "Calendar synchronized with task %s (%s)",
            task_id,
            event_type
        )


# Обробка повідомлень RabbitMQ
def process_message(channel, method, properties, body):
    try:
        event = json.loads(body.decode("utf-8"))

        sync_task_event(event)

        channel.basic_ack(
            delivery_tag=method.delivery_tag
        )

    except Exception:
        logger.exception("Calendar event processing error")

        channel.basic_nack(
            delivery_tag=method.delivery_tag,
            requeue=False
        )


# Споживач повідомлень RabbitMQ
def rabbitmq_consumer():
    while True:
        connection = None

        try:
            logger.info(
                "Connecting Calendar Service to RabbitMQ..."
            )

            parameters = pika.URLParameters(RABBITMQ_URL)
            connection = pika.BlockingConnection(parameters)

            channel = connection.channel()

            channel.queue_declare(
                queue=CALENDAR_EVENT_QUEUE,
                durable=True
            )

            channel.basic_qos(prefetch_count=1)

            channel.basic_consume(
                queue=CALENDAR_EVENT_QUEUE,
                on_message_callback=process_message
            )

            logger.info(
                "Calendar Service waiting for RabbitMQ events..."
            )

            channel.start_consuming()

        except Exception:
            logger.exception(
                "RabbitMQ connection error. Retry in 5 seconds."
            )

            time.sleep(5)

        finally:
            if connection is not None and connection.is_open:
                connection.close()


# Запуск споживача під час старту сервісу
@app.on_event("startup")
def start_rabbitmq_consumer():
    thread = threading.Thread(
        target=rabbitmq_consumer,
        daemon=True
    )

    thread.start()


# Головна сторінка
@app.get("/")
def root():
    return {
        "service": "calendar-service",
        "status": "running",
        "docs": "/docs"
    }


# Перевірка стану
@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "calendar-service"
    }


# Створення власної календарної події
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
        cursor = db.execute("""
            INSERT INTO events
            (title, description, event_date, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            event.title,
            event.description,
            event.event_date,
            datetime.now().isoformat()
        ))

        event_id = cursor.lastrowid

    return {
        "id": event_id,
        **event.model_dump()
    }


# Перегляд усіх подій
@app.get("/events")
def get_events():
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM events ORDER BY event_date"
        ).fetchall()

    return [dict(row) for row in rows]


# Видалення події
@app.delete("/events/{event_id}")
def delete_event(event_id: int):
    with get_db() as db:
        cursor = db.execute(
            "DELETE FROM events WHERE id = ?",
            (event_id,)
        )

    if cursor.rowcount == 0:
        raise HTTPException(
            status_code=404,
            detail="Event not found"
        )

    return {
        "message": "Event deleted"
    }


# Експорт календаря у форматі iCalendar
@app.get(
    "/calendar/export.ics",
    response_class=PlainTextResponse
)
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
            date = datetime.fromisoformat(
                event["event_date"]
            )
        except ValueError:
            continue

        lines.extend([
            "BEGIN:VEVENT",
            f"UID:todo-{event['id']}@simple-todo",
            (
                "DTSTAMP:"
                + datetime.now(timezone.utc).strftime(
                    "%Y%m%dT%H%M%SZ"
                )
            ),
            f"DTSTART:{date.strftime('%Y%m%dT%H%M%S')}",
            f"SUMMARY:{event['title']}",
            f"DESCRIPTION:{event['description']}",
            "END:VEVENT"
        ])

    lines.append("END:VCALENDAR")

    return "\r\n".join(lines) + "\r\n"
