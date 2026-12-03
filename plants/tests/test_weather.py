from datetime import date, timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase

from plants import weather


class WeatherParsingTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_parse_daily_skips_missing_values(self):
        payload = {
            "daily": {
                "time": ["2026-03-01", "2026-03-02", "bad-date"],
                "temperature_2m_max": [20.0, None, 21.0],
                "temperature_2m_min": [10.0, 9.0, 11.0],
            }
        }
        self.assertEqual(weather._parse_daily(payload), {date(2026, 3, 1): (10.0, 20.0)})

    @patch("plants.weather._forecast")
    @patch("plants.weather._archive")
    def test_daily_temperatures_merges_archive_and_forecast(self, archive, forecast):
        today = date(2026, 3, 20)
        archive.return_value = {
            date(2026, 3, 1): (1.0, 2.0),
            date(2026, 3, 15): (3.0, 4.0),
        }
        forecast.return_value = {
            date(2026, 3, 16): (5.0, 6.0),
            date(2026, 3, 20): (7.0, 8.0),
        }

        values = weather.daily_temperatures(-37.8, 144.9, date(2026, 3, 1), date(2026, 3, 20), today)

        self.assertEqual(values[date(2026, 3, 1)], (1.0, 2.0))
        self.assertEqual(values[date(2026, 3, 16)], (5.0, 6.0))
        self.assertEqual(values[date(2026, 3, 20)], (7.0, 8.0))

    @patch("plants.weather._archive")
    def test_climatology_averages_same_day_across_years(self, archive):
        archive.return_value = {
            date(2024, 3, 1): (5.0, 15.0),
            date(2025, 3, 1): (7.0, 17.0),
        }
        normals = weather.climatology(-37.8, 144.9, date(2026, 3, 20))
        self.assertEqual(normals[(3, 1)], (6.0, 16.0))

    @patch("plants.weather.climatology")
    @patch("plants.weather.daily_temperatures")
    def test_temperature_series_blends_forecast_with_climatology(self, daily, climatology):
        today = date(2026, 3, 20)
        start = date(2026, 3, 1)
        end = date(2026, 3, 21)
        daily.return_value = {
            start + timedelta(days=i): (1.0, 2.0) for i in range(20)
        }
        climatology.return_value = {(3, 21): (3.0, 4.0)}

        values = weather.temperature_series(-37.8, 144.9, start, end, today)

        self.assertEqual(len(values), 21)
        self.assertEqual(values[0], (start, 1.0, 2.0))
        self.assertEqual(values[-1], (end, 3.0, 4.0))
