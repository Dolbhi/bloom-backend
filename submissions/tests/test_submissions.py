from datetime import date, timedelta
from io import BytesIO

from django.conf import settings
from django.test import override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APITestCase

from core.storage import get_storage
from core.tests.factories import (
    TempMediaMixin,
    make_image_bytes,
    make_moderator,
    make_plant,
    make_submission,
    make_user,
)
from moderation.models import ReputationEvent
from plants.models import Plant
from submissions.models import Submission, SubmissionPhoto, SubmissionReport


class UploadTests(TempMediaMixin, APITestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_authenticate(self.user)

    def test_presign_then_put(self):
        res = self.client.post("/api/v1/uploads/presign", {"content_type": "image/jpeg", "size_bytes": 1000})
        self.assertEqual(res.status_code, 201, res.data)
        self.assertTrue(res.data["photo_key"].startswith(f"submissions/{self.user.id}/"))
        self.assertEqual(res.data["method"], "PUT")
        put = self.client.generic("PUT", res.data["upload_url"], b"\xff\xd8\xffdata", content_type="image/jpeg")
        self.assertEqual(put.status_code, 200)
        photo = self.client.get(f"/media/{res.data['photo_key']}")
        self.assertEqual(photo.status_code, 200)

    def test_put_with_bad_token_is_403(self):
        put = self.client.generic("PUT", "/api/v1/uploads/local/forged", b"x", content_type="image/jpeg")
        self.assertEqual(put.status_code, 403)

    def test_presign_validation(self):
        self.assertEqual(self.client.post("/api/v1/uploads/presign", {"content_type": "image/gif", "size_bytes": 10}).status_code, 400)
        self.assertEqual(self.client.post("/api/v1/uploads/presign", {"content_type": "image/png", "size_bytes": 50 * 1024 * 1024}).status_code, 400)

    def test_presign_needs_login(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.post("/api/v1/uploads/presign", {"content_type": "image/png", "size_bytes": 10}).status_code, 401)

    def test_presign_is_throttled(self):
        responses = [
            self.client.post("/api/v1/uploads/presign", {"content_type": "image/jpeg", "size_bytes": 1000})
            for _ in range(31)
        ]
        self.assertTrue(all(response.status_code == 201 for response in responses[:30]))
        self.assertEqual(responses[30].status_code, 429)

    def test_presign_rejects_unverified_user(self):
        self.client.force_authenticate(make_user(is_email_verified=False))
        res = self.client.post("/api/v1/uploads/presign", {"content_type": "image/png", "size_bytes": 10})
        self.assertEqual(res.status_code, 403)


class CreateSubmissionTests(TempMediaMixin, APITestCase):
    def setUp(self):
        self.user = make_user()
        self.plant = make_plant()
        self.client.force_authenticate(self.user)
        self.key = self.put_photo(f"submissions/{self.user.id}/2026/11/abc.jpg")

    def body(self, **over):
        data = {"plant_id": self.plant.id, "photo_key": self.key, "lat": -37.88, "lng": 145.06,
                "bloom_start": "2026-08-01", "bloom_end": "2026-09-30", "description": "By the station"}
        data.update(over)
        return {k: v for k, v in data.items() if v is not None}

    def test_create_with_existing_plant(self):
        res = self.client.post("/api/v1/submissions", self.body())
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["status"], "approved")
        self.assertEqual(res.data["revision"], 1)
        s = Submission.objects.get(pk=res.data["id"])
        self.assertEqual(s.user, self.user)
        self.assertAlmostEqual(s.location.x, 145.06)   # longitude first
        self.assertAlmostEqual(s.location.y, -37.88)
        self.user.refresh_from_db()
        self.assertEqual(self.user.reputation, settings.BLOOM["REP_SUBMISSION_APPROVED"])
        self.assertEqual(
            ReputationEvent.objects.get(submission=s).reason,
            ReputationEvent.Reason.SUBMISSION_APPROVED,
        )
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(f"/api/v1/submissions/{s.id}").status_code, 200)

    def test_create_with_new_plant_name(self):
        res = self.client.post("/api/v1/submissions", self.body(plant_id=None, new_plant_name="Purple tree on Neerim Rd"))
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["plant"]["status"], "approved")
        plant = Plant.objects.get(pk=res.data["plant"]["id"])
        self.assertEqual(plant.created_by, self.user)
        self.assertEqual(plant.status, "approved")
        self.assertEqual(str(plant.hero_submission_id), res.data["id"])

    def test_rejects_non_image_photo(self):
        key = self.put_photo(f"submissions/{self.user.id}/2026/11/bad.jpg", b"not an image")
        res = self.client.post("/api/v1/submissions", self.body(photo_key=key))
        self.assertEqual(res.status_code, 400, res.data)
        self.assertIn("photo_key", res.data)

    def test_rejects_photo_whose_format_does_not_match_key(self):
        key = self.put_photo(
            f"submissions/{self.user.id}/2026/11/mismatch.jpg", make_image_bytes(fmt="PNG")
        )
        res = self.client.post("/api/v1/submissions", self.body(photo_key=key))
        self.assertEqual(res.status_code, 400, res.data)
        self.assertIn("photo_key", res.data)

    @override_settings(PHOTO_MAX_DIMENSION=64)
    def test_rejects_photo_with_oversized_dimensions(self):
        key = self.put_photo(
            f"submissions/{self.user.id}/2026/11/wide.jpg", make_image_bytes(size=(65, 10))
        )
        res = self.client.post("/api/v1/submissions", self.body(photo_key=key))
        self.assertEqual(res.status_code, 400, res.data)
        self.assertIn("photo_key", res.data)

    @override_settings(PHOTO_MAX_PIXELS=100)
    def test_rejects_photo_with_too_many_pixels(self):
        key = self.put_photo(
            f"submissions/{self.user.id}/2026/11/dense.jpg", make_image_bytes(size=(11, 10))
        )
        res = self.client.post("/api/v1/submissions", self.body(photo_key=key))
        self.assertEqual(res.status_code, 400, res.data)
        self.assertIn("photo_key", res.data)

    def test_strips_exif_and_applies_orientation_on_submit(self):
        exif = Image.Exif()
        exif[0x010F] = "SecretCam"
        exif[0x0112] = 6
        key = self.put_photo(
            f"submissions/{self.user.id}/2026/11/portrait.jpg",
            make_image_bytes(size=(8, 4), exif=exif),
        )

        res = self.client.post("/api/v1/submissions", self.body(photo_key=key))
        self.assertEqual(res.status_code, 201, res.data)

        with Image.open(BytesIO(get_storage().read(key))) as stored:
            self.assertEqual(stored.size, (4, 8))
            self.assertNotIn(0x010F, stored.getexif())
            self.assertNotIn(0x0112, stored.getexif())

    def test_validation_errors(self):
        cases = [
            (self.body(new_plant_name="Also this"), "plant_id"),
            (self.body(plant_id=None), "plant_id"),
            (self.body(bloom_end="2026-07-01"), "bloom_end"),
            (self.body(bloom_end="2028-01-01"), "bloom_end"),
            (self.body(lat=91), "lat"),
            (self.body(photo_key=f"submissions/{self.user.id}/2026/11/missing.jpg"), "photo_key"),
            (self.body(photo_key="submissions/99999/2026/11/abc.jpg"), "photo_key"),
            (self.body(plant_id=999999), "plant_id"),
        ]
        for body, field in cases:
            res = self.client.post("/api/v1/submissions", body)
            self.assertEqual(res.status_code, 400, (body, res.data))
            self.assertIn(field, res.data)

    def test_cannot_use_someone_elses_pending_plant(self):
        other_plant = make_plant("Secret", status="pending", created_by=make_user())
        res = self.client.post("/api/v1/submissions", self.body(plant_id=other_plant.id))
        self.assertEqual(res.status_code, 400)

    def test_requires_login(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.post("/api/v1/submissions", self.body()).status_code, 401)

    def test_requires_verified_account(self):
        self.client.force_authenticate(make_user(is_email_verified=False))
        self.assertEqual(self.client.post("/api/v1/submissions", self.body()).status_code, 403)


