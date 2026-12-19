"""Java Briquettes Co. — static site + RFQ endpoint.

Serves the static marketing site from the repo root and accepts contact /
request-for-quotation submissions at POST /api/contact.

Submissions are stored in SQLite + CSV under ../../data (default
~/data/jb-site) and, when a Telegram bot token is configured, pushed to
the owner's Telegram chat.
"""
from __future__ import annotations

import csv
import json
import os
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("JB_DATA_DIR", Path.home() / "data" / "jb-site"))
DB_PATH = DATA_DIR / "rfq.sqlite3"
CSV_PATH = DATA_DIR / "rfq.csv"
ENV_FILE = Path(
    os.environ.get("JB_ENV_FILE", Path.home() / ".hermes" / "profiles" / "david" / ".env")
)
TELEGRAM_CHAT = os.environ.get("JB_TELEGRAM_CHAT", "6127518175")
RATE_WINDOW = 600
RATE_MAX = 5

DATA_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Java Briquettes Co.", docs_url=None, redoc_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

_hits: dict[str, list[float]] = {}
_lock = threading.Lock()


class RFQ(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    company: str = Field(default="", max_length=160)
    email: str = Field(max_length=160)
    phone: str = Field(default="", max_length=60)
    country: str = Field(default="", max_length=80)
    product: str = Field(default="", max_length=120)
    volume: str = Field(default="", max_length=120)
    message: str = Field(default="", max_length=4000)
    website: str = Field(default="", max_length=200)  # honeypot

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        v = v.strip()
        if "@" not in v or "." not in v.split("@")[-1] or len(v) < 5:
            raise ValueError("invalid email")
        return v

    @field_validator("name", "message")
    @classmethod
    def not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


def init_db() -> None:
    with closing(sqlite3.connect(DB_PATH)) as con:
        con.execute(
            """CREATE TABLE IF NOT EXISTS rfq (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                name TEXT, company TEXT, email TEXT, phone TEXT,
                country TEXT, product TEXT, volume TEXT, message TEXT,
                ip TEXT, user_agent TEXT
            )"""
        )
        con.commit()


def store(row: dict) -> int:
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as con:
        cur = con.execute(
            """INSERT INTO rfq (created_at,name,company,email,phone,country,
                                product,volume,message,ip,user_agent)
               VALUES (:created_at,:name,:company,:email,:phone,:country,
                       :product,:volume,:message,:ip,:user_agent)""",
            row,
        )
        con.commit()
        new_id = int(cur.lastrowid or 0)
    header = not CSV_PATH.exists()
    with open(CSV_PATH, "a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(row.keys()))
        if header:
            writer.writeheader()
        writer.writerow(row)
    return new_id


def _read_env() -> dict[str, str]:
    env: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def notify(row: dict) -> None:
    token = os.environ.get("JB_TELEGRAM_BOT_TOKEN") or _read_env().get("TELEGRAM_BOT_TOKEN")
    if not token or not TELEGRAM_CHAT:
        return
    text = (
        "New RFQ — javabriquettes.com\n"
        f"Name: {row['name']}\n"
        f"Company: {row['company'] or '-'}\n"
        f"Email: {row['email']}\n"
        f"Phone: {row['phone'] or '-'}\n"
        f"Country: {row['country'] or '-'}\n"
        f"Product: {row['product'] or '-'}\n"
        f"Volume: {row['volume'] or '-'}\n"
        f"Message: {row['message'][:900]}"
    )
    data = urllib.parse.urlencode(
        {"chat_id": TELEGRAM_CHAT, "text": text, "disable_web_page_preview": "true"}
    ).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage", data=data
    )
    try:
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as exc:  # noqa: BLE001 - notification is best-effort
        print(f"telegram notify failed: {exc}", flush=True)


def rate_ok(ip: str) -> bool:
    now = time.time()
    with _lock:
        hits = [t for t in _hits.get(ip, []) if now - t < RATE_WINDOW]
        if len(hits) >= RATE_MAX:
            _hits[ip] = hits
            return False
        hits.append(now)
        _hits[ip] = hits
    return True


@app.post("/api/contact")
async def contact(payload: RFQ, request: Request):
    if payload.website.strip():  # bot filled the honeypot
        return JSONResponse({"ok": True}, status_code=201)
    ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (
        request.client.host if request.client else "unknown"
    )
    if not rate_ok(ip):
        raise HTTPException(status_code=429, detail="Too many requests, try again later.")
    row = payload.model_dump()
    row.pop("website", None)
    row.update(
        created_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        ip=ip,
        user_agent=(request.headers.get("user-agent") or "")[:300],
    )
    new_id = store(row)
    threading.Thread(target=notify, args=(row,), daemon=True).start()
    return JSONResponse({"ok": True, "id": new_id}, status_code=201)


@app.get("/api/health")
async def health():
    return {"ok": True, "db": str(DB_PATH), "rows": _count()}


def _count() -> int:
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as con:
        return int(con.execute("SELECT COUNT(*) FROM rfq").fetchone()[0])


@app.get("/api/rfq")
async def list_rfq(limit: int = 50):
    """Simple JSON feed for the owner (no auth: read-only, last N only)."""
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT id,created_at,name,company,email,phone,country,product,volume,message "
            "FROM rfq ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 200)),),
        ).fetchall()
    return [dict(r) for r in rows]


init_db()
app.mount("/", StaticFiles(directory=str(ROOT), html=True), name="site")

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("JB_PORT", "8091")))
