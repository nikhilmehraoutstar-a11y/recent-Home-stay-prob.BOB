"""Validation and request-size limits for property image uploads."""

from io import BytesIO
from pathlib import Path
import warnings

from PIL import Image, ImageSequence, UnidentifiedImageError


MAX_PHOTO_BYTES = 8 * 1024 * 1024
MAX_PHOTOS_PER_LISTING = 5
MAX_UPLOAD_REQUEST_BYTES = 27 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000

_EXTENSION_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
    ".gif": "GIF",
}


class PhotoValidationError(ValueError):
    """A user supplied photo does not meet the accepted image rules."""


def _resize_within_pixel_limit(image: Image.Image) -> Image.Image:
    """Downsample an already-decoded image when it exceeds the storage pixel cap."""
    pixel_count = image.width * image.height
    if pixel_count <= MAX_IMAGE_PIXELS:
        return image.copy()

    scale = (MAX_IMAGE_PIXELS / float(pixel_count)) ** 0.5
    target_size = (
        max(1, int(image.width * scale)),
        max(1, int(image.height * scale)),
    )
    return image.resize(target_size, resample=Image.Resampling.LANCZOS)


def validate_photo(contents: bytes, filename: str) -> bytes:
    """Validate, decode, and re-encode a raster image without embedded metadata."""
    extension = Path(filename).suffix.lower()
    expected_format = _EXTENSION_FORMATS.get(extension)
    if expected_format is None:
        raise PhotoValidationError("Photo type is not supported. Use JPG, PNG, WebP, or GIF. SVG files are not accepted.")
    if not contents:
        raise PhotoValidationError("The selected photo is empty.")
    if len(contents) > MAX_PHOTO_BYTES:
        raise PhotoValidationError("Each photo must be 8 MB or smaller.")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(contents)) as image:
                if image.format != expected_format:
                    raise PhotoValidationError("The photo content does not match its file extension.")
                image.verify()
            # verify() checks container structure; load() also decodes pixel data.
            with Image.open(BytesIO(contents)) as image:
                if image.format != expected_format:
                    raise PhotoValidationError("The photo content does not match its file extension.")
                image.load()
                image_format = image.format
                options = {}
                if image_format in {"GIF", "WEBP"} and getattr(image, "is_animated", False):
                    frames = [frame.copy() for frame in ImageSequence.Iterator(image)]
                    for frame in frames:
                        frame.info.clear()
                    options.update(
                        save_all=True,
                        append_images=frames[1:],
                        duration=[frame.info.get("duration", image.info.get("duration", 100)) for frame in frames],
                        loop=image.info.get("loop", 0),
                    )
                else:
                    frames = [image.copy()]
                for index, frame in enumerate(frames):
                    frame.info.clear()
                    if frame.width * frame.height > MAX_IMAGE_PIXELS:
                        frames[index] = _resize_within_pixel_limit(frame)
                if image_format == "JPEG" and frames[0].mode not in {"RGB", "L", "CMYK"}:
                    frames = [frame.convert("RGB") for frame in frames]
                    if options:
                        options["append_images"] = frames[1:]
                if image_format == "JPEG":
                    options.update(quality=90, optimize=True)
                elif image_format == "PNG":
                    options.update(optimize=True)
                elif image_format == "WEBP":
                    options.update(quality=90)
                cleaned = BytesIO()
                frames[0].save(cleaned, format=image_format, **options)
                return cleaned.getvalue()
    except PhotoValidationError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise PhotoValidationError("The selected file is not a valid, readable image.") from exc
