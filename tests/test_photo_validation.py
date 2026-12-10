"""Focused tests for listing photo validation and automatic image resizing."""

from io import BytesIO

from PIL import Image

from app.services.photo_validation import validate_photo


def test_validate_photo_downsamples_large_image_and_preserves_aspect_ratio(monkeypatch):
    # Use a small test image with a patched pixel cap to exercise the same path
    # as a high-resolution phone photo without allocating tens of millions of pixels.
    from app.services import photo_validation

    monkeypatch.setattr(photo_validation, "MAX_IMAGE_PIXELS", 10_000)

    original = Image.new("RGB", (200, 100), color=(30, 90, 70))
    source = BytesIO()
    original.save(source, format="JPEG", quality=95)

    optimized_bytes = validate_photo(source.getvalue(), "high-resolution.jpg")

    with Image.open(BytesIO(optimized_bytes)) as optimized:
        assert optimized.width * optimized.height <= 10_000
        assert optimized.size != (200, 100)
        assert abs((optimized.width / optimized.height) - 2.0) < 0.03
