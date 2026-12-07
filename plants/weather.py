"""
Open-Meteo daily temperature access for the thermal-time bloom model.

Open-Meteo's free tier is non-commercial. We use the historical archive for days that are
old enough to be settled and the forecast endpoint for the last few observed days plus the
forecast horizon. Dates further out are filled from a per-day climatology (the average of
the last few complete years), which lets the GDD model blend observed/forecast weather with
historical normals.

All network responses are cached through Django's cache. Failures raise WeatherUnavailable;
callers fall back to the historical-sighting prediction.
"""
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
DAILY_FIELDS = "temperature_2m_max,temperature_2m_min"


class WeatherUnavailable(Exception):
    """Raised when Open-Meteo cannot provide usable daily temperatures."""


def _setting(name, default):
    return settings.BLOOM.get(name, default)


def _cache_key(source, lat, lng, start, end):
    return f"bloom:weather:{source}:{lat:.3f}:{lng:.3f}:{start.isoformat()}:{end.isoformat()}"


def _request_json(url, params):
    query = urllib.parse.urlencode(params)
    request = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": "Bloom-API/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=_setting("WEATHER_TIMEOUT_SECONDS", 10)) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise WeatherUnavailable(f"Open-Meteo request failed: {exc}") from exc


def _parse_daily(payload):
    """Turn an Open-Meteo daily response into {date: (tmin, tmax)}."""
    daily = payload.get("daily") or {}
    times = daily.get("time") or []
    maxima = daily.get("temperature_2m_max") or []
    minima = daily.get("temperature_2m_min") or []
    values = {}
    for raw_date, tmax, tmin in zip(times, maxima, minima):
        if tmax is None or tmin is None:
            continue
        try:
            day = date.fromisoformat(raw_date)
        except (TypeError, ValueError):
            continue
        values[day] = (float(tmin), float(tmax))
    return values


def _cached(source, lat, lng, start, end, seconds, loader):
    key = _cache_key(source, lat, lng, start, end)
    cached = cache.get(key)
    if cached is not None:
        return cached
    values = loader()
    cache.set(key, values, seconds)
    return values


def _archive(lat, lng, start, end):
    def load():
        payload = _request_json(
            ARCHIVE_URL,
            {
                "latitude": lat,
                "longitude": lng,
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "daily": DAILY_FIELDS,
                "timezone": "auto",
            },
        )
        return _parse_daily(payload)

    return _cached(
        "archive", lat, lng, start, end, _setting("WEATHER_CACHE_SECONDS", 6 * 60 * 60), load
    )


def _forecast(lat, lng, start, end, today):
    def load():
        past_days = max(0, (today - start).days)
        forecast_days = max(1, min(16, (end - today).days + 1))
        payload = _request_json(
            FORECAST_URL,
            {
                "latitude": lat,
                "longitude": lng,
                "daily": DAILY_FIELDS,
                "timezone": "auto",
                "past_days": past_days,
                "forecast_days": forecast_days,
            },
        )
        return _parse_daily(payload)

    return _cached(
        "forecast", lat, lng, start, end, _setting("WEATHER_CACHE_SECONDS", 6 * 60 * 60), load
    )


def daily_temperatures(lat, lng, start, end, today=None):
    """Observed and forecast temperatures for [start, end], as {date: (tmin, tmax)}.

    The archive is used up to ``ARCHIVE_LAG_DAYS`` ago (it lags real time); the forecast
    endpoint covers the recent gap and the future up to ``FORECAST_DAYS``.
    """
    today = today or timezone.localdate()
    if end < start:
        return {}

    values = {}
    lag = _setting("ARCHIVE_LAG_DAYS", 5)
    archive_end = min(end, today - timedelta(days=lag))
    if start <= archive_end:
        values.update(_archive(lat, lng, start, archive_end))

    forecast_start = max(start, today - timedelta(days=lag) + timedelta(days=1))
    forecast_end = min(end, today + timedelta(days=_setting("FORECAST_DAYS", 16)))
    if forecast_start <= forecast_end:
        values.update(_forecast(lat, lng, forecast_start, forecast_end, today))

    return {day: temps for day, temps in values.items() if start <= day <= end}


def climatology(lat, lng, today=None):
    """Average (tmin, tmax) per (month, day) over the last complete years."""
    today = today or timezone.localdate()
    years = max(1, _setting("CLIMATOLOGY_YEARS", 5))
    start = date(today.year - years, 1, 1)
    end = date(today.year - 1, 12, 31)

    def load():
        values = _archive(lat, lng, start, end)
        if not values:
            raise WeatherUnavailable("No historical weather data available.")
        totals = {}
        for day, (tmin, tmax) in values.items():
            key = (day.month, day.day)
            total = totals.setdefault(key, [0.0, 0.0, 0])
            total[0] += tmin
            total[1] += tmax
            total[2] += 1
        return {key: (total[0] / total[2], total[1] / total[2]) for key, total in totals.items()}

    return _cached(
        "climatology", lat, lng, start, end, _setting("CLIMATOLOGY_CACHE_SECONDS", 30 * 24 * 60 * 60), load
    )


def temperature_series(lat, lng, start, end, today=None):
    """Contiguous daily temperatures for [start, end], blending observations/forecast with climatology.

    Returns a list of ``(date, tmin, tmax)`` tuples in date order.
    """
    today = today or timezone.localdate()
    if end < start:
        return []

    horizon = today + timedelta(days=_setting("FORECAST_DAYS", 16))
    observed_end = min(end, horizon)
    values = daily_temperatures(lat, lng, start, observed_end, today)

    expected_observed = max(0, (observed_end - start).days + 1)
    needs_climatology = end > observed_end or len(values) < expected_observed
    normals = None
    if needs_climatology:
        try:
            normals = climatology(lat, lng, today)
        except WeatherUnavailable:
            if not values:
                raise

    series = []
    day = start
    while day <= end:
        if day in values:
            series.append((day, *values[day]))
        elif normals and (day.month, day.day) in normals:
            series.append((day, *normals[(day.month, day.day)]))
        else:
            # A missing day inside the observed window cannot be interpolated; skipping it
            # slightly under-counts GDD, which is safer than inventing a temperature.
            pass
        day += timedelta(days=1)

    if not series:
        raise WeatherUnavailable("No weather data available for the requested dates.")
    return series