class PlantAggregationTests(TempMediaMixin, APITestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_authenticate(self.user)
        self._photo = 0

    def post(self, name, lat=-37.88, lng=145.06):
        self._photo += 1
        key = self.put_photo(f"submissions/{self.user.id}/2026/11/aggregate{self._photo}.jpg")
        res = self.client.post("/api/v1/submissions", {
            "new_plant_name": name,
            "photo_key": key,
            "lat": lat,
            "lng": lng,
            "bloom_start": "2026-08-01",
            "bloom_end": "2026-09-30",
        })
        self.assertEqual(res.status_code, 201, res.data)
        return res

    def test_same_name_and_nearby_location_groups_photos_into_one_submission(self):
        first = self.post("Golden Wattle")
        second = self.post("golden wattle", lat=-37.88005, lng=145.06005)

        self.assertTrue(second.data["grouped"])
        self.assertEqual(first.data["id"], second.data["id"])
        self.assertEqual(first.data["plant"]["id"], second.data["plant"]["id"])
        self.assertEqual(Submission.objects.count(), 1)
        self.assertEqual(
            SubmissionPhoto.objects.filter(submission_id=first.data["id"]).count(), 2
        )

    def test_outside_latitude_tolerance_creates_a_new_plant(self):
        first = self.post("Golden Wattle")
        second = self.post("Golden Wattle", lat=-37.8802)

        self.assertNotEqual(first.data["plant"]["id"], second.data["plant"]["id"])
        self.assertEqual(Plant.objects.count(), 2)

    def test_outside_longitude_tolerance_creates_a_new_plant(self):
        first = self.post("Golden Wattle")
        second = self.post("Golden Wattle", lng=145.0602)

        self.assertNotEqual(first.data["plant"]["id"], second.data["plant"]["id"])
        self.assertEqual(Plant.objects.count(), 2)

    def test_same_location_with_different_name_creates_a_new_plant(self):
        first = self.post("Golden Wattle")
        second = self.post("Silver Wattle")

        self.assertNotEqual(first.data["plant"]["id"], second.data["plant"]["id"])
        self.assertEqual(Plant.objects.count(), 2)

    def test_uses_the_earliest_matching_sighting(self):
        first = self.post("Golden Wattle")
        later_plant = make_plant("Golden Wattle")
        make_submission(user=self.user, plant=later_plant, lat=-37.88, lng=145.06)

        third = self.post("Golden Wattle")

        self.assertEqual(third.data["plant"]["id"], first.data["plant"]["id"])
        self.assertNotEqual(third.data["plant"]["id"], str(later_plant.id))
        self.assertEqual(Plant.objects.count(), 2)


class GroupingTests(TempMediaMixin, APITestCase):
    def setUp(self):
        self.user = make_user()
        self.plant = make_plant("Golden Wattle", "Acacia pycnantha")
        self.client.force_authenticate(self.user)

    def photo(self, name):
        return self.put_photo(f"submissions/{self.user.id}/2026/12/{name}.jpg")

    def body(self, key, **over):
        data = {
            "plant_id": self.plant.id,
            "photo_key": key,
            "lat": -37.8800,
            "lng": 145.0600,
            "bloom_start": "2026-08-01",
            "bloom_end": "2026-09-30",
        }
        data.update(over)
        return {k: v for k, v in data.items() if v is not None}

    def test_matching_photo_is_added_to_earliest_submission(self):
        first_key = self.photo("first")
        second_key = self.photo("second")

        first = self.client.post("/api/v1/submissions", self.body(first_key))
        self.assertEqual(first.status_code, 201, first.data)
        self.assertFalse(first.data["grouped"])
        self.assertIsNone(first.data["message"])

        second = self.client.post(
            "/api/v1/submissions",
            self.body(second_key, lat=-37.8801, lng=145.0601),
        )
        self.assertEqual(second.status_code, 201, second.data)
        self.assertTrue(second.data["grouped"])
        self.assertEqual(second.data["id"], first.data["id"])
        self.assertIn("existing sighting", second.data["message"])
        self.assertEqual(Submission.objects.count(), 1)
        self.assertEqual(SubmissionPhoto.objects.filter(submission_id=first.data["id"]).count(), 2)

        submission = Submission.objects.get(pk=first.data["id"])
        self.assertEqual(submission.photo_key, first_key)   # the first photo stays primary
        self.user.refresh_from_db()
        self.assertEqual(self.user.reputation, settings.BLOOM["REP_SUBMISSION_APPROVED"])

        detail = self.client.get(f"/api/v1/submissions/{submission.id}")
        self.assertEqual(len(detail.data["photos"]), 2)
        self.assertIn("size=normal", detail.data["photos"][1]["photo_url"])

        self.client.force_authenticate(None)
        photo = self.client.get(f"/api/v1/photos/{second_key}", {"size": "normal"})
        self.assertEqual(photo.status_code, 302)

    def test_tolerance_is_inclusive_but_beyond_it_creates_a_new_submission(self):
        first = self.client.post("/api/v1/submissions", self.body(self.photo("first")))
        boundary = self.client.post(
            "/api/v1/submissions",
            self.body(self.photo("boundary"), lat=-37.8801, lng=145.0601),
        )
        self.assertTrue(boundary.data["grouped"])
        self.assertEqual(boundary.data["id"], first.data["id"])

        outside = self.client.post(
            "/api/v1/submissions",
            self.body(self.photo("outside"), lat=-37.8802, lng=145.0602),
        )
        self.assertFalse(outside.data["grouped"])
        self.assertNotEqual(outside.data["id"], first.data["id"])
        self.assertEqual(Submission.objects.count(), 2)

    def test_different_plant_name_is_not_grouped(self):
        first = self.client.post("/api/v1/submissions", self.body(self.photo("first")))
        other = self.client.post(
            "/api/v1/submissions",
            self.body(self.photo("other"), plant_id=None, new_plant_name="Silver Wattle"),
        )
        self.assertFalse(other.data["grouped"])
        self.assertNotEqual(other.data["id"], first.data["id"])
        self.assertEqual(Submission.objects.count(), 2)

    def test_new_plant_name_groups_without_creating_a_duplicate_plant(self):
        first = self.client.post(
            "/api/v1/submissions",
            self.body(self.photo("first"), plant_id=None, new_plant_name="Purple Wattle"),
        )
        second = self.client.post(
            "/api/v1/submissions",
            self.body(self.photo("second"), plant_id=None, new_plant_name="purple wattle"),
        )
        self.assertTrue(second.data["grouped"])
        self.assertEqual(second.data["id"], first.data["id"])
        self.assertEqual(Plant.objects.filter(common_name__iexact="Purple Wattle").count(), 1)
        self.assertEqual(Submission.objects.count(), 1)

    def test_same_common_name_but_different_scientific_name_is_not_grouped(self):
        other_plant = make_plant("Rose", "Rosa rubiginosa")
        self.client.post("/api/v1/submissions", self.body(self.photo("first")))
        other = self.client.post(
            "/api/v1/submissions",
            self.body(self.photo("other"), plant_id=other_plant.id),
        )
        self.assertFalse(other.data["grouped"])
        self.assertEqual(Submission.objects.count(), 2)

    def test_earliest_matching_submission_wins(self):
        earlier = make_submission(plant=self.plant, lat=-37.8800, lng=145.0600)
        later = make_submission(plant=self.plant, lat=-37.88005, lng=145.06005)
        Submission.objects.filter(pk=earlier.pk).update(created_at=timezone.now() - timedelta(days=1))

        res = self.client.post(
            "/api/v1/submissions",
            self.body(self.photo("new"), lat=-37.88002, lng=145.06002),
        )
        self.assertTrue(res.data["grouped"])
        self.assertEqual(str(res.data["id"]), str(earlier.id))
        self.assertNotEqual(res.data["id"], later.id)

    def test_grouping_across_users_keeps_the_original_contributor(self):
        original = self.client.post("/api/v1/submissions", self.body(self.photo("first")))

        other = make_user()
        other_key = self.put_photo(f"submissions/{other.id}/2026/12/other.jpg")
        self.client.force_authenticate(other)
        res = self.client.post("/api/v1/submissions", self.body(other_key))
        self.assertTrue(res.data["grouped"])
        self.assertEqual(res.data["id"], original.data["id"])

        submission = Submission.objects.get(pk=original.data["id"])
        self.assertEqual(submission.user, self.user)
        self.assertTrue(
            SubmissionPhoto.objects.filter(
                submission=submission, photo_key=other_key, user=other
            ).exists()
        )
        other.refresh_from_db()
        self.assertEqual(other.reputation, 0)


class VisibilityTests(APITestCase):
    def test_removed_sighting_only_for_owner_and_moderators(self):
        owner = make_user()
        s = make_submission(user=owner, status="removed")
        url = f"/api/v1/submissions/{s.id}"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_authenticate(make_user())
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_authenticate(owner)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_authenticate(make_moderator())
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_approved_is_public(self):
        s = make_submission(status="approved")
        res = self.client.get(f"/api/v1/submissions/{s.id}")
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.data["latest_review"])

    def test_detail_reports_number_of_photo_contributors(self):
        owner = make_user()
        s = make_submission(user=owner, status="approved")
        SubmissionPhoto.objects.create(submission=s, user=owner, photo_key="first.jpg", position=0)
        SubmissionPhoto.objects.create(submission=s, user=make_user(), photo_key="second.jpg", position=1)

        res = self.client.get(f"/api/v1/submissions/{s.id}")

        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["contributor_count"], 2)

    def test_detail_counts_duplicate_photo_users_once(self):
        owner = make_user()
        s = make_submission(user=owner, status="approved")
        SubmissionPhoto.objects.create(submission=s, user=owner, photo_key="first.jpg", position=0)
        SubmissionPhoto.objects.create(submission=s, user=owner, photo_key="second.jpg", position=1)

        res = self.client.get(f"/api/v1/submissions/{s.id}")

        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["contributor_count"], 1)

    def test_detail_counts_legacy_submission_owner_as_contributor(self):
        owner = make_user()
        s = make_submission(user=owner, status="approved")
        self.assertFalse(s.photos.exists())

        res = self.client.get(f"/api/v1/submissions/{s.id}")

        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["contributor_count"], 1)


