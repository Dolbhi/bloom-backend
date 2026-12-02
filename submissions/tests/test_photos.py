from io import BytesIO

from django.urls import reverse
from PIL import Image
from rest_framework.test import APITestCase

from core.images import variant_key
from core.storage import get_storage
from core.tests.factories import TempMediaMixin, make_moderator, make_submission, make_user


def image_bytes(width=1600, height=1200, colour=(30, 120, 60)):
    out = BytesIO()
    Image.new("RGB", (width, height), colour).save(out, format="JPEG")
    return out.getvalue()


def body(response):
    if not hasattr(response, "_bloom_body"):
        if getattr(response, "streaming", False):
            response._bloom_body = b"".join(response.streaming_content)
        else:
            response._bloom_body = response.content
    return response._bloom_body


def size_of(response):
    with Image.open(BytesIO(body(response))) as image:
        return image.size


class PhotoVariantTests(TempMediaMixin, APITestCase):
    def setUp(self):
        self.owner = make_user()
        self.sub = make_submission(user=self.owner, status="approved")
        self.key = f"submissions/{self.owner.id}/2026/11/photo.jpg"
        self.put_photo(self.key, image_bytes())
        self.sub.photo_key = self.key
        self.sub.save(update_fields=["photo_key"])
        self.url = reverse("photo-variant", args=[self.key])

    def get_photo(self, **params):
        return self.client.get(self.url, params, follow=True)

    def test_thumbnail_is_scaled_for_mobile_lists(self):
        res = self.get_photo(size="thumbnail")
        self.assertEqual(res.status_code, 200, body(res)[:200])
        self.assertEqual(res["Content-Type"], "image/jpeg")
        self.assertLessEqual(max(size_of(res)), 400)
        self.assertTrue(get_storage().exists(variant_key(self.key, "thumbnail")))

    def test_normal_is_scaled_for_full_screen(self):
        res = self.get_photo(size="normal")
        self.assertEqual(res.status_code, 200)
        self.assertLessEqual(max(size_of(res)), 1200)
        self.assertGreater(max(size_of(res)), 400)

    def test_default_is_normal(self):
        res = self.get_photo()
        self.assertLessEqual(max(size_of(res)), 1200)
        self.assertGreater(max(size_of(res)), 400)

    def test_original_is_untouched(self):
        res = self.get_photo(size="original")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(size_of(res), (1600, 1200))
        self.assertIn(self.key, res.redirect_chain[-1][0])

    def test_small_photo_is_not_upscaled(self):
        self.put_photo(self.key, image_bytes(200, 100))
        res = self.get_photo(size="thumbnail")
        self.assertEqual(size_of(res), (200, 100))

    def test_invalid_size_is_400(self):
        self.assertEqual(self.client.get(self.url, {"size": "huge"}).status_code, 400)

    def test_missing_photo_is_404(self):
        self.sub.photo_key = "submissions/0/missing.jpg"
        self.sub.save(update_fields=["photo_key"])
        res = self.client.get(reverse("photo-variant", args=["submissions/0/missing.jpg"]))
        self.assertEqual(res.status_code, 404)

    def test_pending_photo_only_for_owner_and_moderator(self):
        self.sub.status = "pending"
        self.sub.save(update_fields=["status"])
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_authenticate(make_user())
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_authenticate(make_moderator())
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_unsubmitted_upload_only_for_owner(self):
        key = f"submissions/{self.owner.id}/2026/11/preview.jpg"
        self.put_photo(key, image_bytes())
        url = reverse("photo-variant", args=[key])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_authenticate(make_user())
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_serializers_offer_both_sizes(self):
        res = self.client.get(f"/api/v1/submissions/{self.sub.id}")
        self.assertEqual(res.status_code, 200)
        self.assertIn("size=thumbnail", res.data["thumbnail_url"])
        self.assertIn("size=normal", res.data["photo_url"])
