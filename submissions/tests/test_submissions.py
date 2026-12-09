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
from specimens.models import Specimen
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
    """Typed plant names: a name next to an existing plant of that name joins it."""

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

    def test_same_name_nearby_joins_the_existing_plant_and_specimen(self):
        first = self.post("Golden Wattle")
        second = self.post("golden wattle", lat=-37.88005, lng=145.06005)   # ~7 m away

        self.assertTrue(second.data["grouped"])
        self.assertNotEqual(first.data["id"], second.data["id"])   # every submission is its own row
        self.assertEqual(first.data["plant"]["id"], second.data["plant"]["id"])
        self.assertEqual(first.data["specimen_id"], second.data["specimen_id"])
        self.assertEqual(Submission.objects.count(), 2)
        self.assertEqual(Plant.objects.count(), 1)

    def test_same_name_beyond_the_radius_creates_a_new_plant(self):
        first = self.post("Golden Wattle")
        second = self.post("Golden Wattle", lat=-37.8803)   # ~33 m away

        self.assertNotEqual(first.data["plant"]["id"], second.data["plant"]["id"])
        self.assertEqual(Plant.objects.count(), 2)

    def test_same_location_with_different_name_creates_a_new_plant(self):
        first = self.post("Golden Wattle")
        second = self.post("Silver Wattle")

        self.assertNotEqual(first.data["plant"]["id"], second.data["plant"]["id"])
        self.assertNotEqual(first.data["specimen_id"], second.data["specimen_id"])
        self.assertEqual(Plant.objects.count(), 2)

    def test_uses_the_earliest_matching_specimen(self):
        first = self.post("Golden Wattle")
        later_plant = make_plant("Golden Wattle")
        make_submission(user=self.user, plant=later_plant, lat=-37.88, lng=145.06)

        third = self.post("Golden Wattle")

        self.assertEqual(third.data["plant"]["id"], first.data["plant"]["id"])
        self.assertEqual(Plant.objects.count(), 2)


