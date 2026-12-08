from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app.auth import require_user
from app.database import get_db
from app.models import Listing, Message, User
from app.templating import render

router = APIRouter(prefix="/messages")


@router.get("")
def inbox(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    msgs = (
        db.query(Message)
        .options(joinedload(Message.sender), joinedload(Message.recipient), joinedload(Message.listing))
        .filter(or_(Message.sender_id == user.id, Message.recipient_id == user.id))
        .order_by(Message.created_at.desc())
        .all()
    )

    threads: Dict[int, Dict] = {}
    for m in msgs:
        other = m.recipient if m.sender_id == user.id else m.sender
        if other.id not in threads:
            threads[other.id] = {
                "other": other,
                "last_message": m,
                "unread": 0,
            }
        if m.recipient_id == user.id and not m.is_read:
            threads[other.id]["unread"] += 1

    return render(
        request,
        "messages/inbox.html",
        {"threads": list(threads.values())},
        user=user,
        db=db,
    )


@router.get("/{other_user_id}")
def thread_view(
    other_user_id: int,
    request: Request,
    listing_id: Optional[int] = None,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    other = db.query(User).filter(User.id == other_user_id).first()
    if not other or other.id == user.id:
        raise HTTPException(status_code=404, detail="User not found.")

    msgs = (
        db.query(Message)
        .options(joinedload(Message.sender), joinedload(Message.listing))
        .filter(
            or_(
                (Message.sender_id == user.id) & (Message.recipient_id == other.id),
                (Message.sender_id == other.id) & (Message.recipient_id == user.id),
            )
        )
        .order_by(Message.created_at.asc())
        .all()
    )

    listing = db.query(Listing).filter(Listing.id == listing_id).first() if listing_id else None

    return render(
        request,
        "messages/thread.html",
        {"other": other, "messages": msgs, "listing": listing},
        user=user,
        db=db,
    )


@router.post("/{other_user_id}/read")
def mark_thread_read(
    other_user_id: int,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    other = db.query(User).filter(User.id == other_user_id).first()
    if not other or other.id == user.id:
        raise HTTPException(status_code=404, detail="User not found.")

    unread = (
        db.query(Message)
        .filter(
            Message.sender_id == other.id,
            Message.recipient_id == user.id,
            Message.is_read == False,
        )
        .all()
    )
    for message in unread:
        message.is_read = True
    if unread:
        db.commit()

    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JSONResponse({"status": "read", "updated": len(unread)})
    return RedirectResponse(f"/messages/{other.id}", status_code=303)


@router.post("/send")
def send_message(
    recipient_id: int = Form(...),
    body: str = Form(...),
    listing_id: Optional[int] = Form(None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    recipient = db.query(User).filter(User.id == recipient_id).first()
    if not recipient or recipient.id == user.id:
        raise HTTPException(status_code=404, detail="Recipient not found.")
    text = body.strip()
    if not text:
        return RedirectResponse(f"/messages/{recipient_id}", status_code=303)

    msg = Message(
        sender_id=user.id,
        recipient_id=recipient.id,
        listing_id=listing_id if listing_id else None,
        body=text,
    )
    db.add(msg)
    db.commit()

    suffix = f"?listing_id={listing_id}" if listing_id else ""
    return RedirectResponse(f"/messages/{recipient_id}{suffix}", status_code=303)
