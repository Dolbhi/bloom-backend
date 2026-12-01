from io import BytesIO

from django.test import SimpleTestCase, override_settings
from PIL import Image

from core.images import ImageValidationError, validate_and_scrub
from core.tests.factories import make_image_bytes

KEY = "submissions/1/2026/11/photo"


def open_bytes(data):
    return Image.open(BytesIO(data))


class ValidateAndScrubTests(SimpleTestCase):
    def test_valid_jpeg_is_accepted_and_metadata_removed(self):
        exif = Image.Exif()
        exif[0x010F] = "SecretCam"
        exif[0x0131] = "secret-software"
        data = make_image_bytes(exif=exif)

        cleaned = validate_and_scrub(data, f"{KEY}.jpg")

        with open_bytes(cleaned) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertNotIn(0x010F, image.getexif())
            self.assertNotIn(0x0131, image.getexif())
            self.assertNotIn("exif", image.info)

    def test_rejects_real_format_that_does_not_match_key(self):
        png = make_image_bytes(fmt="PNG")
        with self.assertRaises(ImageValidationError):
            validate_and_scrub(png, f"{KEY}.jpg")

    def test_rejects_non_image_bytes(self):
        with self.assertRaises(ImageValidationError):
            validate_and_scrub(b"definitely not an image", f"{KEY}.jpg")

    def test_rejects_unknown_key_extension(self):
        with self.assertRaises(ImageValidationError):
            validate_and_scrub(make_image_bytes(), f"{KEY}.gif")

    @override_settings(PHOTO_MAX_DIMENSION=100)
    def test_rejects_oversized_dimension(self):
        data = make_image_bytes(size=(101, 10))
        with self.assertRaises(ImageValidationError):
            validate_and_scrub(data, f"{KEY}.jpg")

    @override_settings(PHOTO_MAX_PIXELS=100)
    def test_rejects_too_many_pixels(self):
        data = make_image_bytes(size=(11, 10))
        with self.assertRaises(ImageValidationError):
            validate_and_scrub(data, f"{KEY}.jpg")

    def test_applies_orientation_before_stripping(self):
        exif = Image.Exif()
        exif[0x0112] = 6
        data = make_image_bytes(size=(8, 4), exif=exif)

        cleaned = validate_and_scrub(data, f"{KEY}.jpg")

        with open_bytes(cleaned) as image:
            self.assertEqual(image.size, (4, 8))
            self.assertNotIn(0x0112, image.getexif())

    def test_strips_png_text_chunks(self):
        data = make_image_bytes(fmt="PNG", text={"Author": "Secret Person"})

        cleaned = validate_and_scrub(data, f"{KEY}.png")

        with open_bytes(cleaned) as image:
            self.assertEqual(image.format, "PNG")
            self.assertNotIn("Author", image.info)
            self.assertNotIn("exif", image.info)

    def test_heic_is_accepted_and_metadata_removed(self):
        exif = Image.Exif()
        exif[0x010F] = "SecretCam"
        data = make_image_bytes(fmt="HEIF", exif=exif)

        cleaned = validate_and_scrub(data, f"{KEY}.heic")

        with open_bytes(cleaned) as image:
            self.assertEqual(image.format, "HEIF")
            self.assertNotIn(0x010F, image.getexif())
