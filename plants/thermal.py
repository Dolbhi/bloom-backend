"""
Thermal-time models for bloom prediction.

Growing degree days (GDD) measure accumulated warmth above a species-specific base
temperature. The Utah chill-unit model estimates accumulated winter chilling; a species
that needs chilling is considered out of dormancy once its required units are reached.

These functions are deliberately pure: they take ``(date, tmin, tmax)`` series and return
dates/values. That keeps the models easy to test and leaves room for a future dynamic or
photoperiod-aware model to consume the same weather series.
"""

# Utah model: chill units contributed by a day, based on its mean temperature (°C).
# Values outside 1.4–18°C follow the standard Utah weighted table.
_UTAH_BANDS = (
    (1.4, 0.0),
    (2.4, 0.5),
    (9.1, 1.0),
    (12.4, 0.5),
    (15.9, 0.0),
    (18.0, -0.5),
)


def growing_degree_day(tmin, tmax, base_temp):
    """Warmth above ``base_temp`` for one day. Never negative."""
    return max(0.0, ((tmin + tmax) / 2.0) - base_temp)


def utah_chill_unit(tmin, tmax):
    """Chill units for one day under the Utah weighted-temperature model."""
    mean = (tmin + tmax) / 2.0
    for upper, units in _UTAH_BANDS:
        if mean < upper:
            return units
    return -1.0


def gdd_total(series, start, end, base_temp):
    """Accumulated GDD between ``start`` and ``end`` (inclusive)."""
    return sum(
        growing_degree_day(tmin, tmax, base_temp)
        for day, tmin, tmax in series
        if start <= day <= end
    )


def chill_total(series, start, end):
    """Accumulated Utah chill units between ``start`` and ``end`` (inclusive)."""
    return sum(utah_chill_unit(tmin, tmax) for day, tmin, tmax in series if start <= day <= end)


def first_chill_date(series, start, required):
    """First date on/after ``start`` where accumulated chill reaches ``required``."""
    if required <= 0:
        return start
    total = 0.0
    for day, tmin, tmax in series:
        if day < start:
            continue
        total += utah_chill_unit(tmin, tmax)
        if total >= required:
            return day
    return None


def first_gdd_date(series, start, base_temp, threshold):
    """First date on/after ``start`` where accumulated GDD reaches ``threshold``."""
    if threshold <= 0:
        return start
    total = 0.0
    for day, tmin, tmax in series:
        if day < start:
            continue
        total += growing_degree_day(tmin, tmax, base_temp)
        if total >= threshold:
            return day
    return None
