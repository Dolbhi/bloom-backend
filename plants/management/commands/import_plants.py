"""
Step 1 of the data import: create plants from what people see flowering in a region.

    python manage.py import_plants --region melbourne --limit 100
    python manage.py import_plants --dry-run

Takes the species with the most flowering, research-grade iNaturalist sightings in the region,
checks each name against the Atlas of Living Australia (accepted Australian name, family,
common name) and creates the plant, or fills in missing IDs on a plant we already have.
Safe to re-run. Then run import_austraits and import_sightings.
"""
from django.core.management.base import BaseCommand, CommandError

from plants.importers import import_plants
from plants.sources.http import SourceError

from ._importing import add_dry_run_argument, add_region_argument, describe_target, make_client, region_from


class Command(BaseCommand):
    help = "Import flowering plant species for a region from iNaturalist + ALA."

    def add_arguments(self, parser):
        add_region_argument(parser)
        parser.add_argument("--limit", type=int, default=100, help="How many species to import (default 100)")
        add_dry_run_argument(parser)

    def handle(self, *args, **opts):
        if opts["limit"] < 1:
            raise CommandError("--limit must be at least 1.")
        describe_target(self.stdout)
        try:
            stats = import_plants(
                make_client(), region_from(opts), limit=opts["limit"], dry_run=opts["dry_run"],
                log=self.stdout.write,
            )
        except SourceError as exc:
            raise CommandError(str(exc)) from exc
        prefix = "Dry run, nothing saved: " if opts["dry_run"] else "Plants: "
        self.stdout.write(self.style.SUCCESS(prefix + stats.summary()))
