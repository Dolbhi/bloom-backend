from datetime import timedelta

from django.utils import timezone
from rest_framework.test import APITestCase

from core.tests.factories import make_moderator, make_plant, make_submission, make_user
from plants.models import PlantEdit, TrackedPlant
from submissions.models import SubmissionPhoto


class PlantListTests(APITestCase):
    def test_lists_approved_plants_in_model_order(self):
        second = make_plant("Silver Wattle", "Acacia dealbata", description="Silver flowers")
        first = make_plant("Golden Wattle", "Acacia pycnantha", description="Golden flowers")
        make_plant("Pending plant", status="pending")

        res = self.client.get("/api/v1/plants")

        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(
            res.data["results"],
            [
                {
                    "id": str(first.id),
                    "common_name": "Golden Wattle",
                    "scientific_name": "Acacia pycnantha",
                    "description": "Golden flowers",
                    "family": "",
                    "growth_habit": None,
                    "allergen_level": "none",
                    "flowering_months": [],
                    "is_tracked": False,
                },
                {
                    "id": str(second.id),
                    "common_name": "Silver Wattle",
                    "scientific_name": "Acacia dealbata",
                    "description": "Silver flowers",
                    "family": "",
                    "growth_habit": None,
                    "allergen_level": "none",
                    "flowering_months": [],
                    "is_tracked": False,
                },
            ],
        )
        self.assertIn("next", res.data)
        self.assertIn("previous", res.data)

    def test_plant_list_cursor_pagination(self):
        for name in ("A", "B", "C"):
            make_plant(name)
        first = self.client.get("/api/v1/plants", {"limit": 2})
        self.assertEqual(len(first.data["results"]), 2)
        self.assertIsNotNone(first.data["next"])
        second = self.client.get(first.data["next"])
        self.assertEqual(len(second.data["results"]), 1)



class SearchTests(APITestCase):
    def setUp(self):
        self.golden = make_plant("Golden Wattle", "Acacia pycnantha")
        self.silver = make_plant("Silver Wattle", "Acacia dealbata")
        make_plant("Jacaranda", "Jacaranda mimosifolia")

    def search(self, q):
        res = self.client.get("/api/v1/plants/search", {"q": q})
        self.assertEqual(res.status_code, 200, res.data)
        return [p["id"] for p in res.data]

    def test_prefix_and_fuzzy(self):
        self.assertEqual(set(self.search("wat")), {str(self.golden.id), str(self.silver.id)})
        self.assertIn(str(self.golden.id), self.search("wattel"))      # typo still matches
        self.assertIn(str(self.golden.id), self.search("pycnantha"))   # scientific name

    def test_too_short(self):
        self.assertEqual(self.client.get("/api/v1/plants/search", {"q": "w"}).status_code, 400)

    def test_pending_plants_only_for_creator(self):
        creator = make_user()
        pending = make_plant("Wattle-ish thing", status="pending", created_by=creator)
        self.assertNotIn(str(pending.id), self.search("wattle"))
        self.client.force_authenticate(creator)
        results = self.search("wattle")
        self.assertIn(str(pending.id), results)
        self.assertEqual(results[-1], str(pending.id))   # approved first


