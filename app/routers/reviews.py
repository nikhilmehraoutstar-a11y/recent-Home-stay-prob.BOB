from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require_user
from app.database import get_db
from app.models import Booking, Review, User

router = APIRouter()


@router.post("/bookings/{booking_id}/review")
def create_review(
    booking_id: int,
    rating: int = Form(...),
    comment: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    booking = db.query(Booking).filter(Booking.id == booking_id, Booking.guest_id == user.id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.status not in ("confirmed", "completed") or (
        booking.payment_flow == "host_direct" and booking.status != "completed"
    ):
        raise HTTPException(status_code=400, detail="Only confirmed or completed stays can be reviewed.")
    if db.query(Review).filter(Review.booking_id == booking.id).first():
        return RedirectResponse(f"/listings/{booking.listing_id}", status_code=303)

    clamped_rating = max(1, min(5, rating))
    review = Review(
        booking_id=booking.id,
        listing_id=booking.listing_id,
        author_id=user.id,
        rating=clamped_rating,
        comment=comment.strip(),
    )
    db.add(review)
    db.commit()
    return RedirectResponse(f"/listings/{booking.listing_id}#reviews", status_code=303)
