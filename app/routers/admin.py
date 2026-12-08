from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session, joinedload

from app.auth import require_admin
from app.database import get_db
from app.models import Booking, Listing, User
from app.templating import render

router = APIRouter(prefix="/admin")


@router.get("")
def admin_dashboard(
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    users = db.query(User).order_by(User.created_at.desc()).all()
    listings = (
        db.query(Listing)
        .options(joinedload(Listing.host))
        .order_by(Listing.created_at.desc())
        .all()
    )
    bookings = (
        db.query(Booking)
        .options(joinedload(Booking.listing), joinedload(Booking.guest))
        .order_by(Booking.created_at.desc())
        .all()
    )

    paid_bookings = [
        b for b in bookings
        if b.payment_flow == "legacy_checkout"
        and b.payment_status in ("paid", "mock_paid")
        and b.status not in ("cancelled", "declined", "rejected")
    ]
    gross_volume_cents = sum(b.total_cents for b in paid_bookings)
    platform_fee_cents = sum(b.service_fee_cents for b in paid_bookings)
    taxes_collected_cents = sum(b.tax_cents for b in paid_bookings)

    return render(
        request,
        "admin/dashboard.html",
        {
            "users": users,
            "listings": listings,
            "bookings": bookings[:30],
            "gross_volume_cents": gross_volume_cents,
            "platform_fee_cents": platform_fee_cents,
            "taxes_collected_cents": taxes_collected_cents,
            "total_bookings": len(bookings),
        },
        user=user,
        db=db,
    )


@router.post("/listings/{listing_id}/status")
def set_listing_status(
    listing_id: int,
    status: str = Form(...),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if status not in ("active", "pending", "suspended"):
        raise HTTPException(status_code=400, detail="Invalid status.")
    listing = db.query(Listing).filter(Listing.id == listing_id).first()
    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found.")
    listing.status = status
    db.commit()
    return RedirectResponse("/admin", status_code=303)


@router.post("/users/{target_user_id}/toggle-active")
def toggle_user_active(
    target_user_id: int,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    target = db.query(User).filter(User.id == target_user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    if target.id == user.id:
        return RedirectResponse("/admin", status_code=303)
    target.is_active = not target.is_active
    db.commit()
    return RedirectResponse("/admin", status_code=303)
