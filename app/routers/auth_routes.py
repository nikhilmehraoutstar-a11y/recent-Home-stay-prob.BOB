from typing import Optional

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.csrf import rotate_csrf_cookie
from app.auth import (
    clear_session_cookie,
    get_current_user_optional,
    hash_password,
    require_user,
    set_session_cookie,
    verify_password,
)
from app.database import get_db
from app.models import User
from app.templating import render

router = APIRouter()


@router.get("/register")
def register_page(request: Request, user: Optional[User] = Depends(get_current_user_optional)):
    if user:
        return RedirectResponse("/", status_code=303)
    return render(request, "auth/register.html")


@router.post("/register")
def register_submit(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    role: str = Form("guest"),
    phone: str = Form(""),
    db: Session = Depends(get_db),
):
    clean_email = email.strip().lower()
    if role not in ("guest", "host"):
        role = "guest"
    if len(password) < 6:
        return render(
            request,
            "auth/register.html",
            {"error": "Password must be at least 6 characters."},
            status_code=400,
        )
    if db.query(User).filter(User.email == clean_email).first():
        return render(
            request,
            "auth/register.html",
            {"error": "An account with this email already exists."},
            status_code=400,
        )

    new_user = User(
        email=clean_email,
        full_name=full_name.strip(),
        password_hash=hash_password(password),
        role=role,
        phone=phone.strip(),
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    resp = RedirectResponse("/host" if role == "host" else "/", status_code=303)
    set_session_cookie(resp, new_user.id)
    rotate_csrf_cookie(request)
    return resp


@router.get("/login")
def login_page(request: Request, user: Optional[User] = Depends(get_current_user_optional)):
    if user:
        return RedirectResponse("/", status_code=303)
    return render(request, "auth/login.html")


@router.post("/login")
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    clean_email = email.strip().lower()
    user = db.query(User).filter(User.email == clean_email).first()
    if not user or not verify_password(password, user.password_hash):
        return render(
            request,
            "auth/login.html",
            {"error": "Invalid email or password."},
            status_code=401,
        )
    if not user.is_active:
        return render(
            request,
            "auth/login.html",
            {"error": "This account has been suspended. Contact support."},
            status_code=403,
        )

    target = "/admin" if user.role == "admin" else ("/host" if user.role == "host" else "/")
    resp = RedirectResponse(target, status_code=303)
    set_session_cookie(resp, user.id)
    rotate_csrf_cookie(request)
    return resp


@router.post("/logout")
def logout(request: Request):
    resp = RedirectResponse("/", status_code=303)
    clear_session_cookie(resp)
    rotate_csrf_cookie(request)
    return resp


@router.get("/account")
def account_page(
    request: Request,
    saved: Optional[str] = None,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    return render(
        request,
        "account.html",
        {"saved": bool(saved)},
        user=user,
        db=db,
    )


@router.post("/account")
def account_update(
    request: Request,
    full_name: str = Form(...),
    phone: str = Form(""),
    bio: str = Form(""),
    become_host: Optional[str] = Form(None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    changing_role = become_host == "1" and user.role == "guest"
    user.full_name = full_name.strip() or user.full_name
    user.phone = phone.strip()
    user.bio = bio.strip()
    if changing_role:
        user.role = "host"
        rotate_csrf_cookie(request)
    db.commit()
    return RedirectResponse("/account?saved=1", status_code=303)
