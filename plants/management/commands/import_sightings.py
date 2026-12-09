"""
Step 3 of the data import: flowering sightings with photos from iNaturalist.

    python manage.py import_sightings --region melbourne --per-plant 20
    python manage.py import_sightings --plant "Acacia pycnantha" --dry-run

For each plant with an iNaturalist taxon ID (set by import_plants), takes the newest flowering,
research-grade sightings in the region whose location is not blurred and whose photo has an
open licence. Each photo is copied into our photo storage and saved as an external sighting
(specimens.ExternalSighting, kept apart from users' submissions) with the photographer's
credit and licence, and grouped into a specimen on the map.
Safe to re-run: sightings already imported are skipped.

iNaturalist gives one date per sighting; the bloom window is that date +/- --window-days.
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from plants.importers import import_sightings
from plants.models import Plant
from plants.sources import inaturalist
from plants.sources.http import SourceError

from ._importing import add_dry_run_argument, add_region_argument, describe_target, make_client, region_from


def license_list(value):
    licenses = [v.strip().lower() for v in value.split(",") if v.strip()]
    unknown = set(licenses) - set(inaturalist.KNOWN_LICENSES)
    if unknown or not licenses:
        raise ValueError(f"Unknown licence(s): {', '.join(sorted(unknown)) or '(none)'}")
    return licenses


class Command(BaseCommand):
    help = "Import flowering sightings with photos from iNaturalist."

    def add_arguments(self, parser):
        add_region_argument(parser)
        parser.add_argument("--per-plant", type=int, default=20, help="Max imported sightings per plant (default 20)")
        parser.add_argument("--window-days", type=int, default=14,
                            help="Bloom window = sighting date +/- this many days (default 14)")
        parser.add_argument("--plant", action="append", default=[],
                            help="Only this scientific name (repeat for several)")
        parser.add_argument("--licenses", default=",".join(inaturalist.DEFAULT_PHOTO_LICENSES),
                            help=f"Photo licences to accept (default {','.join(inaturalist.DEFAULT_PHOTO_LICENSES)})")
        parser.add_argument("--force", action="store_true",
                            help="Run against Supabase even though photos would go to local storage")
        add_dry_run_argument(parser)

    def handle(self, *args, **opts):
        if opts["per_plant"] < 1:
            raise CommandError("--per-plant must be at least 1.")
        if opts["window_days"] < 0:
            raise CommandError("--window-days can't be negative.")
        try:
            licenses = license_list(opts["licenses"])
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        if (settings.DATABASE_TARGET == "supabase" and settings.PHOTO_STORAGE == "local"
                and not opts["dry_run"] and not opts["force"]):
            raise CommandError(
                "DATABASE_TARGET=supabase but PHOTO_STORAGE=local: the photos would stay on this machine and "
                "show as broken in the app. Set PHOTO_STORAGE=s3 (and the S3_* settings) first, or pass --force."
            )
        describe_target(self.stdout)

        plants = Plant.objects.all()
        if opts["plant"]:
            plants = plants.filter(scientific_name__in=opts["plant"])
            missing = set(opts["plant"]) - set(plants.values_list("scientific_name", flat=True))
            if missing:
                raise CommandError(f"No plant with scientific name: {', '.join(sorted(missing))}")

        try:
            stats = import_sightings(
                make_client(), region_from(opts), plants=plants, per_plant=opts["per_plant"],
                window_days=opts["window_days"], licenses=licenses, dry_run=opts["dry_run"],
                log=self.stdout.write,
            )
        except SourceError as exc:
            raise CommandError(str(exc)) from exc
        prefix = "Dry run, nothing saved: " if opts["dry_run"] else "Sightings: "
        self.stdout.write(self.style.SUCCESS(prefix + stats.summary()))
