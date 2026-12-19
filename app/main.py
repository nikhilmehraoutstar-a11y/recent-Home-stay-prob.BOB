import time
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.csrf import clear_csrf_cookie, prepare_csrf_request, set_csrf_cookie, csrf_protect
from app.database import Base, SessionLocal, engine, get_db
from app.middleware import UploadRequestSizeLimitMiddleware
from app.routers import admin, auth_routes, bookings, host, messages, pages, reviews
from app.seed import ensure_sample_svgs, seed_initial_data
from app.services.photo_validation import MAX_UPLOAD_REQUEST_BYTES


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


app = FastAPI(
    title=settings.app_name,
    lifespan=lifespan,
    dependencies=[Depends(csrf_protect)],
)
app.add_middleware(UploadRequestSizeLimitMiddleware, max_bytes=MAX_UPLOAD_REQUEST_BYTES)

_AUTH_RATE_BUCKETS = defaultdict(list)


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    # Bootstrap browser tokens on page navigations only. Static assets and
    # machine-readable endpoints must not race to replace a fresh CSRF cookie.
    csrf_page_request = (
        request.url.path not in {"/live", "/ready", "/health", "/robots.txt", "/sitemap.xml"}
        and not request.url.path.startswith("/static/")
    )
    if csrf_page_request:
        prepare_csrf_request(request, allow_issue=request.method in {"GET", "HEAD"})
    if request.method == "POST" and request.url.path in (
        "/login", "/register", "/forgot-password", "/reset-password"
    ):
        client_ip = request.client.host if request.client else "unknown"
        now = time.time()
        window = [t for t in _AUTH_RATE_BUCKETS[client_ip] if now - t < 60]
        limit = 5 if request.url.path == "/forgot-password" else (
            10 if request.url.path == "/reset-password" else 20
        )
        if len(window) >= limit:
            return JSONResponse({"detail": "Too many attempts. Please wait a minute."}, status_code=429)
        window.append(now)
        _AUTH_RATE_BUCKETS[client_ip] = window

    response = await call_next(request)
    if getattr(request.state, "rotate_csrf_cookie", False):
        clear_csrf_cookie(response)
    elif getattr(request.state, "csrf_cookie_value", None):
        set_csrf_cookie(response, request.state.csrf_cookie_value)
    if "city" in request.query_params:
        response.set_cookie(
            key="stay_city",
            value=request.query_params.get("city", ""),
            max_age=60 * 60 * 24 * 30,
            httponly=True,
            secure=settings.environment == "production",
            samesite="lax",
            path="/",
        )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response

settings.upload_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static/uploads", StaticFiles(directory=str(settings.upload_dir)), name="uploads")

static_dir = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/live")
def liveness_check():
    """Report that the application process is responding without database I/O."""
    return {"status": "ok"}


def _database_readiness_response(db: Session):
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ok", "environment": settings.environment}


@app.get("/ready")
@app.get("/health")
def database_readiness_check(db: Session = Depends(get_db)):
    """Check database readiness; /health remains compatible with Render."""
    return _database_readiness_response(db)

app.include_router(pages.router)
app.include_router(auth_routes.router)
app.include_router(bookings.router)
app.include_router(host.router)
app.include_router(messages.router)
app.include_router(reviews.router)
app.include_router(admin.router)