class DetailTests(APITestCase):
    def test_full_details_with_prediction(self):
        plant = make_plant("Golden Wattle", "Acacia pycnantha")
        today = timezone.localdate()
        for _ in range(3):
            make_submission(plant=plant, status="approved", start=today - timedelta(days=5), end=today + timedelta(days=20))
        make_submission(plant=plant, status="removed")   # removed: not counted
        res = self.client.get(f"/api/v1/plants/{plant.id}", {"lat": -37.81, "lng": 144.96})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["prediction"]["based_on"], 3)
        self.assertEqual(res.data["prediction"]["bloom_status"], "blooming_now")
        self.assertIn("within 50 km", res.data["prediction"]["summary"])
        self.assertEqual(len(res.data["locations"]), 3)
        self.assertEqual(len(res.data["submissions"]["results"]), 3)
        self.assertIsNotNone(res.data["hero_photo_url"])

    def test_detail_includes_submission_and_contributor_counts(self):
        plant = make_plant()
        submitter = make_user()
        second_contributor = make_user()
        sighting = make_submission(user=submitter, plant=plant)
        SubmissionPhoto.objects.create(submission=sighting, user=submitter, photo_key="first.jpg", position=0)
        SubmissionPhoto.objects.create(
            submission=sighting, user=second_contributor, photo_key="second.jpg", position=1
        )
        make_submission(plant=plant, status="removed")   # removed sightings are not counted

        res = self.client.get(f"/api/v1/plants/{plant.id}")

        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["submission_count"], 1)
        self.assertEqual(res.data["contributor_count"], 2)
        self.assertEqual(res.data["submissions"]["results"][0]["contributor_count"], 2)

    def test_detail_counts_distinct_contributors_across_sightings(self):
        plant = make_plant()
        first_user = make_user()
        shared_user = make_user()
        first = make_submission(user=first_user, plant=plant)
        second = make_submission(user=shared_user, plant=plant)
        SubmissionPhoto.objects.create(submission=first, user=shared_user, photo_key="shared.jpg", position=0)
        SubmissionPhoto.objects.create(submission=second, user=shared_user, photo_key="other.jpg", position=0)
        make_submission(plant=plant, user=make_user(), status="removed")

        res = self.client.get(f"/api/v1/plants/{plant.id}")

        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["submission_count"], 2)
        self.assertEqual(res.data["contributor_count"], 2)

    def test_standalone_plant_submissions_are_cursor_paginated(self):
        plant = make_plant()
        submissions = [make_submission(plant=plant) for _ in range(3)]
        first = self.client.get(f"/api/v1/plants/{plant.id}/submissions", {"limit": 2})
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(len(first.data["results"]), 2)
        self.assertIsNotNone(first.data["next"])
        second = self.client.get(first.data["next"])
        self.assertEqual(len(second.data["results"]), 1)
        self.assertEqual(
            {item["id"] for item in first.data["results"] + second.data["results"]},
            {str(submission.id) for submission in submissions},
        )

    def test_no_sightings_means_null_prediction(self):
        plant = make_plant()
        self.assertIsNone(self.client.get(f"/api/v1/plants/{plant.id}").data["prediction"])

    def test_far_away_sightings_ignored_with_location(self):
        plant = make_plant()
        make_submission(plant=plant, status="approved", lat=-33.86, lng=151.21)   # Sydney
        res = self.client.get(f"/api/v1/plants/{plant.id}", {"lat": -37.81, "lng": 144.96})
        self.assertIsNone(res.data["prediction"])

    def test_pending_plant_hidden(self):
        creator = make_user()
        plant = make_plant("New", status="pending", created_by=creator)
        url = f"/api/v1/plants/{plant.id}"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_authenticate(creator)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_authenticate(make_moderator())
        self.assertEqual(self.client.get(url).status_code, 200)


class SuggestEditTests(APITestCase):
    def test_create_edit(self):
        plant = make_plant()
        self.client.force_authenticate(make_user())
        res = self.client.post(f"/api/v1/plants/{plant.id}/edits",
                               {"proposed_changes": {"scientific_name": "Acacia pycnantha"}, "reason": "Latin name"})
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(PlantEdit.objects.get().status, "pending")

    def test_edit_fields_observe_contract_length_limits(self):
        plant = make_plant()
        self.client.force_authenticate(make_user())
        too_long = self.client.post(
            f"/api/v1/plants/{plant.id}/edits",
            {"proposed_changes": {"common_name": "x" * 81}},
        )
        self.assertEqual(too_long.status_code, 400)

    def test_rejects_unknown_or_empty(self):
        plant = make_plant()
        self.client.force_authenticate(make_user())
        for changes in ({}, {"status": "approved"}, {"common_name": ""}, {"common_name": "A"}):
            res = self.client.post(f"/api/v1/plants/{plant.id}/edits", {"proposed_changes": changes})
            self.assertEqual(res.status_code, 400, changes)

    def test_unverified_user_cannot_suggest_edit(self):
        plant = make_plant()
        self.client.force_authenticate(make_user(is_email_verified=False))
        res = self.client.post(
            f"/api/v1/plants/{plant.id}/edits",
            {"proposed_changes": {"scientific_name": "Acacia pycnantha"}},
        )
        self.assertEqual(res.status_code, 403)
        self.assertEqual(PlantEdit.objects.count(), 0)


