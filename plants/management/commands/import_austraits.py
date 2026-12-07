"""
Step 2 of the data import: plant type and flowering months from AusTraits.

    python manage.py import_austraits                       # downloads the CSV (~20 MB) first
    python manage.py import_austraits --file austraits-8.0.0-observed-means.csv.gz
    python manage.py import_austraits --dry-run

Updates growth_habit and flowering_months (and a blank family) on every plant whose
scientific name is in AusTraits. Run it again after import_plants adds new plants.
AusTraits is CC-BY 4.0: the app must credit it (see plants/sources/austraits.py CITATION).
"""
import os
import tempfile

from django.core.management.base import BaseCommand, CommandError

from plants.importers import apply_austraits
from plants.sources import austraits
from plants.sources.http import SourceError

from ._importing import add_dry_run_argument, describe_target, make_client


class Command(BaseCommand):
    help = "Fill plant type and flowering months from the AusTraits dataset."

    def add_arguments(self, parser):
        parser.add_argument("--file", help=f"Local copy of {austraits.CSV_NAME} (skips the download)")
        add_dry_run_argument(parser)

    def handle(self, *args, **opts):
        describe_target(self.stdout)
        path = opts["file"]
        tmp_dir = None
        if path:
            if not os.path.isfile(path):
                raise CommandError(f"File not found: {path}")
        else:
            tmp_dir = tempfile.TemporaryDirectory()
            path = os.path.join(tmp_dir.name, austraits.CSV_NAME)
            self.stdout.write(f"Downloading AusTraits {austraits.VERSION} ...")
            try:
                make_client().download(austraits.CSV_URL, path)
            except SourceError as exc:
                tmp_dir.cleanup()
                raise CommandError(str(exc)) from exc

        try:
            stats = apply_austraits(path, dry_run=opts["dry_run"], log=self.stdout.write)
        finally:
            if tmp_dir is not None:
                tmp_dir.cleanup()

        prefix = "Dry run, nothing saved: " if opts["dry_run"] else "AusTraits: "
        self.stdout.write(self.style.SUCCESS(prefix + stats.summary()))
        self.stdout.write(f"Credit required: {austraits.CITATION}")