class ResubmitTests(TempMediaMixin, APITestCase):
    def setUp(self):
        self.owner = make_user()
        self.sub = make_submission(user=self.owner, status="changes_requested")
        self.url = f"/api/v1/submissions/{self.sub.id}"

    def test_owner_resubmits(self):
        self.client.force_authenticate(self.owner)
        key = self.put_photo(f"submissions/{self.owner.id}/2026/11/new.jpg")
        res = self.client.patch(self.url, {"photo_key": key, "description": "Retook the photo"})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["status"], "approved")
        self.assertEqual(res.data["revision"], 2)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.reputation, settings.BLOOM["REP_SUBMISSION_APPROVED"])

    def test_repeated_resubmits_award_reputation_once(self):
        self.client.force_authenticate(self.owner)
        self.client.patch(self.url, {"description": "First edit"})
        self.sub.status = "changes_requested"
        self.sub.save()
        self.client.patch(self.url, {"description": "Second edit"})
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.reputation, settings.BLOOM["REP_SUBMISSION_APPROVED"])
        self.assertEqual(
            ReputationEvent.objects.filter(
                user=self.owner,
                submission=self.sub,
                reason=ReputationEvent.Reason.SUBMISSION_APPROVED,
            ).count(),
            1,
        )

    def test_only_while_changes_requested(self):
        self.sub.status = "approved"
        self.sub.save()
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.patch(self.url, {"description": "x"}).status_code, 422)

    def test_not_owner(self):
        approved = make_submission(status="approved")
        self.client.force_authenticate(make_user())
        self.assertEqual(self.client.patch(f"/api/v1/submissions/{approved.id}", {"description": "x"}).status_code, 403)
        self.assertEqual(self.client.patch(self.url, {"description": "x"}).status_code, 404)

    def test_date_check_uses_existing_values(self):
        self.client.force_authenticate(self.owner)
        res = self.client.patch(self.url, {"bloom_end": str(date(2000, 1, 1))})
        self.assertEqual(res.status_code, 400)
        self.assertIn("bloom_end", res.data)


