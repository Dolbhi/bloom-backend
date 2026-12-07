from datetime import date, timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APITestCase

from core.tests.factories import make_plant, make_submission
from plants import weather
from plants.prediction import predict_for_plant


def flat_series(start, end, tmin, tmax):
    return [(start + timedelta(days=i), tmin, tmax) for i in range((end - start).days + 1)]


def warming_series(start, end):
    """Cool (5°C mean) until 10 May, then warm (15°C mean) for the rest of the season."""
    values = []
    day = start
    while day <= end:
        values.append((day, 4.0, 6.0) if day < date(2026, 5, 11) else (day, 10.0, 20.0))
        day += timedelta(days=1)
    return values


class ThermalPredictionTests(TestCase):
    def setUp(self):
        cache.clear()

    @patch("plants.prediction.weather.temperature_series")
    def test_gdd_prediction_without_chilling(self, temperature_series):
        today = date(2026, 1, 10)
        temperature_series.side_effect = lambda lat, lng, start, end, at: flat_series(start, end, 10.0, 20.0)
        plant = make_plant(gdd_base_temp_c=10, gdd_threshold=100, bloom_duration_days=10)

        prediction = predict_for_plant(plant, lat=-37.8, lng=144.9, today=today)

        self.assertEqual(prediction["method"], "thermal_time")
        self.assertEqual(prediction["start"], "01-20")
        self.assertEqual(prediction["end"], "01-29")
        self.assertEqual(prediction["bloom_duration_days"], 10)
        self.assertEqual(prediction["gdd_accumulated"], 50.0)
        self.assertEqual(prediction["dormancy_break"], "2026-01-01")
        self.assertIn("Thermal-time model", prediction["summary"])

    @patch("plants.prediction.weather.temperature_series")
    def test_gdd_prediction_with_utah_chilling(self, temperature_series):
        today = date(2026, 5, 20)
        temperature_series.side_effect = lambda lat, lng, start, end, at: warming_series(start, end)
        plant = make_plant(
            gdd_base_temp_c=10, gdd_threshold=100, bloom_duration_days=7, chill_units_required=5
        )

        prediction = predict_for_plant(plant, lat=-37.8, lng=144.9, today=today)

        self.assertEqual(prediction["method"], "chill_gdd")
        self.assertEqual(prediction["dormancy_break"], "2026-05-05")
        self.assertEqual(prediction["chill_units_required"], 5.0)
        self.assertEqual(prediction["chill_units_accumulated"], 5.0)
        self.assertEqual(prediction["start"], "05-30")
        self.assertEqual(prediction["end"], "06-05")
        self.assertIn("Chill + thermal-time model", prediction["summary"])

    @patch("plants.prediction.weather.temperature_series")
    def test_far_future_uses_last_years_sighting(self, temperature_series):
        today = date(2026, 1, 10)
        temperature_series.side_effect = lambda lat, lng, start, end, at: flat_series(start, end, 10.0, 20.0)
        plant = make_plant(gdd_base_temp_c=10, gdd_threshold=10_000_000, bloom_duration_days=7)
        make_submission(plant=plant, start=date(2025, 3, 12), end=date(2025, 3, 20))

        prediction = predict_for_plant(plant, lat=-37.8, lng=144.9, today=today)

        self.assertEqual(prediction["method"], "historical")
        self.assertEqual(prediction["fallback_reason"], "beyond_climate_horizon")
        self.assertEqual(
            prediction["historical_reference"], {"year": 2025, "first_bloom": "2025-03-12"}
        )
        self.assertEqual(prediction["summary"], "Last year this plant first bloomed around March 12.")

    @patch("plants.prediction.weather.temperature_series")
    def test_weather_failure_falls_back_to_history(self, temperature_series):
        today = date(2026, 1, 10)
        temperature_series.side_effect = weather.WeatherUnavailable("offline")
        plant = make_plant(gdd_base_temp_c=10, gdd_threshold=100)
        make_submission(plant=plant, start=date(2025, 3, 12), end=date(2025, 3, 20))

        prediction = predict_for_plant(plant, lat=-37.8, lng=144.9, today=today)

        self.assertEqual(prediction["method"], "historical")
        self.assertEqual(prediction["fallback_reason"], "weather_unavailable")

    @patch("plants.prediction.weather.temperature_series")
    def test_unparameterised_plant_never_calls_weather(self, temperature_series):
        plant = make_plant()
        make_submission(plant=plant, start=date(2025, 3, 12), end=date(2025, 3, 20))

        prediction = predict_for_plant(plant, today=date(2026, 1, 10))

        temperature_series.assert_not_called()
        self.assertEqual(prediction["method"], "historical")
        self.assertNotIn("fallback_reason", prediction)

    @patch("plants.prediction.weather.temperature_series")
    def test_prediction_is_cached_after_first_detail_request(self, temperature_series):
        today = date(2026, 1, 10)
        temperature_series.side_effect = lambda lat, lng, start, end, at: flat_series(start, end, 10.0, 20.0)
        plant = make_plant(gdd_base_temp_c=10, gdd_threshold=100, bloom_duration_days=10)

        first = predict_for_plant(plant, lat=-37.8, lng=144.9, today=today)
        second = predict_for_plant(plant, lat=-37.8, lng=144.9, today=today)

        self.assertEqual(temperature_series.call_count, 1)
        self.assertEqual(first, second)


class ThermalPlantDetailTests(APITestCase):
    def setUp(self):
        cache.clear()

    @patch("plants.prediction.timezone.localdate")
    @patch("plants.prediction.weather.temperature_series")
    def test_detail_returns_thermal_prediction_and_hides_internal_keys(self, temperature_series, localdate):
        localdate.return_value = date(2026, 1, 10)
        temperature_series.side_effect = lambda lat, lng, start, end, at: flat_series(start, end, 10.0, 20.0)
        plant = make_plant(gdd_base_temp_c=10, gdd_threshold=100, bloom_duration_days=10)

        res = self.client.get(f"/api/v1/plants/{plant.id}", {"lat": -37.8, "lng": 144.9})

        self.assertEqual(res.status_code, 200, res.data)
        prediction = res.data["prediction"]
        self.assertEqual(prediction["method"], "thermal_time")
        self.assertEqual(prediction["start"], "01-20")
        self.assertNotIn("_start_doy", prediction)
        self.assertNotIn("_end_doy", prediction)