class CalendarTests(APITestCase):
    def test_now_soon_timeline(self):
        today = timezone.localdate()
        now_plant = make_plant("Now Plant")
        soon_plant = make_plant("Soon Plant")
        make_submission(plant=now_plant, status="approved", start=today - timedelta(days=5), end=today + timedelta(days=10))
        make_submission(plant=soon_plant, status="approved", start=today + timedelta(days=10), end=today + timedelta(days=40))
        res = self.client.get("/api/v1/calendar", {"lat": -37.81, "lng": 144.96})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["hemisphere"], "southern")
        self.assertEqual([p["common_name"] for p in res.data["blooming_now"]], ["Now Plant"])
        self.assertEqual(res.data["blooming_soon"][0]["common_name"], "Soon Plant")
        self.assertEqual(res.data["blooming_soon"][0]["starts_in_days"], 10)
        self.assertIn("Now Plant", [p["common_name"] for p in res.data["timeline"]])

    def test_requires_location(self):
        self.assertEqual(self.client.get("/api/v1/calendar").status_code, 400)

    def test_explicit_season(self):
        res = self.client.get("/api/v1/calendar", {"lat": 51.5, "lng": -0.1, "season": "winter"})
        self.assertEqual(res.data["months"], ["12", "01", "02"])
        self.assertEqual(res.data["hemisphere"], "northern")


class TrackedPlantTests(APITestCase):
    def setUp(self):
        self.user = make_user()
        self.plant = make_plant("Golden Wattle", "Acacia pycnantha")
        self.other = make_plant("Silver Wattle", "Acacia dealbata")

    def test_requires_authentication(self):
        self.assertEqual(self.client.post(f"/api/v1/plants/{self.plant.id}/track").status_code, 401)
        self.assertEqual(self.client.delete(f"/api/v1/plants/{self.plant.id}/track").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/plants/tracked").status_code, 401)

    def test_track_and_untrack(self):
        self.client.force_authenticate(self.user)

        res = self.client.post(f"/api/v1/plants/{self.plant.id}/track")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["plant_id"], str(self.plant.id))
        self.assertTrue(res.data["is_tracked"])
        self.assertTrue(TrackedPlant.objects.filter(user=self.user, plant=self.plant).exists())

        again = self.client.post(f"/api/v1/plants/{self.plant.id}/track")
        self.assertEqual(again.status_code, 200, again.data)
        self.assertEqual(TrackedPlant.objects.count(), 1)

        tracked = self.client.get("/api/v1/plants/tracked")
        self.assertEqual(tracked.status_code, 200, tracked.data)
        self.assertEqual([p["id"] for p in tracked.data["results"]], [str(self.plant.id)])
        self.assertTrue(tracked.data["results"][0]["is_tracked"])

        detail = self.client.get(f"/api/v1/plants/{self.plant.id}")
        self.assertTrue(detail.data["is_tracked"])

        removed = self.client.delete(f"/api/v1/plants/{self.plant.id}/track")
        self.assertEqual(removed.status_code, 204)
        self.assertFalse(TrackedPlant.objects.filter(user=self.user, plant=self.plant).exists())
        self.assertEqual(self.client.delete(f"/api/v1/plants/{self.plant.id}/track").status_code, 204)

    def test_tracked_filter_on_list_and_search(self):
        self.client.force_authenticate(self.user)
        self.client.post(f"/api/v1/plants/{self.plant.id}/track")

        listed = self.client.get("/api/v1/plants", {"tracked": "true"})
        self.assertEqual([p["id"] for p in listed.data["results"]], [str(self.plant.id)])

        untracked = self.client.get("/api/v1/plants", {"tracked": "false"})
        self.assertEqual({p["id"] for p in untracked.data["results"]}, {str(self.other.id)})

        found = self.client.get("/api/v1/plants/search", {"q": "wattle", "tracked": "true"})
        self.assertEqual([p["id"] for p in found.data], [str(self.plant.id)])
        self.assertTrue(found.data[0]["is_tracked"])

    def test_tracked_filter_requires_authentication(self):
        self.assertEqual(self.client.get("/api/v1/plants", {"tracked": "true"}).status_code, 401)
        self.assertEqual(
            self.client.get("/api/v1/plants/search", {"q": "wattle", "tracked": "true"}).status_code, 401
        )

    def test_cannot_track_invisible_plant(self):
        hidden = make_plant("Hidden plant", status="pending", created_by=make_user())
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.post(f"/api/v1/plants/{hidden.id}/track").status_code, 404)

    def test_tracked_list_is_paginated(self):
        plants = [make_plant(f"Tracked {name}") for name in "ABC"]
        self.client.force_authenticate(self.user)
        for plant in plants:
            self.client.post(f"/api/v1/plants/{plant.id}/track")
        first = self.client.get("/api/v1/plants/tracked", {"limit": 2})
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(len(first.data["results"]), 2)
        self.assertIsNotNone(first.data["next"])
        second = self.client.get(first.data["next"])
        self.assertEqual(len(second.data["results"]), 1)