class SubmissionReportTests(APITestCase):
    def setUp(self):
        self.submission = make_submission()
        self.url = f"/api/v1/submissions/{self.submission.id}/reports"

    def test_verified_report_is_queued_without_taking_submission_down(self):
        self.client.force_authenticate(make_user())
        res = self.client.post(self.url, {"reason": "The photo does not show this plant."})
        self.assertEqual(res.status_code, 201, res.data)
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.status, "approved")
        self.assertEqual(SubmissionReport.objects.get().status, SubmissionReport.Status.OPEN)
        self.assertEqual(
            self.client.get(f"/api/v1/submissions/{self.submission.id}").status_code, 200
        )

    def test_authenticated_report_is_idempotent_while_open(self):
        self.client.force_authenticate(make_user())
        payload = {"reason": "This looks like spam."}
        first = self.client.post(self.url, payload)
        second = self.client.post(self.url, payload)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(SubmissionReport.objects.count(), 1)

    def test_reports_require_verified_account(self):
        self.assertEqual(
            self.client.post(self.url, {"reason": "Needs review."}).status_code,
            401,
        )
        self.client.force_authenticate(make_user(is_email_verified=False))
        self.assertEqual(
            self.client.post(self.url, {"reason": "Needs review."}).status_code,
            403,
        )

    def test_report_throttle_is_twenty_per_hour_per_user(self):
        self.client.force_authenticate(make_user())
        payload = {"reason": "Needs review."}
        responses = [self.client.post(self.url, payload) for _ in range(21)]
        self.assertTrue(all(response.status_code in (200, 201) for response in responses[:20]))
        self.assertEqual(responses[20].status_code, 429)

    def test_report_only_accepts_public_submissions(self):
        self.client.force_authenticate(make_user())
        removed = make_submission(status="removed")
        res = self.client.post(
            f"/api/v1/submissions/{removed.id}/reports", {"reason": "Not public."}
        )
        self.assertEqual(res.status_code, 404)

        hidden_plant = make_plant(status="pending", created_by=make_user())
        approved_sighting = make_submission(plant=hidden_plant, status="approved")
        self.assertEqual(
            self.client.get(f"/api/v1/submissions/{approved_sighting.id}").status_code, 404
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/submissions/{approved_sighting.id}/reports",
                {"reason": "The plant is not public."},
            ).status_code,
            404,
        )

    def test_reports_require_a_reason(self):
        self.client.force_authenticate(make_user())
        self.assertEqual(self.client.post(self.url, {}).status_code, 400)
        self.assertEqual(self.client.post(self.url, {"reason": ""}).status_code, 400)


