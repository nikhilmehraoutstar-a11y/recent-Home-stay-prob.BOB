from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import get_translations, settings
from app.models import Message, User
from app.services.pricing import format_money

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals["format_money"] = format_money
templates.env.globals["settings"] = settings


def render(
    request: Request,
    template_name: str,
    context: Optional[Dict[str, Any]] = None,
    user: Optional[User] = None,
    db: Optional[Session] = None,
    status_code: int = 200,
):
    ctx: Dict[str, Any] = {
        "request": request,
        "user": user,
        "settings": settings,
        "t": get_translations(),
        "unread_count": 0,
        "csrf_token": getattr(request.state, "csrf_token", ""),
        "canonical_url": f"{settings.base_url}{request.url.path}",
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
