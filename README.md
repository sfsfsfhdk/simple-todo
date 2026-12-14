# Simple TODO — Практичне заняття №2

Інфраструктурний каркас проєкту Simple TODO на основі рішень ПЗ №1.

## Склад системи

- `frontend` — статична вебсторінка на Nginx.
- `auth-service` — сервіс автентифікації (порт 8001).
- `task-service` — сервіс завдань (порт 8002).
- `category-service` — сервіс категорій (порт 8003).
- `rabbitmq` — брокер повідомлень.
- `prometheus` — збір метрик із сервісів.
- `grafana` — панелі моніторингу.

Кожен сервіс має окремий SQLite-файл і окремий Docker volume.
Сервіси не читають і не змінюють бази даних один одного.

## Схема архітектури

```mermaid
flowchart TB
    U[Користувач / браузер] --> FE[Frontend / Nginx]
    FE --> A[Auth Service :8001]
    FE --> T[Task Service :8002]
    FE --> C[Category Service :8003]
    A --> ADB[(auth.db)]
    T --> TDB[(tasks.db)]
    C --> CDB[(categories.db)]
    A -. events .-> MQ[RabbitMQ]
    T -. events .-> MQ
    C -. events .-> MQ
    A --> P[Prometheus]
    T --> P
    C --> P
    P --> G[Grafana]
```

## Запуск

Потрібні Docker та Docker Compose.

У кореневій папці проєкту виконайте:

```bash
docker compose up --build -d
```

Перевірити стан контейнерів:

```bash
docker compose ps
```

Зупинити систему:

```bash
docker compose down
```

Зупинити систему та видалити збережені томи (дані баз також буде видалено):

```bash
docker compose down -v
```

## Адреси після запуску

- Frontend: http://localhost:8080
- Auth API: http://localhost:8001/health
- Task API: http://localhost:8002/health
- Category API: http://localhost:8003/health
- RabbitMQ Management: http://localhost:15672
  - логін: `todo`
  - пароль: `todo_password`
- Prometheus: http://localhost:9090
- Grafana: http://localhost:3000
  - логін: `admin`
  - пароль: `admin_password`

Тестові паролі в цьому навчальному каркасі потрібно замінити перед будь-яким реальним розгортанням.

## Моніторинг

Prometheus збирає базові метрики кожного FastAPI-сервісу з адреси `/metrics`.
Grafana автоматично отримує Prometheus як datasource через provisioning.

## Межі цього етапу

Цей пакет готує архітектуру та інфраструктуру для ПЗ №2. Бізнес-функції TODO, повноцінна автентифікація, CRUD завдань/категорій і фактична публікація/обробка повідомлень RabbitMQ будуть реалізовуватися наступними етапами. Наявність змінної `RABBITMQ_URL` сама по собі ще не означає реалізований обмін повідомленнями.
