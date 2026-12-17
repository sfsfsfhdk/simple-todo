
import os
import sqlite3
import hashlib
import hmac
import json
import base64
import time
import logging

from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

import pika

from fastapi import FastAPI, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from prometheus_client import Counter, generate_latest, CONTENT_TYPE_LATEST
from fastapi.responses import Response


# Налаштування
DB_PATH = os.getenv("DATABASE_URL", "/data/tasks.db")

SECRET_KEY = os.getenv(
    "SECRET_KEY",
    "simple-todo-pz3-secret-change-this"
).encode()

RABBITMQ_URL = os.getenv(
    "RABBITMQ_URL",
    "amqp://todo:todo_password@rabbitmq:5672/"
)

EVENT_QUEUE = "task_events"
CALENDAR_EVENT_QUEUE = "calendar_task_events"

Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("task-service")

app = FastAPI(
    title="Simple TODO - Task Service",
    version="2.1.0"
)

requests_total = Counter(
    "task_requests_total",
    "Total task service requests"
)


# Підключення до бази даних
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# Створення таблиці
with db() as conn:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            priority TEXT DEFAULT 'medium',
            due_date TEXT,
            category TEXT DEFAULT '',
            completed INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)


# Відправлення подій у дві черги RabbitMQ
def publish_event(event_type: str, task: dict):
    event = {
        "event_type": event_type,
        "task_id": task.get("id"),
        "user_id": task.get("user_id"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "task": task
    }

    connection = None

    try:
        parameters = pika.URLParameters(RABBITMQ_URL)
        connection = pika.BlockingConnection(parameters)
        channel = connection.channel()

        queues = [
            EVENT_QUEUE,
            CALENDAR_EVENT_QUEUE
        ]

        for queue_name in queues:
            channel.queue_declare(
                queue=queue_name,
                durable=True
            )

            channel.basic_publish(
                exchange="",
                routing_key=queue_name,
                body=json.dumps(event, ensure_ascii=False),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    content_type="application/json"
                )
            )

        logger.info(
            "RabbitMQ event sent: %s to both queues",
            event_type
        )

    except Exception as error:
        logger.error("RabbitMQ publish error: %s", error)

    finally:
        if connection is not None and connection.is_open:
            connection.close()


# Авторизація через Bearer token
security = HTTPBearer(auto_error=False)


def current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)
):
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="Потрібен Bearer token"
        )

    try:
        token = credentials.credentials
        body, signature = token.split(".", 1)

        expected = hmac.new(
            SECRET_KEY,
            body.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(signature, expected):
            raise ValueError()

        payload = json.loads(
            base64.urlsafe_b64decode(
                body + "=" * (-len(body) % 4)
            )
        )

        if payload["exp"] < int(time.time()):
            raise ValueError()

        return int(payload["sub"])

    except Exception:
        raise HTTPException(
            status_code=401,
            detail="Недійсний або прострочений token"
        )


# Моделі даних
class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    priority: str = "medium"
    due_date: Optional[str] = None
    category: str = ""


class TaskUpdate(BaseModel):
    title: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=200
    )
    description: Optional[str] = None
    priority: Optional[str] = None
    due_date: Optional[str] = None
    category: Optional[str] = None
    completed: Optional[bool] = None


# Перетворення запису бази даних у словник
def serialize(row):
    item = dict(row)
    item["completed"] = bool(item["completed"])
    return item


# Лічильник запитів
@app.middleware("http")
async def count_requests(request, call_next):
    requests_total.inc()
    return await call_next(request)


# Головна сторінка
@app.get("/")
def root():
    return {
        "service": "task-service",
        "version": "2.1.0",
        "docs": "/docs"
    }


# Перевірка стану сервісу
@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "task-service"
    }


# Метрики Prometheus
@app.get("/metrics")
def metrics():
    return Response(
        generate_latest(),
        media_type=CONTENT_TYPE_LATEST
    )


