from datetime import date, timedelta

from django.test import SimpleTestCase

from plants import thermal


def series(start, days, tmin, tmax):
    return [(start + timedelta(days=i), tmin, tmax) for i in range(days)]


class GrowingDegreeDayTests(SimpleTestCase):
    def test_daily_gdd_is_capped_at_zero(self):
        self.assertEqual(thermal.growing_degree_day(10, 20, 10), 5.0)
        self.assertEqual(thermal.growing_degree_day(0, 10, 10), 0.0)

    def test_first_gdd_date(self):
        start = date(2026, 1, 1)
        weather_series = series(start, 10, 10, 20)  # 5 GDD per day
        self.assertEqual(thermal.first_gdd_date(weather_series, start, 10, 12), start + timedelta(days=2))
        self.assertIsNone(thermal.first_gdd_date(weather_series, start, 10, 1000))

    def test_total_only_counts_days_inside_the_window(self):
        start = date(2026, 1, 1)
        weather_series = series(start, 10, 10, 20)
        self.assertEqual(thermal.gdd_total(weather_series, start + timedelta(days=2), start + timedelta(days=4), 10), 15.0)


class UtahChillTests(SimpleTestCase):
    def test_utah_bands(self):
        self.assertEqual(thermal.utah_chill_unit(0, 2), 0.0)
        self.assertEqual(thermal.utah_chill_unit(4, 6), 1.0)
        self.assertEqual(thermal.utah_chill_unit(10, 10), 0.5)
        self.assertEqual(thermal.utah_chill_unit(20, 20), -1.0)

    def test_first_chill_date_accumulates_units(self):
        start = date(2026, 5, 1)
        weather_series = series(start, 10, 4, 6)  # 1 chill unit per day
        self.assertEqual(thermal.first_chill_date(weather_series, start, 5), start + timedelta(days=4))
        self.assertIsNone(thermal.first_chill_date(weather_series, start, 100))

    def test_zero_chill_requirement_breaks_dormancy_immediately(self):
        start = date(2026, 5, 1)
        self.assertEqual(thermal.first_chill_date([], start, 0), start)
