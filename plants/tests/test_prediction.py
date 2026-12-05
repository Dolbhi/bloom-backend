from datetime import date

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings

from core import bloom
from core.tests.factories import MELBOURNE, make_plant, make_submission
from plants.prediction import predict_for_plant, predict_from_windows, public

WINDOW = (date(2026, 8, 1), date(2026, 8, 31))


class PredictFromWindowsTests(SimpleTestCase):
    def test_no_windows_has_no_prediction(self):
        self.assertIsNone(predict_from_windows([], date(2026, 8, 15)))

    def test_single_window_uses_singular_summary_and_has_no_radius(self):
        prediction = predict_from_windows([WINDOW], date(2026, 8, 15))

        self.assertEqual(prediction["start"], "08-01")
        self.assertEqual(prediction["end"], "08-31")
        self.assertEqual(prediction["based_on"], 1)
        self.assertEqual(prediction["bloom_status"], bloom.BLOOMING_NOW)
        self.assertIn("(1 sighting)", prediction["summary"])
        self.assertNotIn("sightings", prediction["summary"])
        self.assertNotIn("within", prediction["summary"])
        self.assertNotIn("starts_in_days", prediction)

    def test_multiple_windows_use_plural_summary_and_radius(self):
        prediction = predict_from_windows(
            [WINDOW, (date(2026, 8, 3), date(2026, 9, 2))],
            date(2026, 8, 15),
            within_km=25,
        )

        self.assertEqual(prediction["based_on"], 2)
        self.assertIn("(2 sightings within 25 km)", prediction["summary"])

    @override_settings(BLOOM={**settings.BLOOM, "BLOOMING_SOON_DAYS": 10})
    def test_soon_prediction_reports_days_until_the_start(self):
        prediction = predict_from_windows([WINDOW], date(2026, 7, 25))

        self.assertEqual(prediction["bloom_status"], bloom.BLOOMING_SOON)
        self.assertEqual(prediction["starts_in_days"], 7)

    def test_public_strips_internal_keys(self):
        prediction = predict_from_windows([WINDOW], date(2026, 8, 15))

        self.assertIn("_start_doy", prediction)
        self.assertIn("_end_doy", prediction)
        cleaned = public(prediction)
        self.assertNotIn("_start_doy", cleaned)
        self.assertNotIn("_end_doy", cleaned)
        self.assertEqual(cleaned["start"], prediction["start"])
        self.assertIsNone(public(None))


class PredictForPlantTests(TestCase):
    def setUp(self):
        self.plant = make_plant("Golden Wattle")
        self.today = date(2026, 8, 15)

    def test_counts_only_approved_sightings_of_the_plant(self):
        make_submission(plant=self.plant, status="approved", start=WINDOW[0], end=WINDOW[1])
        make_submission(plant=self.plant, status="removed", start=WINDOW[0], end=WINDOW[1])
        make_submission(plant=make_plant("Other"), status="approved", start=WINDOW[0], end=WINDOW[1])

        prediction = predict_for_plant(self.plant.id, today=self.today)

        self.assertEqual(prediction["based_on"], 1)

    def test_no_approved_sightings_has_no_prediction(self):
        make_submission(plant=self.plant, status="hidden", start=WINDOW[0], end=WINDOW[1])

        self.assertIsNone(predict_for_plant(self.plant.id, today=self.today))

    def test_location_limits_evidence_to_nearby_sightings(self):
        lat, lng = MELBOURNE
        make_submission(plant=self.plant, status="approved", lat=lat, lng=lng,
                        start=WINDOW[0], end=WINDOW[1])
        make_submission(plant=self.plant, status="approved", lat=-33.86, lng=151.21,
                        start=WINDOW[0], end=WINDOW[1])

        prediction = predict_for_plant(self.plant.id, lat=lat, lng=lng, today=self.today)

        self.assertEqual(prediction["based_on"], 1)
        self.assertIn("within", prediction["summary"])


class BloomBoundaryTests(SimpleTestCase):
    def test_window_endpoints_are_inclusive(self):
        self.assertTrue(bloom.in_window(90, 90, 120))
        self.assertTrue(bloom.in_window(120, 90, 120))
        self.assertFalse(bloom.in_window(89, 90, 120))
        self.assertFalse(bloom.in_window(121, 90, 120))

    def test_soon_boundary_is_inclusive(self):
        self.assertEqual(bloom.window_status(80, 90, 120, 10), (bloom.BLOOMING_SOON, 10))
        self.assertEqual(bloom.window_status(80, 90, 120, 9), (bloom.NOT_BLOOMING, None))

    def test_identical_and_touching_windows_overlap(self):
        self.assertTrue(bloom.windows_overlap(90, 120, 90, 120))
        self.assertTrue(bloom.windows_overlap(90, 120, 120, 150))
        self.assertFalse(bloom.windows_overlap(90, 120, 121, 150))

    def test_days_until_wraps_across_the_new_year(self):
        self.assertEqual(bloom.days_until(360, 5), 10)
        self.assertEqual(bloom.days_until(100, 100), 0)
