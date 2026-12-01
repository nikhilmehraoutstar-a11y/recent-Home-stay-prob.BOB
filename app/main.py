import time
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.database import Base, SessionLocal, engine, get_db
from app.routers import admin, auth_routes, bookings, host, messages, pages, reviews
from app.seed import ensure_sample_svgs, seed_initial_data


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    ensure_sample_svgs()
    Base.metadata.create_all(bind=engine)
    if settings.seed_demo_data:
        db = SessionLocal()
        try:
            seed_initial_data(db)
        finally:
            db.close()
    yield


app = FastAPI(title=settings.app_name, lifespan=lifespan)

_AUTH_RATE_BUCKETS = defaultdict(list)


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    if request.method == "POST" and request.url.path in ("/login", "/register"):
        client_ip = request.client.host if request.client else "unknown"
        now = time.time()
        window = [t for t in _AUTH_RATE_BUCKETS[client_ip] if now - t < 60]
        if len(window) >= 20:
            return JSONResponse({"detail": "Too many attempts. Please wait a minute."}, status_code=429)
        window.append(now)
        _AUTH_RATE_BUCKETS[client_ip] = window

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response

settings.upload_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static/uploads", StaticFiles(directory=str(settings.upload_dir)), name="uploads")

static_dir = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "environment": settings.environment}

app.include_router(pages.router)
app.include_router(auth_routes.router)
app.include_router(bookings.router)
app.include_router(host.router)
app.include_router(messages.router)
app.include_router(reviews.router)
app.include_router(admin.router)
