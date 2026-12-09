"""
Bloom prediction (F9).

There are two models:

* Thermal time (GDD) for plants with ``gdd_base_temp_c`` and ``gdd_threshold``. If the
  plant also has ``chill_units_required``, the Utah model is used to find when dormancy
  breaks before GDD accumulation starts. Daily temperatures come from Open-Meteo; beyond
  the forecast horizon they are blended with historical climatology.
* Historical sighting windows for everything else (and as a fallback when the thermal
  model cannot run, e.g. missing weather or a prediction too far beyond the climate
  horizon). This is the circular mean of the bloom windows of approved submissions and
  imported external sightings.

Predictions are computed lazily and cached when a plant's detail is requested. The cache
key includes the plant's parameter timestamp and a fingerprint of its approved sightings,
so edits/or removals invalidate it automatically.
"""
from collections import defaultdict
from datetime import date, timedelta

from django.conf import settings
from django.contrib.gis.measure import D
from django.core.cache import cache
from django.db.models import Count, Max
from django.utils import timezone

from core import bloom
from core.choices import PlantStatus, SubmissionStatus
from core.params import point
from specimens.models import ExternalSighting
from submissions.models import Submission

from . import thermal, weather
from .models import Plant


def _confidence_label(value):
    if value >= 0.7:
        return "high"
    if value >= 0.45:
        return "medium"
    return "low"


def _historical_reference(windows):
    """The earliest recorded bloom start in the most recent year with sightings."""
    by_year = {}
    for start, _ in windows:
        by_year.setdefault(start.year, []).append(start)
    if not by_year:
        return None
    year = max(by_year)
    first = min(by_year[year])
    return {"year": year, "first_bloom": first.isoformat()}


def _fallback_summary(reference, today):
    first = date.fromisoformat(reference["first_bloom"])
    prefix = "Last year" if reference["year"] == today.year - 1 else f"In {reference['year']}"
    return f"{prefix} this plant first bloomed around {first:%B} {first.day}."


def _historical_confidence(windows):
    n = len(windows)
    return min(0.85, 0.35 + min(0.4, n * 0.06))


def _payload(start_doy, end_doy, today, *, method, confidence, summary, based_on, windows=None, extra=None):
    status, starts_in = bloom.window_status(
        bloom.day_of_year(today), start_doy, end_doy, settings.BLOOM["BLOOMING_SOON_DAYS"]
    )
    result = {
        "method": method,
        "start": bloom.doy_to_mmdd(start_doy),
        "end": bloom.doy_to_mmdd(end_doy),
        "based_on": based_on,
        "bloom_status": status,
        "summary": summary,
        "confidence": round(confidence, 2),
        "confidence_label": _confidence_label(confidence),
        "_start_doy": start_doy,
        "_end_doy": end_doy,
    }
    if starts_in is not None:
        result["starts_in_days"] = starts_in
    if windows:
        reference = _historical_reference(windows)
        if reference:
            result["historical_reference"] = reference
    if extra:
        result.update({key: value for key, value in extra.items() if value is not None})
    return result


def predict_from_windows(windows, today, within_km=None, fallback_reason=None):
    """windows: list of (bloom_start, bloom_end) dates. Returns the prediction dict or None."""
    if not windows:
        return None
    start = bloom.circular_mean_doy([bloom.day_of_year(s) for s, _ in windows])
    end = bloom.circular_mean_doy([bloom.day_of_year(e) for _, e in windows])
    n = len(windows)
    where = f" within {within_km} km" if within_km else ""
    summary = (
        f"Usually blooms {bloom.describe_doy(start)} to {bloom.describe_doy(end)} "
        f"({n} sighting{'s' if n != 1 else ''}{where})"
    )
    reference = _historical_reference(windows)
    if fallback_reason and reference:
        summary = _fallback_summary(reference, today)
    return _payload(
        start,
        end,
        today,
        method="historical",
        confidence=_historical_confidence(windows),
        summary=summary,
        based_on=n,
        windows=windows,
        extra={"fallback_reason": fallback_reason},
    )


