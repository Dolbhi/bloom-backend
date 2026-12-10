from django.conf import settings
from django.contrib.gis.geos import Polygon
from django.contrib.gis.measure import D
from django.db.models import Prefetch
from django.http import Http404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from core import bloom, params
from core.choices import DataSource, SubmissionStatus
from core.pagination import CURSOR_PARAMETERS
from core.serializers import paginate_nested
from core.storage import photo_url
from submissions.models import Submission, SubmissionPhoto
from submissions.serializers import GallerySubmissionSerializer

from .models import ExternalSighting, Specimen
from .queries import data_source, visible_specimens, with_summary
from .serializers import MapPinsResponseSerializer, SpecimenDetailSerializer

EXTERNAL_SIGHTINGS_LIMIT = 20


def _summary_fields(specimen, request, today):
    status, _ = bloom.dates_status(specimen.bloom_start, specimen.bloom_end, today,
                                   settings.BLOOM["BLOOMING_SOON_DAYS"])
    key = specimen.latest_photo_key
    return {
        "id": specimen.id,
        "lat": specimen.lat,
        "lng": specimen.lng,
        "data_source": data_source(specimen),
        "bloom_start": specimen.bloom_start,
        "bloom_end": specimen.bloom_end,
        "bloom_status": status,
        "last_observed_at": specimen.last_observed_at,
        "submission_count": specimen.submission_count,
        "external_count": specimen.external_count,
        "thumbnail_url": photo_url(key, request, size="thumbnail") if key else None,
    }


# --- Map (F2) ---------------------------------------------------------------

class MapPinsView(APIView):
    """One pin per specimen (physical plant) in the visible map area. The app clusters pins."""

    permission_classes = [AllowAny]

    @extend_schema(
        operation_id="map_pins",
        parameters=[
            OpenApiParameter("bbox", OpenApiTypes.STR, required=True, description="minLng,minLat,maxLng,maxLat"),
            OpenApiParameter("plant", OpenApiTypes.UUID),
            OpenApiParameter("blooming_now", OpenApiTypes.BOOL),
            OpenApiParameter("season", OpenApiTypes.STR, enum=list(bloom.SEASONS)),
            OpenApiParameter("near", OpenApiTypes.STR, description="lat,lng (use with radius_km)"),
            OpenApiParameter("radius_km", OpenApiTypes.NUMBER),
        ],
        responses=MapPinsResponseSerializer,
        tags=["map"],
    )
    def get(self, request):
        qp = request.query_params
        min_lng, min_lat, max_lng, max_lat = params.bbox(qp)
        qs = visible_specimens()
        if (min_lng, min_lat, max_lng, max_lat) != (-180, -90, 180, 90):
            box = Polygon.from_bbox((min_lng, min_lat, max_lng, max_lat))
            box.srid = 4326
            qs = qs.filter(location__intersects=box)
        plant_id = params.uuid_value(qp, "plant")
        if plant_id:
            qs = qs.filter(plant_id=plant_id)

        today = timezone.localdate()
        blooming_now = params.boolean(qp, "blooming_now")
        season = params.choice(qp, "season", bloom.SEASONS)
        if blooming_now is not None or season:
            qs = bloom.annotate_window(qs)
            if blooming_now is True:
                qs = qs.filter(bloom.md_in_window_q(bloom.md(today)))
            elif blooming_now is False:
                qs = qs.exclude(bloom.md_in_window_q(bloom.md(today)))
            if season:
                centre_lat = (min_lat + max_lat) / 2
                qs = qs.filter(bloom.window_overlaps_md_range_q(*bloom.season_md_range(season, centre_lat)))

        near = params.near(qp)
        if near:
            qs = qs.filter(location__dwithin=(near[0], D(km=near[1])))

        limit = settings.BLOOM["MAP_PIN_LIMIT"]
        rows = list(qs.select_related("plant").order_by("-last_observed_at", "id")[: limit + 1])
        truncated = len(rows) > limit
        rows = rows[:limit]

        results = []
        for s in rows:
            pin = _summary_fields(s, request, today)
            pin["plant"] = {"id": s.plant_id, "common_name": s.plant.common_name, "growth_habit": s.plant.growth_habit}
            results.append(pin)
        return Response({"count": len(results), "truncated": truncated, "results": results})


# --- Specimen detail --------------------------------------------------------

class SpecimenDetailView(APIView):
    """One physical plant: its current bloom plus the history of sightings behind it."""

    permission_classes = [AllowAny]

    @extend_schema(
        operation_id="specimens_detail",
        parameters=CURSOR_PARAMETERS,
        responses=SpecimenDetailSerializer,
        tags=["map"],
    )
    def get(self, request, pk):
        specimen = with_summary(Specimen.objects.select_related("plant")).filter(pk=pk).first()
        if (specimen is None or not specimen.plant.visible_to(request.user)
                or not (specimen.has_community or specimen.has_external)):
            raise Http404
        today = timezone.localdate()
        plant = specimen.plant

        source = data_source(specimen)
        credit = None
        if source == DataSource.EXTERNAL and specimen.latest_external_id:
            credit = ExternalSighting.objects.get(pk=specimen.latest_external_id).photo_credit
        key = specimen.latest_photo_key

        submissions = (
            Submission.objects.filter(specimen=specimen, status=SubmissionStatus.APPROVED)
            .select_related("user", "plant")
            .prefetch_related(Prefetch("photos", queryset=SubmissionPhoto.objects.order_by("position", "created_at")))
        )
        externals = specimen.external_sightings.order_by("-observed_at", "-created_at")[:EXTERNAL_SIGHTINGS_LIMIT]

        return Response({
            **_summary_fields(specimen, request, today),
            "plant": {
                "id": plant.id,
                "common_name": plant.common_name,
                "scientific_name": plant.scientific_name,
                "growth_habit": plant.growth_habit,
                "status": plant.status,
            },
            "photo_url": photo_url(key, request, size="normal") if key else None,
            "photo_credit": credit,
            "submissions": paginate_nested(
                request, submissions, GallerySubmissionSerializer, {"request": request}, ordering="-observed_at"
            ),
            "external_sightings": [
                {
                    "id": e.id,
                    "lat": e.lat,
                    "lng": e.lng,
                    "observed_at": e.observed_at,
                    "bloom_start": e.bloom_start,
                    "bloom_end": e.bloom_end,
                    "photo_url": photo_url(e.photo_key, request, size="normal") if e.photo_key else None,
                    "thumbnail_url": photo_url(e.photo_key, request, size="thumbnail") if e.photo_key else None,
                    "photo_credit": e.photo_credit,
                }
                for e in externals
            ],
        })