# Створення завдання
@app.post("/tasks", status_code=201)
def create_task(
    data: TaskIn,
    user_id: int = Depends(current_user)
):
    if data.priority not in ("low", "medium", "high"):
        raise HTTPException(
            status_code=400,
            detail="priority має бути low, medium або high"
        )

    with db() as conn:
        cur = conn.execute("""
            INSERT INTO tasks
            (user_id, title, description, priority, due_date, category)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            user_id,
            data.title,
            data.description,
            data.priority,
            data.due_date,
            data.category
        ))

        row = conn.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (cur.lastrowid,)
        ).fetchone()

    task = serialize(row)
    publish_event("task.created", task)

    return task


# Перегляд завдань із пошуком і фільтрацією
@app.get("/tasks")
def list_tasks(
    search: Optional[str] = None,
    priority: Optional[str] = None,
    completed: Optional[bool] = None,
    user_id: int = Depends(current_user)
):
    query = "SELECT * FROM tasks WHERE user_id = ?"
    values = [user_id]

    if search:
        query += " AND title LIKE ?"
        values.append(f"%{search}%")

    if priority:
        if priority not in ("low", "medium", "high"):
            raise HTTPException(
                status_code=400,
                detail="priority має бути low, medium або high"
            )

        query += " AND priority = ?"
        values.append(priority)

    if completed is not None:
        query += " AND completed = ?"
        values.append(int(completed))

    query += " ORDER BY id DESC"

    with db() as conn:
        rows = conn.execute(query, values).fetchall()

    return [serialize(row) for row in rows]


# Перегляд одного завдання
@app.get("/tasks/{task_id}")
def get_task(
    task_id: int,
    user_id: int = Depends(current_user)
):
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
            (task_id, user_id)
        ).fetchone()

    if not row:
        raise HTTPException(
            status_code=404,
            detail="Завдання не знайдено"
        )

    return serialize(row)


# Редагування завдання
@app.put("/tasks/{task_id}")
def update_task(
    task_id: int,
    data: TaskUpdate,
    user_id: int = Depends(current_user)
):
    changes = data.model_dump(exclude_unset=True)

    if (
        "priority" in changes
        and changes["priority"] not in ("low", "medium", "high")
    ):
        raise HTTPException(
            status_code=400,
            detail="priority має бути low, medium або high"
        )

    if "completed" in changes and changes["completed"] is not None:
        changes["completed"] = int(changes["completed"])

    if not changes:
        raise HTTPException(
            status_code=400,
            detail="Немає даних для оновлення"
        )

    assignments = []
    values = []

    for key, value in changes.items():
        assignments.append(f"{key} = ?")
        values.append(value)

    assignments.append("updated_at = CURRENT_TIMESTAMP")
    values.extend([task_id, user_id])

    with db() as conn:
        cur = conn.execute(
            f"""
            UPDATE tasks
            SET {', '.join(assignments)}
            WHERE id = ? AND user_id = ?
            """,
            values
        )

        if cur.rowcount == 0:
            raise HTTPException(
                status_code=404,
                detail="Завдання не знайдено"
            )

        row = conn.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,)
        ).fetchone()

    task = serialize(row)

    if task["completed"]:
        publish_event("task.completed", task)
    else:
        publish_event("task.updated", task)

    return task


# Перемикання статусу виконання
@app.patch("/tasks/{task_id}/complete")
def complete_task(
    task_id: int,
    user_id: int = Depends(current_user)
):
    with db() as conn:
        cur = conn.execute("""
            UPDATE tasks
            SET completed = CASE
                WHEN completed = 0 THEN 1
                ELSE 0
            END,
            updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
        """, (task_id, user_id))

        if cur.rowcount == 0:
            raise HTTPException(
                status_code=404,
                detail="Завдання не знайдено"
            )

        row = conn.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,)
        ).fetchone()

    task = serialize(row)

    if task["completed"]:
        publish_event("task.completed", task)
    else:
        publish_event("task.reopened", task)

    return task


# Видалення завдання
@app.delete("/tasks/{task_id}")
def delete_task(
    task_id: int,
    user_id: int = Depends(current_user)
):
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
            (task_id, user_id)
        ).fetchone()

        if not row:
            raise HTTPException(
                status_code=404,
                detail="Завдання не знайдено"
            )

        task = serialize(row)

        conn.execute(
            "DELETE FROM tasks WHERE id = ? AND user_id = ?",
            (task_id, user_id)
        )

    publish_event("task.deleted", task)

    return {
        "message": "Завдання видалено"
    }
