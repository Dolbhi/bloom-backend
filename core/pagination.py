from datetime import datetime

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter
from rest_framework.pagination import CursorPagination as BaseCursorPagination


CURSOR_PARAMETERS = [
    OpenApiParameter("cursor", OpenApiTypes.STR, description="Opaque cursor from the next or previous link"),
    OpenApiParameter("limit", OpenApiTypes.INT, description="Page size, default 20 and maximum 50"),
]


class CursorPagination(BaseCursorPagination):
    page_size = 20
    page_size_query_param = "limit"
    max_page_size = 50
    ordering = "-created_at"


class QueueCursorPagination(CursorPagination):
    # Queue items carry a synthetic sort key so cursor pagination can combine
    # report weight (highest first) with the age tie-breaker.
    ordering = "_queue_key"

    def paginate_queryset(self, queryset, request, view=None):
        return super().paginate_queryset(CursorList(queryset), request, view)

    def _get_position_from_instance(self, instance, ordering):
        return str(instance[ordering[0].lstrip("-")])

    def get_paginated_response(self, data):
        cleaned = [
            {key: value for key, value in item.items() if not key.startswith("_")}
            for item in data
        ]
        return super().get_paginated_response(cleaned)


class CursorList(list):
    def order_by(self, *ordering):
        items = list(self)
        for field in reversed(ordering):
            name = field.lstrip("-")
            items.sort(key=lambda item: item[name], reverse=field.startswith("-"))
        return CursorList(items)

    def filter(self, **lookups):
        items = list(self)
        for expression, target in lookups.items():
            field, lookup = expression.rsplit("__", 1)
            if lookup not in ("gt", "lt"):
                raise ValueError(f"Unsupported cursor lookup: {lookup}")

            def matches(item):
                value = item[field]
                if isinstance(value, datetime) and isinstance(target, str):
                    value = value.isoformat()
                if lookup == "gt":
                    return value > target
                return value < target

            items = [item for item in items if matches(item)]
        return CursorList(items)

    def reverse(self):
        return CursorList(reversed(self))
