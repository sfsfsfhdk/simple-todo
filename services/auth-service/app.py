import os, sqlite3, hashlib, hmac, secrets, json, base64, time
from pathlib import Path
from fastapi import FastAPI, HTTPException, Depends, Header
from pydantic import BaseModel, Field
from prometheus_client import Counter, generate_latest, CONTENT_TYPE_LATEST
from fastapi.responses import Response

DB_PATH = os.getenv("DATABASE_URL", "/data/auth.db")
SECRET_KEY = os.getenv("SECRET_KEY", "simple-todo-pz3-secret-change-this").encode()
Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Simple TODO - Auth Service", version="1.0.0")
requests_total = Counter("auth_requests_total", "Total auth service requests")

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

with db() as conn:
    conn.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        salt TEXT NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")

class RegisterIn(BaseModel):
    email: str
    password: str = Field(min_length=6, max_length=128)

class LoginIn(BaseModel):
    email: str
    password: str

def password_hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200000).hex()

def make_token(user_id: int) -> str:
    payload = json.dumps({"sub": user_id, "exp": int(time.time()) + 86400}).encode()
    body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    signature = hmac.new(SECRET_KEY, body.encode(), hashlib.sha256).hexdigest()
    return body + "." + signature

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

@app.middleware("http")
async def count_requests(request, call_next):
    requests_total.inc()
    return await call_next(request)

@app.get("/")
def root():
    return {"service": "auth-service", "docs": "/docs"}

@app.get("/health")
def health():
    return {"status": "ok", "service": "auth-service"}

@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

@app.post("/register", status_code=201)
def register(data: RegisterIn):
    if "@" not in data.email or "." not in data.email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Введи коректний email")
    salt = secrets.token_hex(16)
    hashed = password_hash(data.password, salt)
    try:
        with db() as conn:
            cur = conn.execute(
                "INSERT INTO users(email, password_hash, salt) VALUES (?, ?, ?)",
                (data.email.lower(), hashed, salt)
            )
            user_id = cur.lastrowid
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Користувач з таким email вже існує")
    return {"id": user_id, "email": data.email.lower(), "message": "Реєстрація успішна"}

@app.post("/login")
def login(data: LoginIn):
    with db() as conn:
        user = conn.execute("SELECT * FROM users WHERE email = ?", (data.email.lower(),)).fetchone()
    if not user or not hmac.compare_digest(password_hash(data.password, user["salt"]), user["password_hash"]):
        raise HTTPException(status_code=401, detail="Неправильний email або пароль")
    return {"access_token": make_token(user["id"]), "token_type": "bearer"}

@app.get("/me")
def me(user_id: int = Depends(current_user)):
    with db() as conn:
        user = conn.execute("SELECT id, email, created_at FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        raise HTTPException(status_code=404, detail="Користувача не знайдено")
    return dict(user)