class SpecimenGroupingTests(TempMediaMixin, APITestCase):
    """Every submission is logged as its own row and linked to a specimen (physical plant)."""

    def setUp(self):
        self.user = make_user()
        self.plant = make_plant("Golden Wattle", "Acacia pycnantha")
        self.client.force_authenticate(self.user)
        self._photo = 0

    def photo(self, user=None):
        self._photo += 1
        user = user or self.user
        return self.put_photo(f"submissions/{user.id}/2026/12/photo{self._photo}.jpg")

    def submit(self, expect=201, user=None, **over):
        data = {
            "plant_id": self.plant.id,
            "photo_key": self.photo(user),
            "lat": -37.8800,
            "lng": 145.0600,
            "bloom_start": "2026-08-01",
            "bloom_end": "2026-09-30",
        }
        data.update(over)
        res = self.client.post("/api/v1/submissions", {k: v for k, v in data.items() if v is not None})
        self.assertEqual(res.status_code, expect, res.data)
        return res

    def test_nearby_submission_is_a_new_row_on_the_same_specimen(self):
        first = self.submit()
        second = self.submit(lat=-37.88015, bloom_start="2027-08-10", bloom_end="2027-09-20")   # ~17 m away

        self.assertFalse(first.data["grouped"])
        self.assertIsNone(first.data["message"])
        self.assertTrue(second.data["grouped"])
        self.assertIn("Golden Wattle", second.data["message"])
        self.assertNotEqual(first.data["id"], second.data["id"])
        self.assertEqual(first.data["specimen_id"], second.data["specimen_id"])
        # Each row keeps its own location and bloom window (nothing is thrown away)
        later = Submission.objects.get(pk=second.data["id"])
        self.assertAlmostEqual(later.lat, -37.88015)
        self.assertEqual((later.bloom_start, later.bloom_end), (date(2027, 8, 10), date(2027, 9, 20)))
        self.assertEqual(len(second.data["photos"]), 1)

    def test_beyond_the_radius_starts_a_new_specimen(self):
        first = self.submit()
        second = self.submit(lat=-37.8802)   # ~22 m away
        self.assertFalse(second.data["grouped"])
        self.assertNotEqual(first.data["specimen_id"], second.data["specimen_id"])

    @override_settings(BLOOM={**settings.BLOOM, "SPECIMEN_RADIUS_M": 30})
    def test_radius_comes_from_settings(self):
        first = self.submit()
        second = self.submit(lat=-37.8802)   # ~22 m: inside 30 m
        self.assertEqual(first.data["specimen_id"], second.data["specimen_id"])

    def test_picking_a_specimen_uses_its_coordinates_and_plant(self):
        first = self.submit()
        picked = self.submit(plant_id=None, lat=None, lng=None, specimen_id=first.data["specimen_id"])

        self.assertTrue(picked.data["grouped"])
        self.assertEqual(picked.data["specimen_id"], first.data["specimen_id"])
        self.assertEqual(picked.data["plant"]["id"], str(self.plant.id))
        sub = Submission.objects.get(pk=picked.data["id"])
        self.assertTrue(sub.specimen_pinned)
        self.assertAlmostEqual(sub.lat, -37.88)
        self.assertAlmostEqual(sub.lng, 145.06)

    def test_picking_a_specimen_keeps_own_gps_even_when_far(self):
        first = self.submit()
        picked = self.submit(specimen_id=first.data["specimen_id"], lat=-37.8810)   # ~110 m away
        self.assertEqual(picked.data["specimen_id"], first.data["specimen_id"])
        self.assertAlmostEqual(Submission.objects.get(pk=picked.data["id"]).lat, -37.881)

    def test_specimen_validation(self):
        first = self.submit()
        other = make_plant("Jacaranda")
        cases = [
            ({"specimen_id": first.data["specimen_id"], "plant_id": other.id}, "specimen_id"),
            ({"specimen_id": first.data["specimen_id"], "plant_id": None, "new_plant_name": "X tree"}, "specimen_id"),
            ({"specimen_id": "00000000-0000-4000-8000-000000000000", "plant_id": None}, "specimen_id"),
            ({"lat": None, "lng": None}, "lat"),
            ({"lng": None}, "lat"),
        ]
        for over, field in cases:
            res = self.submit(expect=400, **over)
            self.assertIn(field, res.data, over)

    def test_cannot_pick_a_specimen_of_someone_elses_pending_plant(self):
        secret = make_plant("Secret", status="pending", created_by=make_user())
        hidden = make_submission(plant=secret)
        res = self.submit(expect=400, plant_id=None, specimen_id=hidden.specimen_id)
        self.assertIn("specimen_id", res.data)

    def test_observed_at_is_stored_and_defaults_to_now(self):
        seen = timezone.now() - timedelta(days=2)
        res = self.submit(observed_at=seen.isoformat())
        self.assertEqual(Submission.objects.get(pk=res.data["id"]).observed_at, seen)
        before = timezone.now()
        res = self.submit()
        self.assertGreaterEqual(Submission.objects.get(pk=res.data["id"]).observed_at, before)

    def test_observed_at_cannot_be_in_the_future(self):
        res = self.submit(expect=400, observed_at=(timezone.now() + timedelta(hours=1)).isoformat())
        self.assertIn("observed_at", res.data)

    def test_same_photo_cannot_be_submitted_twice(self):
        key = self.photo()
        self.submit(photo_key=key)
        res = self.submit(expect=400, photo_key=key)
        self.assertIn("photo_key", res.data)

    def test_reputation_once_per_user_per_specimen(self):
        self.submit()
        self.submit(lat=-37.88005)    # same specimen, same user: no extra reputation
        self.submit(lat=-37.8810)     # different specimen
        self.user.refresh_from_db()
        self.assertEqual(self.user.reputation, 2 * settings.BLOOM["REP_SUBMISSION_APPROVED"])

    def test_other_users_join_the_same_specimen_with_their_own_rows(self):
        first = self.submit()
        other = make_user()
        self.client.force_authenticate(other)
        second = self.submit(user=other, lat=-37.88005)
        self.assertEqual(first.data["specimen_id"], second.data["specimen_id"])
        self.assertEqual(Submission.objects.get(pk=second.data["id"]).user, other)
        self.assertEqual(Submission.objects.get(pk=first.data["id"]).user, self.user)
        other.refresh_from_db()
        self.assertEqual(other.reputation, settings.BLOOM["REP_SUBMISSION_APPROVED"])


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

    def test_moving_regroups_and_removes_the_empty_specimen(self):
        old_specimen = self.sub.specimen_id
        neighbour = make_submission(plant=self.sub.plant, lat=-37.90, lng=145.10)
        self.client.force_authenticate(self.owner)
        res = self.client.patch(self.url, {"lat": -37.90005, "lng": 145.10})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["specimen_id"], str(neighbour.specimen_id))
        self.assertFalse(Specimen.objects.filter(pk=old_specimen).exists())

    def test_resubmit_gives_no_reputation_if_already_rewarded(self):
        ReputationEvent.objects.create(
            user=self.owner, delta=10, reason=ReputationEvent.Reason.SUBMISSION_APPROVED, submission=self.sub
        )
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.patch(self.url, {"description": "Again"}).status_code, 200)
        self.assertEqual(
            ReputationEvent.objects.filter(submission=self.sub, reason="submission_approved").count(), 1
        )

    def test_resubmit_gives_no_reputation_on_a_specimen_already_contributed_to(self):
        make_submission(user=self.owner, plant=self.sub.plant, lat=self.sub.lat, lng=self.sub.lng)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.patch(self.url, {"description": "Same tree"}).status_code, 200)
        self.assertFalse(ReputationEvent.objects.filter(submission=self.sub).exists())


class PruneSpecimenTests(APITestCase):
    def test_prunes_only_empty_unlocked_specimens(self):
        from specimens.grouping import prune_if_empty

        sub = make_submission()
        empty = Specimen.objects.create(plant=sub.plant, location=sub.location)
        locked = Specimen.objects.create(plant=sub.plant, location=sub.location, locked=True)
        for specimen_id in (sub.specimen_id, empty.id, locked.id, None):
            prune_if_empty(specimen_id)
        self.assertTrue(Specimen.objects.filter(pk=sub.specimen_id).exists())
        self.assertFalse(Specimen.objects.filter(pk=empty.id).exists())
        self.assertTrue(Specimen.objects.filter(pk=locked.id).exists())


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
