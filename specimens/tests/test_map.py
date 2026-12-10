from datetime import timedelta

from django.conf import settings
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from core.storage import get_storage
from core.tests.factories import TempMediaMixin, make_external_sighting, make_plant, make_submission

# A box around Melbourne
BBOX = "144.5,-38.2,145.5,-37.5"


class MapPinsTests(APITestCase):
    """One pin per specimen (physical plant)."""

    def setUp(self):
        self.today = timezone.localdate()
        self.wattle = make_plant("Golden Wattle", growth_habit="tree")
        self.jacaranda = make_plant("Jacaranda")

    def get_pins(self, **params):
        res = self.client.get("/api/v1/map/pins", {"bbox": BBOX, **params})
        self.assertEqual(res.status_code, 200, res.data)
        return res.data["results"]

    def pins(self, **params):
        return {p["id"] for p in self.get_pins(**params)}

    def test_only_visible_specimens_inside_box(self):
        inside = make_submission(plant=self.wattle, status="approved")
        removed_only = make_submission(plant=self.wattle, status="removed", lat=-37.70, lng=145.20)
        outside = make_submission(plant=self.wattle, status="approved", lat=-33.86, lng=151.21)   # Sydney
        pins = self.pins()
        self.assertEqual(pins, {inside.specimen_id})
        self.assertNotIn(removed_only.specimen_id, pins)
        self.assertNotIn(outside.specimen_id, pins)

    def test_pending_plants_are_not_on_the_map(self):
        pending = make_plant("Unchecked", status="pending")
        make_submission(plant=pending)
        self.assertEqual(self.pins(), set())

    def test_pin_shape(self):
        s = make_submission(plant=self.wattle, status="approved", lat=-37.88, lng=145.06)
        pin = self.get_pins()[0]
        self.assertEqual(pin["id"], s.specimen_id)
        self.assertAlmostEqual(pin["lat"], -37.88)
        self.assertAlmostEqual(pin["lng"], 145.06)
        self.assertEqual(pin["plant"], {"id": self.wattle.id, "common_name": "Golden Wattle", "growth_habit": "tree"})
        self.assertEqual(pin["bloom_status"], "blooming_now")
        self.assertEqual(pin["data_source"], "community")
        self.assertEqual(pin["last_observed_at"], s.observed_at)
        self.assertEqual((pin["submission_count"], pin["external_count"]), (1, 0))

    def test_nearby_submissions_share_one_pin(self):
        a = make_submission(plant=self.wattle, lat=-37.88, lng=145.06)
        b = make_submission(plant=self.wattle, lat=-37.88010, lng=145.06)    # ~11 m
        c = make_submission(plant=self.wattle, lat=-37.88030, lng=145.06)    # ~33 m from the anchor
        self.assertEqual(a.specimen_id, b.specimen_id)
        self.assertNotEqual(a.specimen_id, c.specimen_id)
        pins = {p["id"]: p for p in self.get_pins()}
        self.assertEqual(set(pins), {a.specimen_id, c.specimen_id})
        self.assertEqual(pins[a.specimen_id]["submission_count"], 2)

    def test_different_species_at_one_spot_are_separate_pins(self):
        a = make_submission(plant=self.wattle)
        b = make_submission(plant=self.jacaranda)
        self.assertEqual(self.pins(), {a.specimen_id, b.specimen_id})

    def test_latest_observation_sets_the_current_bloom(self):
        old = make_submission(plant=self.wattle, start=self.today + timedelta(days=100),
                              end=self.today + timedelta(days=120), observed_at=timezone.now() - timedelta(days=400))
        new = make_submission(plant=self.wattle, start=self.today - timedelta(days=2),
                              end=self.today + timedelta(days=10), observed_at=timezone.now() - timedelta(days=1))
        self.assertEqual(old.specimen_id, new.specimen_id)
        pin = self.get_pins()[0]
        self.assertEqual(pin["bloom_status"], "blooming_now")
        self.assertEqual(pin["bloom_start"], new.bloom_start)
        self.assertEqual(pin["last_observed_at"], new.observed_at)

    def test_external_data_is_the_baseline(self):
        sighting = make_external_sighting(plant=self.wattle, lat=-37.88, lng=145.06)
        pin = self.get_pins()[0]
        self.assertEqual(pin["id"], sighting.specimen_id)
        self.assertEqual(pin["data_source"], "external")
        self.assertEqual((pin["submission_count"], pin["external_count"]), (0, 1))
        self.assertIn("external/inaturalist/", pin["thumbnail_url"])

    def test_full_world_bbox_skips_spatial_filter(self):
        community = make_submission(plant=self.wattle, lat=-37.88, lng=145.06)
        external = make_external_sighting(plant=self.jacaranda, lat=-33.86, lng=151.21)

        res = self.client.get("/api/v1/map/pins", {"bbox": "-180,-90,180,90"})

        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual({pin["id"] for pin in res.data["results"]},
                         {str(community.specimen_id), str(external.specimen_id)})

    def test_community_data_wins_over_external_on_the_same_specimen(self):
        sighting = make_external_sighting(plant=self.wattle, start=self.today + timedelta(days=100),
                                          end=self.today + timedelta(days=110), observed_at=timezone.now())
        own = make_submission(plant=self.wattle, lat=-37.81365, start=self.today - timedelta(days=1),
                              end=self.today + timedelta(days=5), observed_at=timezone.now() - timedelta(days=30))
        self.assertEqual(sighting.specimen_id, own.specimen_id)
        pin = self.get_pins()[0]
        self.assertEqual(pin["data_source"], "community")
        self.assertEqual(pin["bloom_start"], own.bloom_start)
        self.assertEqual((pin["submission_count"], pin["external_count"]), (1, 1))

    def test_hiding_the_only_submission_falls_back_to_external(self):
        own = make_submission(plant=self.wattle)
        make_external_sighting(plant=self.wattle)
        own.status = "hidden"
        own.save(update_fields=["status"])
        self.assertEqual(self.get_pins()[0]["data_source"], "external")

    def test_thumbnail_url_uses_photo_endpoint(self):
        # Regression: MEDIA_URL "/media/" once produced "http://media/..." (a "//" path reads as a host)
        make_submission(plant=self.wattle, status="approved")
        with override_settings(PHOTO_STORAGE="local"):
            get_storage.cache_clear()
            try:
                url = self.get_pins()[0]["thumbnail_url"]
            finally:
                get_storage.cache_clear()
        self.assertTrue(url.startswith("http://testserver/api/v1/photos/submissions/"), url)
        self.assertIn("size=thumbnail", url)

    def test_plant_filter(self):
        a = make_submission(plant=self.wattle, status="approved")
        make_submission(plant=self.jacaranda, status="approved")
        self.assertEqual(self.pins(plant=self.wattle.id), {a.specimen_id})

    def test_blooming_now_filter(self):
        now = make_submission(status="approved", start=self.today - timedelta(days=3), end=self.today + timedelta(days=3))
        later = make_submission(status="approved", start=self.today + timedelta(days=60), end=self.today + timedelta(days=90))
        self.assertEqual(self.pins(blooming_now="true"), {now.specimen_id})
        self.assertEqual(self.pins(blooming_now="false"), {later.specimen_id})

    def test_blooming_now_matches_previous_years(self):
        last_year = make_submission(status="approved", start=self.today - timedelta(days=367), end=self.today - timedelta(days=360))
        self.assertEqual(self.pins(blooming_now="true"), {last_year.specimen_id})

    def test_season_filter(self):
        year = self.today.year
        spring = make_submission(status="approved", start=self.today.replace(year=year, month=9, day=10),
                                 end=self.today.replace(year=year, month=10, day=10))
        summer_wrap = make_submission(status="approved", start=self.today.replace(year=year, month=12, day=20),
                                      end=self.today.replace(year=year + 1, month=1, day=20))
        self.assertEqual(self.pins(season="spring"), {spring.specimen_id})   # southern hemisphere box
        self.assertEqual(self.pins(season="summer"), {summer_wrap.specimen_id})

    def test_near_filter(self):
        close = make_submission(status="approved", lat=-37.81, lng=144.96)
        make_submission(status="approved", lat=-37.6, lng=145.4)
        self.assertEqual(self.pins(near="-37.81,144.96", radius_km=5), {close.specimen_id})

    def test_truncated_keeps_the_most_recently_observed(self):
        older = make_submission(observed_at=timezone.now() - timedelta(days=10))
        newer = make_submission(observed_at=timezone.now() - timedelta(days=1), lat=-37.7)
        with override_settings(BLOOM={**settings.BLOOM, "MAP_PIN_LIMIT": 1}):
            res = self.client.get("/api/v1/map/pins", {"bbox": BBOX}).data
        self.assertTrue(res["truncated"])
        self.assertEqual([p["id"] for p in res["results"]], [newer.specimen_id])
        self.assertNotEqual(older.specimen_id, newer.specimen_id)

    def test_bad_params(self):
        for params in ({}, {"bbox": "1,2,3"}, {"bbox": "145,-37,144,-38"}, {"bbox": BBOX, "season": "monsoon"}):
            self.assertEqual(self.client.get("/api/v1/map/pins", params).status_code, 400, params)


