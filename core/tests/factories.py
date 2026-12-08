"""Tiny helpers to build test data. Not a test module itself."""
import shutil
import tempfile
from datetime import timedelta
from io import BytesIO
from itertools import count

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from core.choices import ExternalSource, PlantStatus, SubmissionStatus
from core.params import point
from core.storage import get_storage
from plants.models import Plant
from specimens.models import ExternalSighting
from submissions.models import Submission

_n = count(1)
MELBOURNE = (-37.8136, 144.9631)


def make_image_bytes(fmt="JPEG", size=(32, 32), color=(90, 140, 70), exif=None, text=None):
    """Build a real image so upload validation accepts it."""
    from PIL import Image, PngImagePlugin

    if fmt == "HEIF":
        import pillow_heif

        pillow_heif.register_heif_opener()

    image = Image.new("RGB", size, color)
    out = BytesIO()
    options = {}
    if exif is not None:
        options["exif"] = exif
    if text is not None:
        pnginfo = PngImagePlugin.PngInfo()
        for name, value in text.items():
            pnginfo.add_text(name, value)
        options["pnginfo"] = pnginfo
    image.save(out, format=fmt, **options)
    return out.getvalue()


def image_bytes_for_key(key):
    ext = key.rsplit(".", 1)[-1].lower()
    fmt = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "heic": "HEIF", "heif": "HEIF"}.get(ext, "JPEG")
    return make_image_bytes(fmt)


def make_user(**extra):
    n = next(_n)
    extra.setdefault("display_name", f"User {n}")
    extra.setdefault("is_email_verified", True)
    return get_user_model().objects.create_user(email=f"user{n}@example.com", password="pw-not-used-1234", **extra)


def make_moderator(**extra):
    return make_user(role="moderator", **extra)


def make_plant(name="Golden Wattle", scientific=None, status=PlantStatus.APPROVED, **extra):
    return Plant.objects.create(common_name=name, scientific_name=scientific, status=status, **extra)


def make_submission(user=None, plant=None, lat=MELBOURNE[0], lng=MELBOURNE[1], start=None, end=None,
                    status=SubmissionStatus.APPROVED, **extra):
    today = timezone.localdate()
    start = start or today - timedelta(days=5)
    end = end or start + timedelta(days=30)
    return Submission.objects.create(
        user=user or make_user(),
        plant=plant or make_plant(),
        location=point(lat, lng),
        bloom_start=start,
        bloom_end=end,
        status=status,
        photo_key=extra.pop("photo_key", "submissions/0/test.jpg"),
        **extra,
    )


def make_external_sighting(plant=None, lat=MELBOURNE[0], lng=MELBOURNE[1], start=None, end=None,
                           observed_at=None, **extra):
    """An imported (iNaturalist) sighting. Saving links it to a specimen."""
    today = timezone.localdate()
    start = start or today - timedelta(days=5)
    end = end or start + timedelta(days=30)
    n = next(_n)
    extra.setdefault("source", ExternalSource.INATURALIST)
    extra.setdefault("source_id", str(n))
    extra.setdefault("source_url", f"https://www.inaturalist.org/observations/{n}")
    extra.setdefault("photo_key", f"external/inaturalist/{n}.jpg")
    extra.setdefault("photo_license", "cc-by")
    extra.setdefault("photo_attribution", f"(c) Observer {n}, some rights reserved (CC BY)")
    return ExternalSighting.objects.create(
        plant=plant or make_plant(),
        location=point(lat, lng),
        observed_at=observed_at or timezone.now() - timedelta(days=5),
        bloom_start=start,
        bloom_end=end,
        **extra,
    )


class TempMediaMixin:
    """Points local photo storage at a temp folder for the test class."""

    @classmethod
    def setUpClass(cls):
        cls._media = tempfile.mkdtemp()
        cls._media_override = override_settings(MEDIA_ROOT=cls._media, PHOTO_STORAGE="local")
        cls._media_override.enable()
        get_storage.cache_clear()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._media_override.disable()
        get_storage.cache_clear()
        shutil.rmtree(cls._media, ignore_errors=True)

    def put_photo(self, key, data=None):
        if data is None:
            data = image_bytes_for_key(key)
        path = get_storage().path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key
