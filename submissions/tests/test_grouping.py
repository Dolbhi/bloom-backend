from datetime import timedelta

from django.utils import timezone
from rest_framework.test import APITestCase

from core.tests.factories import TempMediaMixin, make_plant, make_submission, make_user
from submissions.models import Submission, SubmissionPhoto


class GroupedSubmissionTests(TempMediaMixin, APITestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_authenticate(self.user)
        self.plant = make_plant("Golden Wattle")
        self.lat, self.lng = -37.8136, 144.9631

    def photo(self, name):
        return self.put_photo(f"submissions/{self.user.id}/2026/12/{name}.jpg")

    def body(self, key, **over):
        data = {
            "plant_id": self.plant.id,
            "photo_key": key,
            "lat": self.lat,
            "lng": self.lng,
            "bloom_start": "2026-08-01",
            "bloom_end": "2026-09-30",
        }
        data.update(over)
        return {k: v for k, v in data.items() if v is not None}

    def existing(self, **over):
        return make_submission(
            plant=self.plant,
            lat=self.lat,
            lng=self.lng,
            status="approved",
            **over,
        )

    def test_nearby_same_plant_adds_photo_and_notifies(self):
        original = self.existing()
        original_photo = original.photo_key
        key = self.photo("second")

        res = self.client.post("/api/v1/submissions", self.body(key))

        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(str(res.data["id"]), str(original.id))
        self.assertTrue(res.data["grouped"])
        self.assertEqual(str(res.data["grouped_into"]), str(original.id))
        self.assertIn("added to the existing sighting", res.data["message"])
        self.assertEqual(Submission.objects.count(), 1)
        self.assertEqual(
            list(original.photos.order_by("position").values_list("photo_key", flat=True)),
            [original_photo, key],
        )
        # Grouping a photo is not a new sighting, so it does not add reputation.
        self.user.refresh_from_db()
        self.assertEqual(self.user.reputation, 0)

    def test_grouped_photo_is_public(self):
        self.existing()
        key = self.photo("public")
        self.client.post("/api/v1/submissions", self.body(key))

        self.client.force_authenticate(None)
        res = self.client.get(f"/api/v1/photos/{key}", {"size": "original"})
        self.assertEqual(res.status_code, 302)

    def test_new_plant_name_uses_same_duplicate_criteria(self):
        original = self.existing()
        key = self.photo("new-name")

        res = self.client.post(
            "/api/v1/submissions",
            self.body(key, plant_id=None, new_plant_name="golden wattle", lat=self.lat + 0.00005,
                      lng=self.lng - 0.00005),
        )

        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(str(res.data["id"]), str(original.id))
        self.assertTrue(res.data["grouped"])
        self.assertEqual(Submission.objects.count(), 1)

    def test_different_name_or_far_away_creates_a_new_sighting(self):
        self.existing()
        far = self.client.post(
            "/api/v1/submissions",
            self.body(self.photo("far"), lat=self.lat + 0.0002),
        )
        other = self.client.post(
            "/api/v1/submissions",
            self.body(self.photo("other"), plant_id=None, new_plant_name="Silver Wattle"),
        )

        self.assertEqual(far.status_code, 201, far.data)
        self.assertFalse(far.data["grouped"])
        self.assertIsNone(far.data["grouped_into"])
        self.assertIsNone(far.data["message"])
        self.assertEqual(other.status_code, 201, other.data)
        self.assertFalse(other.data["grouped"])
        self.assertEqual(Submission.objects.count(), 3)

    def test_oldest_matching_sighting_wins(self):
        first = self.existing()
        second = self.existing()
        now = timezone.now()
        Submission.objects.filter(pk=first.pk).update(created_at=now - timedelta(days=2))
        Submission.objects.filter(pk=second.pk).update(created_at=now - timedelta(days=1))

        res = self.client.post("/api/v1/submissions", self.body(self.photo("oldest")))

        self.assertEqual(str(res.data["id"]), str(first.id))
        self.assertEqual(first.photos.count(), 2)
        self.assertEqual(second.photos.count(), 0)

    def test_each_photo_is_traced_separately(self):
        original = self.existing()
        second = self.photo("second")
        third = self.photo("third")
        far = self.photo("far")

        first_res = self.client.post("/api/v1/submissions", self.body(second))
        second_res = self.client.post("/api/v1/submissions", self.body(third))
        far_res = self.client.post("/api/v1/submissions", self.body(far, lat=self.lat + 0.01))

        self.assertEqual(str(first_res.data["id"]), str(original.id))
        self.assertEqual(str(second_res.data["id"]), str(original.id))
        self.assertTrue(first_res.data["grouped"])
        self.assertTrue(second_res.data["grouped"])
        self.assertFalse(far_res.data["grouped"])
        self.assertEqual(original.photos.count(), 3)
        self.assertEqual(Submission.objects.count(), 2)

    def test_detail_lists_all_grouped_photos(self):
        original = self.existing()
        key = self.photo("detail")
        self.client.post("/api/v1/submissions", self.body(key))

        self.client.force_authenticate(None)
        res = self.client.get(f"/api/v1/submissions/{original.id}")

        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(len(res.data["photos"]), 2)
        self.assertIn("size=normal", res.data["photos"][1]["photo_url"])
        self.assertIn("size=thumbnail", res.data["photos"][1]["thumbnail_url"])