def public(prediction):
    """Drop internal keys before sending to the app."""
    if prediction is None:
        return None
    return {k: v for k, v in prediction.items() if not k.startswith("_")}


def _near(qs, lat, lng):
    if lat is None:
        return qs
    return qs.filter(location__dwithin=(point(lat, lng), D(km=settings.BLOOM["PREDICTION_RADIUS_KM"])))


def _approved(lat=None, lng=None):
    return _near(Submission.objects.filter(status=SubmissionStatus.APPROVED), lat, lng)


def _external(lat=None, lng=None):
    return _near(ExternalSighting.objects.all(), lat, lng)


def _windows(plant_id, lat=None, lng=None):
    """Bloom windows of approved submissions plus imported sightings (the baseline data)."""
    fields = ("bloom_start", "bloom_end")
    return [
        *_approved(lat, lng).filter(plant_id=plant_id).values_list(*fields),
        *_external(lat, lng).filter(plant_id=plant_id).values_list(*fields),
    ]


def _location_for(plant, lat, lng):
    """Use the caller's location when supplied, otherwise the newest observation of the plant."""
    if lat is not None and lng is not None:
        return lat, lng
    location = (
        plant.submissions.filter(status=SubmissionStatus.APPROVED)
        .order_by("-observed_at")
        .values_list("location", flat=True)
        .first()
    ) or plant.external_sightings.order_by("-observed_at").values_list("location", flat=True).first()
    if location is None:
        return None
    return location.y, location.x


def _chill_season_start(lat, today):
    """Start of the most recent chill-accumulation season.

    Southern-hemisphere winter chilling starts around May; northern around November.
    If this year's start is still in the future, use the previous year's start.
    """
    month = 11 if lat >= 0 else 5
    start = date(today.year, month, 1)
    if start > today:
        start = date(today.year - 1, month, 1)
    return start


def _thermal_confidence(crossing, today, forecast_until, based_on):
    days_ahead = max(0, (crossing - today).days)
    if crossing <= forecast_until:
        base = 0.8 - min(0.1, days_ahead * 0.005)
    else:
        beyond = (crossing - forecast_until).days
        base = 0.55 - min(0.3, beyond * 0.003)
    return max(0.1, min(0.9, base + min(0.12, based_on * 0.03)))


def _thermal_prediction(plant, windows, lat, lng, today):
    """Return (prediction, fallback_reason). reason is None when the plant is not parameterised."""
    base_temp = plant.gdd_base_temp_c
    threshold = plant.gdd_threshold
    if base_temp is None or threshold is None:
        return None, None
    if not settings.BLOOM.get("WEATHER_ENABLED", True):
        return None, "weather_disabled"

    location = _location_for(plant, lat, lng)
    if location is None:
        return None, "location_missing"
    plant_lat, plant_lng = location

    duration = plant.bloom_duration_days or settings.BLOOM.get("DEFAULT_BLOOM_DURATION_DAYS", 14)
    duration = max(1, int(duration))
    chill_required = plant.chill_units_required or 0

    if chill_required > 0:
        series_start = _chill_season_start(plant_lat, today)
    else:
        series_start = date(today.year, 1, 1)

    horizon_days = max(1, settings.BLOOM.get("MAX_PREDICTION_DAYS", 120))
    series_end = today + timedelta(days=horizon_days)

    try:
        series = weather.temperature_series(plant_lat, plant_lng, series_start, series_end, today)
    except weather.WeatherUnavailable:
        return None, "weather_unavailable"

    if chill_required > 0:
        dormancy_break = thermal.first_chill_date(series, series_start, chill_required)
        if dormancy_break is None:
            return None, "dormancy_not_broken"
    else:
        dormancy_break = series_start

    crossing = thermal.first_gdd_date(series, dormancy_break, base_temp, threshold)
    if crossing is None:
        return None, "beyond_climate_horizon"

    end_date = crossing + timedelta(days=duration - 1)
    if end_date < today:
        # This season has already finished; show the historical signal instead.
        return None, "season_complete"

    forecast_until = today + timedelta(days=settings.BLOOM.get("FORECAST_DAYS", 16))
    confidence = _thermal_confidence(crossing, today, forecast_until, len(windows))
    start_doy = bloom.day_of_year(crossing)
    end_doy = bloom.day_of_year(end_date)
    model_name = "Chill + thermal-time" if chill_required > 0 else "Thermal-time"
    n = len(windows)
    sightings = f", {n} sighting{'s' if n != 1 else ''}" if n else ""
    summary = (
        f"{model_name} model predicts blooming {bloom.describe_doy(start_doy)} to "
        f"{bloom.describe_doy(end_doy)} (GDD {threshold:g} at base {base_temp:g}°C{sightings})"
    )

    gdd_accumulated = thermal.gdd_total(series, dormancy_break, min(today, series_end), base_temp)
    chill_accumulated = (
        thermal.chill_total(series, series_start, dormancy_break) if chill_required > 0 else None
    )
    return _payload(
        start_doy,
        end_doy,
        today,
        method="chill_gdd" if chill_required > 0 else "thermal_time",
        confidence=confidence,
        summary=summary,
        based_on=n,
        windows=windows,
        extra={
            "gdd_base_temp_c": base_temp,
            "gdd_threshold": threshold,
            "gdd_accumulated": round(max(0.0, gdd_accumulated), 1),
            "bloom_duration_days": duration,
            "chill_units_required": chill_required if chill_required > 0 else None,
            "chill_units_accumulated": round(chill_accumulated, 1) if chill_accumulated is not None else None,
            "dormancy_break": dormancy_break.isoformat(),
            "forecast_until": forecast_until.isoformat(),
        },
    ), None


