from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from config.settings import validate_photo_storage
from core.storage import LocalStorage, content_type_for_key
from core.tests.factories import TempMediaMixin

KEY = "submissions/1/2026/11/photo.jpg"


class LocalStorageReadWriteTests(TempMediaMixin, SimpleTestCase):
    def test_read_write_round_trip(self):
        storage = LocalStorage()

        storage.write(KEY, b"image-bytes", content_type="image/jpeg")

        self.assertTrue(storage.exists(KEY))
        self.assertEqual(storage.size(KEY), len(b"image-bytes"))
        self.assertEqual(storage.read(KEY), b"image-bytes")

    def test_write_creates_parent_directories(self):
        storage = LocalStorage()
        nested = "submissions/2/2027/01/deep/photo.png"

        storage.write(nested, b"data")

        self.assertEqual(storage.read(nested), b"data")


class ContentTypeForKeyTests(SimpleTestCase):
    def test_maps_allowed_extensions(self):
        self.assertEqual(content_type_for_key("submissions/1/a.jpg"), "image/jpeg")
        self.assertEqual(content_type_for_key("submissions/1/a.png"), "image/png")
        self.assertEqual(content_type_for_key("submissions/1/a.heic"), "image/heic")

    def test_unknown_extension_is_none(self):
        self.assertIsNone(content_type_for_key("submissions/1/a.gif"))


class PhotoStorageConfigurationTests(SimpleTestCase):
    def test_production_requires_s3_storage(self):
        with self.assertRaises(ImproperlyConfigured):
            validate_photo_storage("local", debug=False)

    def test_rejects_unknown_storage_backend(self):
        with self.assertRaises(ImproperlyConfigured):
            validate_photo_storage("cloud", debug=True)
