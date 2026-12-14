import os, sqlite3, hashlib, hmac, json, base64, time
from pathlib import Path
from fastapi import FastAPI, HTTPException, Depends, Header
from pydantic import BaseModel, Field
from typing import Optional
from prometheus_client import Counter, generate_latest, CONTENT_TYPE_LATEST
from fastapi.responses import Response

DB_PATH = os.getenv("DATABASE_URL", "/data/categories.db")
SECRET_KEY = os.getenv("SECRET_KEY", "simple-todo-pz3-secret-change-this").encode()
Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Simple TODO - Category Service", version="1.0.0")
requests_total = Counter("category_requests_total", "Total category service requests")

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

with db() as conn:
    conn.execute("""CREATE TABLE IF NOT EXISTS categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        color TEXT DEFAULT '#808080',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(user_id, name)
    )""")

def current_user(authorization: str = Header(default="")):
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Потрібен Bearer token")
    try:
        body, signature = authorization[7:].split(".", 1)
        expected = hmac.new(SECRET_KEY, body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError()
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if payload["exp"] < int(time.time()):
            raise ValueError()
        return int(payload["sub"])
    except Exception:
        raise HTTPException(status_code=401, detail="Недійсний або прострочений token")

class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    color: str = "#808080"

class CategoryUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    color: Optional[str] = None

@app.middleware("http")
async def count_requests(request, call_next):
    requests_total.inc()
    return await call_next(request)

@app.get("/")
def root():
    return {"service": "category-service", "docs": "/docs"}

@app.get("/health")
def health():
    return {"status": "ok", "service": "category-service"}

@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

@app.post("/categories", status_code=201)
def create_category(data: CategoryIn, user_id: int = Depends(current_user)):
    try:
        with db() as conn:
            cur = conn.execute("INSERT INTO categories(user_id, name, color) VALUES (?, ?, ?)",
                               (user_id, data.name.strip(), data.color))
            row = conn.execute("SELECT * FROM categories WHERE id = ?", (cur.lastrowid,)).fetchone()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Така категорія вже існує")
    return dict(row)

@app.get("/categories")
def list_categories(user_id: int = Depends(current_user)):
    with db() as conn:
        rows = conn.execute("SELECT * FROM categories WHERE user_id = ? ORDER BY name", (user_id,)).fetchall()
    return [dict(row) for row in rows]

@app.put("/categories/{category_id}")
def update_category(category_id: int, data: CategoryUpdate, user_id: int = Depends(current_user)):
    changes = data.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="Немає даних для оновлення")
    fields, values = [], []
    for key, value in changes.items():
        fields.append(f"{key} = ?")
        values.append(value.strip() if key == "name" and value else value)
    values.extend([category_id, user_id])
    try:
        with db() as conn:
            cur = conn.execute(f"UPDATE categories SET {', '.join(fields)} WHERE id = ? AND user_id = ?", values)
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="Категорію не знайдено")
            row = conn.execute("SELECT * FROM categories WHERE id = ?", (category_id,)).fetchone()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Така категорія вже існує")
    return dict(row)

@app.delete("/categories/{category_id}")
def delete_category(category_id: int, user_id: int = Depends(current_user)):
    with db() as conn:
        cur = conn.execute("DELETE FROM categories WHERE id = ? AND user_id = ?", (category_id, user_id))
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Категорію не знайдено")
    return {"message": "Категорію видалено"}
