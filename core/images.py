"""Validate uploaded photos and strip privacy-sensitive metadata.

The upload key carries the content type the client asked for (`.jpg`, `.png`, `.heic`),
but a key is only a promise. Before a submission is accepted we decode the real bytes,
check that the actual format matches the key, enforce the byte/dimension/pixel limits,
then re-encode from raw pixels. Re-encoding drops EXIF/GPS/XMP/PNG text and any other
ancillary chunks, while `ImageOps.exif_transpose` applies the orientation first so the
photo still looks right after the EXIF tag is gone.
"""
from io import BytesIO

from django.conf import settings
from PIL import Image, ImageOps, UnidentifiedImageError

import pillow_heif

pillow_heif.register_heif_opener()

# Extension on the server-issued key -> format Pillow must report for the real bytes.
FORMAT_BY_EXTENSION = {
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "png": "PNG",
    "heic": "HEIF",
    "heif": "HEIF",
}

_JPEG_QUALITY = 90
_HEIF_QUALITY = 90


class ImageValidationError(ValueError):
    """Invalid photo. The message is safe to show to the client."""


def validate_and_scrub(data, key):
    """Return clean image bytes for `key`, or raise ImageValidationError.

    The result is always a fresh encode from pixels, so no EXIF/GPS/XMP/text metadata
    survives even when the source had it.
    """
    expected_format = FORMAT_BY_EXTENSION.get(key.rsplit(".", 1)[-1].lower())
    if expected_format is None:
        raise ImageValidationError("Unsupported photo type.")

    width, height, actual_format = _inspect(data, expected_format)
    _check_dimensions(width, height)

    with Image.open(BytesIO(data)) as source:
        source.load()
        oriented = ImageOps.exif_transpose(source)
        clean = _without_metadata(oriented, actual_format)

    out = BytesIO()
    if actual_format == "JPEG":
        clean.save(out, format="JPEG", quality=_JPEG_QUALITY)
    elif actual_format == "PNG":
        clean.save(out, format="PNG")
    else:
        clean.save(out, format="HEIF", quality=_HEIF_QUALITY)
    return out.getvalue()


def _inspect(data, expected_format):
    try:
        with Image.open(BytesIO(data)) as probe:
            actual_format = probe.format
            width, height = probe.size
            probe.verify()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
        raise ImageValidationError("Photo is not a valid image.") from exc

    if actual_format != expected_format:
        raise ImageValidationError("Photo format does not match its upload key.")
    if width < 1 or height < 1:
        raise ImageValidationError("Photo has invalid dimensions.")
    return width, height, actual_format


def _check_dimensions(width, height):
    if max(width, height) > settings.PHOTO_MAX_DIMENSION:
        raise ImageValidationError(
            f"Photo dimensions must be at most {settings.PHOTO_MAX_DIMENSION}px."
        )
    if width * height > settings.PHOTO_MAX_PIXELS:
        raise ImageValidationError("Photo has too many pixels.")


def _without_metadata(image, image_format):
    """Build a new image from pixel data so the source `info`/EXIF cannot leak through."""
    if image_format == "JPEG":
        image = _to_rgb(image)
    elif image_format == "HEIF":
        image = _to_rgb(image)
    elif image.mode in ("P", "PA"):
        image = image.convert("RGBA")
    elif image.mode not in ("RGB", "RGBA", "L", "LA"):
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
    return Image.frombytes(image.mode, image.size, image.tobytes())


def _to_rgb(image):
    """Flatten transparency onto white; JPEG/HEIC cannot store an alpha channel."""
    if image.mode == "RGB":
        return image
    if "A" in image.getbands() or "transparency" in image.info:
        background = Image.new("RGB", image.size, (255, 255, 255))
        rgba = image.convert("RGBA")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")
