from datetime import datetime, timedelta, timezone
import hmac
import secrets
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.csrf import rotate_csrf_cookie
from app.auth import (
    clear_session_cookie,
    get_current_user_optional,
    hash_password,
    hash_password_reset_code,
    require_user,
    set_session_cookie,
    verify_password,
)
from app.database import get_db
from app.models import PasswordResetCode, User
from app.services.email_service import send_email
from app.templating import render

router = APIRouter()

PASSWORD_RESET_CODE_LENGTH = 8
PASSWORD_RESET_CODE_LIFETIME = timedelta(minutes=10)
PASSWORD_RESET_REQUEST_COOLDOWN = timedelta(seconds=60)
PASSWORD_RESET_MAX_REQUESTS_PER_HOUR = 5
PASSWORD_RESET_MAX_ATTEMPTS = 5


def _utc_now_naive() -> datetime:
    """Return UTC wall time for timestamp columns stored without timezone metadata."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _reset_code_error(request: Request, email: str, message: str):
    return render(
        request,
        "auth/reset_password.html",
        {"email": email, "error": message},
        status_code=400,
    )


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
def login_page(
    request: Request,
    password_reset: Optional[str] = None,
    user: Optional[User] = Depends(get_current_user_optional),
):
    if user:
        return RedirectResponse("/", status_code=303)
    return render(request, "auth/login.html", {"password_reset": password_reset == "1"})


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


@router.get("/forgot-password")
def forgot_password_page(request: Request):
    return render(request, "auth/forgot_password.html")


@router.post("/forgot-password")
def forgot_password_submit(
    request: Request,
    background_tasks: BackgroundTasks,
    email: str = Form(...),
    db: Session = Depends(get_db),
):
    clean_email = email.strip().lower()
    user = db.query(User).filter(User.email == clean_email, User.is_active.is_(True)).first()

    if user:
        now = _utc_now_naive()
        one_hour_ago = now - timedelta(hours=1)
        cooldown_start = now - PASSWORD_RESET_REQUEST_COOLDOWN

        # Keep only a day's reset history per account; older rows have no security value.
        db.query(PasswordResetCode).filter(
            PasswordResetCode.user_id == user.id,
            PasswordResetCode.created_at < now - timedelta(days=1),
        ).delete(synchronize_session=False)

        recent_requests = db.query(PasswordResetCode).filter(
            PasswordResetCode.user_id == user.id,
            PasswordResetCode.created_at >= one_hour_ago,
        ).count()
        recently_requested = db.query(PasswordResetCode).filter(
            PasswordResetCode.user_id == user.id,
            PasswordResetCode.created_at >= cooldown_start,
        ).first()

        if recent_requests < PASSWORD_RESET_MAX_REQUESTS_PER_HOUR and not recently_requested:
            # A newly issued code invalidates all earlier unused codes for this account.
            db.query(PasswordResetCode).filter(
                PasswordResetCode.user_id == user.id,
                PasswordResetCode.consumed_at.is_(None),
            ).update(
                {PasswordResetCode.consumed_at: now},
                synchronize_session=False,
            )

            code = f"{secrets.randbelow(10 ** PASSWORD_RESET_CODE_LENGTH):0{PASSWORD_RESET_CODE_LENGTH}d}"
            reset_record = PasswordResetCode(
                user_id=user.id,
                code_hash=hash_password_reset_code(user.id, code),
                created_at=now,
                expires_at=now + PASSWORD_RESET_CODE_LIFETIME,
            )
            db.add(reset_record)
            db.commit()

            body = (
                "We received a request to reset your StayLocal password.\n\n"
                f"Your one-time password reset code is: {code}\n\n"
                "This code expires in 10 minutes and can only be used once. "
                "You have a limited number of attempts to enter it.\n\n"
                "If you did not request this, you can safely ignore this email. "
                "Your password will not change unless the code is used.\n\n"
                "StayLocal Support"
            )
            background_tasks.add_task(
                send_email,
                user.email,
                "Your StayLocal password reset code",
                body,
            )
        else:
            db.commit()

    # Deliberately identical for known, unknown, and inactive accounts.
    return render(
        request,
        "auth/reset_password.html",
        {
            "email": clean_email,
            "message": "If an account exists for this email, you’ll receive a reset code shortly. "
                       "Check your inbox and spam folder.",
        },
    )


@router.post("/reset-password")
def reset_password_submit(
    request: Request,
    background_tasks: BackgroundTasks,
    email: str = Form(...),
    code: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    db: Session = Depends(get_db),
):
    clean_email = email.strip().lower()
    clean_code = code.strip()

    if len(password) < 6:
        return _reset_code_error(request, clean_email, "Password must be at least 6 characters.")
    if password != confirm_password:
        return _reset_code_error(request, clean_email, "The passwords do not match.")
    if len(clean_code) != PASSWORD_RESET_CODE_LENGTH or not clean_code.isdigit():
        return _reset_code_error(request, clean_email, "That code is invalid or expired. Request a new code and try again.")

    user = db.query(User).filter(User.email == clean_email, User.is_active.is_(True)).first()
    if not user:
        return _reset_code_error(request, clean_email, "That code is invalid or expired. Request a new code and try again.")

    reset_record = db.query(PasswordResetCode).filter(
        PasswordResetCode.user_id == user.id,
        PasswordResetCode.consumed_at.is_(None),
    ).order_by(PasswordResetCode.created_at.desc()).first()
    now = _utc_now_naive()

    if (
        not reset_record
        or reset_record.expires_at <= now
        or reset_record.failed_attempts >= PASSWORD_RESET_MAX_ATTEMPTS
    ):
        if reset_record and reset_record.failed_attempts >= PASSWORD_RESET_MAX_ATTEMPTS:
            reset_record.consumed_at = now
            db.commit()
        return _reset_code_error(request, clean_email, "That code is invalid or expired. Request a new code and try again.")

    expected_hash = hash_password_reset_code(user.id, clean_code)
    if not hmac.compare_digest(expected_hash, reset_record.code_hash):
        reset_record.failed_attempts += 1
        if reset_record.failed_attempts >= PASSWORD_RESET_MAX_ATTEMPTS:
            reset_record.consumed_at = now
        db.commit()
        return _reset_code_error(request, clean_email, "That code is invalid or expired. Request a new code and try again.")

    user.password_hash = hash_password(password)
    reset_record.consumed_at = now
    # Consume any other unused reset records for this account as a precaution.
    db.query(PasswordResetCode).filter(
        PasswordResetCode.user_id == user.id,
        PasswordResetCode.id != reset_record.id,
        PasswordResetCode.consumed_at.is_(None),
    ).update(
        {PasswordResetCode.consumed_at: now},
        synchronize_session=False,
    )
    db.commit()
    background_tasks.add_task(
        send_email,
        user.email,
        "Your StayLocal password was changed",
        "Your StayLocal password has been reset. If you did not make this change, "
        "please contact StayLocal support.",
    )
    return RedirectResponse("/login?password_reset=1", status_code=303)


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