class SpecimenDetailTests(APITestCase):
    def setUp(self):
        self.plant = make_plant("Golden Wattle", "Acacia pycnantha", growth_habit="tree")

    def get(self, specimen_id, expect=200):
        res = self.client.get(f"/api/v1/specimens/{specimen_id}")
        self.assertEqual(res.status_code, expect, getattr(res, "data", None))
        return res.data

    def test_detail_lists_submission_history_newest_observed_first(self):
        older = make_submission(plant=self.plant, observed_at=timezone.now() - timedelta(days=365))
        newer = make_submission(plant=self.plant, lat=-37.81365, observed_at=timezone.now() - timedelta(days=2))
        make_submission(plant=self.plant, lat=-37.81362, status="removed")
        data = self.get(older.specimen_id)

        self.assertEqual(data["id"], older.specimen_id)
        self.assertEqual(data["plant"]["scientific_name"], "Acacia pycnantha")
        self.assertEqual(data["data_source"], "community")
        self.assertEqual(data["submission_count"], 2)
        self.assertEqual([s["id"] for s in data["submissions"]["results"]], [str(newer.id), str(older.id)])
        self.assertEqual(data["submissions"]["results"][0]["specimen_id"], str(newer.specimen_id))
        self.assertIsNone(data["photo_credit"])
        self.assertEqual(data["external_sightings"], [])

    def test_external_only_specimen_shows_credit(self):
        sighting = make_external_sighting(plant=self.plant, photo_attribution="(c) Someone")
        data = self.get(sighting.specimen_id)
        self.assertEqual(data["data_source"], "external")
        self.assertEqual(data["photo_credit"]["attribution"], "(c) Someone")
        self.assertIn("external/inaturalist/", data["photo_url"])
        self.assertEqual(len(data["external_sightings"]), 1)
        self.assertEqual(data["external_sightings"][0]["photo_credit"]["license"], "cc-by")
        self.assertEqual(data["submissions"]["results"], [])

    def test_hidden_cases_are_404(self):
        self.get("00000000-0000-4000-8000-000000000000", expect=404)
        removed = make_submission(plant=self.plant, status="removed", lat=-37.7)
        self.get(removed.specimen_id, expect=404)
        pending = make_submission(plant=make_plant("Unchecked", status="pending"))
        self.get(pending.specimen_id, expect=404)



class ExternalPhotoAccessTests(TempMediaMixin, APITestCase):
    def test_imported_photo_is_public_with_its_plant(self):
        sighting = make_external_sighting(plant=make_plant())
        self.put_photo(sighting.photo_key)
        self.assertEqual(self.client.get(f"/api/v1/photos/{sighting.photo_key}").status_code, 302)

    def test_imported_photo_of_a_pending_plant_is_not_public(self):
        sighting = make_external_sighting(plant=make_plant("Unchecked", status="pending"))
        self.put_photo(sighting.photo_key)
        self.assertEqual(self.client.get(f"/api/v1/photos/{sighting.photo_key}").status_code, 404)