class EqualReportTests(APITestCase):
    def setUp(self):
        self.author = make_user()
        self.submission = make_submission(user=self.author)
        self.url = f"/api/v1/submissions/{self.submission.id}/reports"

    def report(self, user, reason="Needs review."):
        self.client.force_authenticate(user)
        return self.client.post(self.url, {"reason": reason})

    def test_report_weight_snapshots_reputation_for_queue_priority(self):
        low = make_user(reputation=-50)
        high = make_user(reputation=25)
        low_report = self.report(low, "Low reputation report")
        high_report = self.report(high, "High reputation report")
        self.assertEqual(low_report.status_code, 201, low_report.data)
        self.assertEqual(high_report.status_code, 201, high_report.data)
        self.assertEqual(low_report.data["weight"], 1)
        self.assertEqual(high_report.data["weight"], 25)
        self.assertEqual(SubmissionReport.objects.get(pk=low_report.data["id"]).weight, 1)

    @override_settings(BLOOM={**settings.BLOOM, "REPORT_HIDE_THRESHOLD": 3})
    def test_three_distinct_user_reports_hide_submission_regardless_of_reputation(self):
        for index, reputation in enumerate((-50, 10, 100)):
            response = self.report(make_user(reputation=reputation), f"Report {index + 1}")
            self.assertEqual(response.status_code, 201, response.data)
            self.assertEqual(response.data["weight"], max(reputation, 1))
            self.submission.refresh_from_db()
            expected_status = "hidden" if index == 2 else "approved"
            self.assertEqual(self.submission.status, expected_status)

        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(f"/api/v1/submissions/{self.submission.id}").status_code, 404)
        self.client.force_authenticate(self.author)
        self.assertEqual(self.client.get(f"/api/v1/submissions/{self.submission.id}").status_code, 200)
        self.client.force_authenticate(make_moderator())
        self.assertEqual(self.client.get(f"/api/v1/submissions/{self.submission.id}").status_code, 200)

    @override_settings(BLOOM={**settings.BLOOM, "REPORT_HIDE_THRESHOLD": 3})
    def test_hidden_submission_cannot_be_reported_again(self):
        for index in range(3):
            self.assertEqual(
                self.report(make_user(reputation=100 * index), f"Report {index + 1}").status_code,
                201,
            )
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.status, "hidden")
        response = self.report(make_user(), "Another report")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(SubmissionReport.objects.filter(submission=self.submission).count(), 3)
