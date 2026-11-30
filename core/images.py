"""Resize uploaded photos for mobile: small thumbnails for lists, normal for full-screen."""
from io import BytesIO

from django.conf import settings
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
except ImportError:  # HEIC uploads still work, they just can't be resized
    pass
else:
    register_heif_opener()

VARIANT_SIZES = ("thumbnail", "normal")
VARIANT_ORIGINAL = "original"


def variant_key(key, size):
    """Where the resized version lives, e.g. submissions/1/2026/11/ab.jpg -> .../ab.thumbnail.jpg."""
    folder, sep, name = key.rpartition("/")
    stem, dot, _ = name.rpartition(".")
    if not dot:
        stem = name
    return f"{folder}{sep}{stem}.{size}.jpg"


def resize_photo(data, max_px):
    """Return JPEG bytes scaled down to fit inside max_px × max_px. Never upscales."""
    with Image.open(BytesIO(data)) as image:
        image = ImageOps.exif_transpose(image)
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        image.thumbnail((max_px, max_px), Image.LANCZOS)
        out = BytesIO()
        image.save(out, format="JPEG", quality=settings.PHOTO_JPEG_QUALITY, optimize=True)
        return out.getvalue()
