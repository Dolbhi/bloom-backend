"""
Rebuild which specimen (physical plant) every submission and external sighting belongs to.

    python manage.py regroup_specimens --dry-run
    python manage.py regroup_specimens                  # uses SPECIMEN_RADIUS_M
    python manage.py regroup_specimens --radius 15
    python manage.py regroup_specimens --plant "Acacia pycnantha"

Run it after changing SPECIMEN_RADIUS_M. Only the specimen links change; the submission and
external-sighting logs are never edited. Locked specimens (set by a moderator in the admin)
and submissions whose user picked a specimen keep their links. Safe to re-run.
"""
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from plants.models import Plant
from specimens.grouping import radius_m, regroup


class Command(BaseCommand):
    help = "Regroup submissions and external sightings into specimens (physical plants)."

    def add_arguments(self, parser):
        parser.add_argument("--radius", type=float, help="Grouping radius in metres (default: SPECIMEN_RADIUS_M)")
        parser.add_argument("--plant", help="Only this plant (scientific or common name, or ID)")
        parser.add_argument("--dry-run", action="store_true", help="Report what would change, save nothing")

    def handle(self, *args, **opts):
        radius = opts["radius"] if opts["radius"] is not None else radius_m()
        if radius <= 0:
            raise CommandError("--radius must be more than 0.")
        plant_ids = None
        if opts["plant"]:
            name = opts["plant"]
            query = Q(scientific_name__iexact=name) | Q(common_name__iexact=name)
            try:
                query |= Q(pk=uuid.UUID(name))
            except ValueError:
                pass   # not an ID, so a name
            plant_ids = list(Plant.objects.filter(query).values_list("id", flat=True))
            if not plant_ids:
                raise CommandError(f"No plant matches {name!r}.")

        stats = regroup(radius=radius, plant_ids=plant_ids, dry_run=opts["dry_run"])
        prefix = "Dry run, nothing saved. Would change: " if opts["dry_run"] else "Done: "
        self.stdout.write(self.style.SUCCESS(f"{prefix}{stats.summary()} (radius {radius:g} m)"))
