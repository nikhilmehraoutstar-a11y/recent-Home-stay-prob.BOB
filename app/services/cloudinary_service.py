"""Cloudinary operations for listing photos."""

from io import BytesIO
from pathlib import Path
from typing import Any, Dict

from app.config import settings


class PhotoStorageError(RuntimeError):
    """Raised when Cloudinary is unavailable or rejects a photo operation."""


def _cloudinary_modules():
    # Import lazily so local browsing and tests without credentials do not require
    # an active Cloudinary connection (the SDK is installed in deployed builds).
    try:
        import cloudinary
        import cloudinary.uploader
    except ImportError as exc:  # pragma: no cover - deployment dependency guard
        raise PhotoStorageError("Cloudinary support is not installed.") from exc

    if not settings.cloudinary_is_configured:
        raise PhotoStorageError("Cloudinary photo storage is not configured.")

    cloudinary.config(
        cloud_name=settings.cloudinary_cloud_name,
        api_key=settings.cloudinary_api_key,
        api_secret=settings.cloudinary_api_secret,
        secure=True,
    )
    return cloudinary.uploader


def upload_photo(contents: bytes, filename: str) -> Dict[str, str]:
    """Upload photo bytes and return the delivery URL and immutable Cloudinary ID."""
    uploader = _cloudinary_modules()
    try:
        result: Dict[str, Any] = uploader.upload(
            BytesIO(contents),
            folder=settings.cloudinary_folder,
            resource_type="image",
            use_filename=False,
            unique_filename=True,
            filename_override=Path(filename).name,
        )
    except Exception as exc:
        raise PhotoStorageError("Cloudinary could not store the photo.") from exc

    secure_url = result.get("secure_url")
    public_id = result.get("public_id")
    if not secure_url or not public_id:
        raise PhotoStorageError("Cloudinary returned an incomplete photo record.")
    return {"url": str(secure_url), "public_id": str(public_id)}


def delete_photo(public_id: str) -> None:
    """Delete a Cloudinary photo by its stored public ID."""
    uploader = _cloudinary_modules()
    try:
        result = uploader.destroy(public_id, resource_type="image", invalidate=True)
    except Exception as exc:
        raise PhotoStorageError("Cloudinary could not delete the photo.") from exc

    if result.get("result") not in {"ok", "not found"}:
        raise PhotoStorageError("Cloudinary did not confirm photo deletion.")