def _prediction_cache_key(plant, lat, lng, today):
    def fingerprint(qs):
        stats = qs.aggregate(count=Count("id"), latest=Max("updated_at"))
        return f"{stats['count']}:{stats['latest'].isoformat() if stats['latest'] else '-'}"

    location = "-" if lat is None else f"{lat:.3f},{lng:.3f}"
    updated = plant.updated_at.isoformat() if plant.updated_at else "-"
    submissions = fingerprint(plant.submissions.filter(status=SubmissionStatus.APPROVED))
    externals = fingerprint(plant.external_sightings.all())
    return (
        f"bloom:prediction:{plant.pk}:{updated}:{submissions}:{externals}:"
        f"{location}:{today.isoformat()}"
    )


def predict_for_plant(plant, lat=None, lng=None, today=None):
    """Prediction for a plant, cached after the first detail request."""
    today = today or timezone.localdate()
    if not isinstance(plant, Plant):
        plant = Plant.objects.get(pk=plant)

    key = _prediction_cache_key(plant, lat, lng, today)
    cached = cache.get(key)
    if cached is not None:
        return cached.get("prediction")

    windows = _windows(plant.id, lat, lng)
    km = settings.BLOOM["PREDICTION_RADIUS_KM"] if lat is not None else None

    prediction, fallback_reason = _thermal_prediction(plant, windows, lat, lng, today)
    if prediction is None and windows:
        prediction = predict_from_windows(windows, today, km, fallback_reason=fallback_reason)

    cache.set(key, {"prediction": prediction}, settings.BLOOM.get("PREDICTION_CACHE_SECONDS", 6 * 60 * 60))
    return prediction


def predict_nearby(lat, lng, today=None):
    """Prediction for every approved plant with approved or imported sightings near (lat, lng).
    Returns list of (plant_id, common_name, prediction)."""
    today = today or timezone.localdate()
    fields = ("plant_id", "plant__common_name", "bloom_start", "bloom_end")
    rows = [
        *_approved(lat, lng).filter(plant__status=PlantStatus.APPROVED).values_list(*fields),
        *_external(lat, lng).filter(plant__status=PlantStatus.APPROVED).values_list(*fields),
    ]
    grouped = defaultdict(list)
    names = {}
    for plant_id, name, start, end in rows:
        grouped[plant_id].append((start, end))
        names[plant_id] = name
    km = settings.BLOOM["PREDICTION_RADIUS_KM"]
    results = [(pid, names[pid], predict_from_windows(windows, today, km)) for pid, windows in grouped.items()]
    return sorted(results, key=lambda r: r[1].lower())
