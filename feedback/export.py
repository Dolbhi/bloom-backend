"""Shared CSV/JSON export for Django admin and `manage.py export_feedback`.

Includes the user ID but never the email address.
"""

import csv
import json

from django.core.serializers.json import DjangoJSONEncoder

COLUMNS = [
    "id",
    "created_at",
    "event",
    "kind",
    "rating",
    "area",
    "message",
    "status",
    "staff_note",
    "logged_in",
    "user_id",
    "device_id",
    "platform",
    "app_version",
]

# A cell starting with one of these runs as a formula when the CSV is opened in Excel or
# Google Sheets. Messages come from the public, so such cells get a leading apostrophe.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def rows(queryset):
    for item in queryset.order_by("created_at").iterator():
        yield {
            "id": str(item.id),
            "created_at": item.created_at.isoformat(),
            "event": item.event,
            "kind": item.kind,
            "rating": item.rating,
            "area": item.area,
            "message": item.message,
            "status": item.status,
            "staff_note": item.staff_note,
            "logged_in": item.user_id is not None,
            "user_id": str(item.user_id) if item.user_id else None,
            "device_id": str(item.device_id) if item.device_id else None,
            "platform": item.platform,
            "app_version": item.app_version,
        }


def _safe_cell(value):
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return "" if value is None else value


def write_csv(queryset, stream):
    """Writes the rows to a text stream. Returns how many were written."""
    writer = csv.DictWriter(stream, fieldnames=COLUMNS)
    writer.writeheader()
    count = 0
    for row in rows(queryset):
        writer.writerow({key: _safe_cell(value) for key, value in row.items()})
        count += 1
    return count


def write_json(queryset, stream):
    data = list(rows(queryset))
    json.dump(data, stream, cls=DjangoJSONEncoder, ensure_ascii=False, indent=2)
    stream.write("\n")
    return len(data)
