from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import get_translations, settings
from app.models import Listing, Message, User
from app.services.pricing import format_money

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals["format_money"] = format_money
templates.env.globals["settings"] = settings


def get_active_cities(db: Optional[Session]) -> list[str]:
    """Return the canonical city choices from active public listings.

    The listings table is the single source of truth: the first active listing
    in a new city automatically adds that city to the site-wide selector.
    """
    if db is None:
        return []
    rows = (
        db.query(Listing.city)
        .filter(Listing.status == "active", Listing.city.isnot(None), Listing.city != "")
        .distinct()
        .order_by(Listing.city.asc())
        .all()
    )
    cities_by_key = {}
    for (city_name,) in rows:
        value = (city_name or "").strip()
        if value:
            cities_by_key.setdefault(value.casefold(), value)
    return sorted(cities_by_key.values(), key=str.casefold)


def render(
    request: Request,
    template_name: str,
    context: Optional[Dict[str, Any]] = None,
    user: Optional[User] = None,
    db: Optional[Session] = None,
    status_code: int = 200,
):
    available_cities = get_active_cities(db)
    if "city" in request.query_params:
        requested_city = request.query_params.get("city", "").strip()
    elif request.cookies.get("stay_city") is not None:
        requested_city = request.cookies.get("stay_city", "").strip()
    else:
        requested_city = settings.city_name
    selected_city = next(
        (name for name in available_cities if name.casefold() == requested_city.casefold()),
        "",
    )
    ctx: Dict[str, Any] = {
        "request": request,
        "user": user,
        "settings": settings,
        "t": get_translations(),
        "unread_count": 0,
        "csrf_token": getattr(request.state, "csrf_token", ""),
        "canonical_url": f"{settings.base_url}{request.url.path}",
        "available_cities": available_cities,
        "selected_city": selected_city,
    }
    if user and db:
        ctx["unread_count"] = (
            db.query(Message)
            .filter(Message.recipient_id == user.id, Message.is_read == False)
            .count()
        )
    if context:
        ctx.update(context)
    return templates.TemplateResponse(request, template_name, ctx, status_code=status_code)
