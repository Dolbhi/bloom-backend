import io
import os
from datetime import date, datetime, time

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from feedback.export import write_csv, write_json
from feedback.models import Feedback


class Command(BaseCommand):
    help = "Export app feedback as CSV or JSON (user ID only, never the email address). Spam is left out unless --include-spam."

    def add_arguments(self, parser):
        parser.add_argument("--format", choices=["csv", "json"], default="csv")
        parser.add_argument("--event", help="Only entries with this event tag, e.g. demo-2026-12.")
        parser.add_argument("--since", help="Only entries sent on or after this date (YYYY-MM-DD, server time zone).")
        parser.add_argument("--include-spam", action="store_true", help="Also export entries marked as spam.")
        parser.add_argument("--output", help="File to write. Default: print to the terminal.")

    def handle(self, *args, **options):
        entries = Feedback.objects.all()
        if not options["include_spam"]:
            entries = entries.exclude(status=Feedback.Status.SPAM)
        if options["event"] is not None:
            entries = entries.filter(event=options["event"])
        if options["since"]:
            try:
                since = date.fromisoformat(options["since"])
            except ValueError as exc:
                raise CommandError("--since must be a date like 2026-12-16.") from exc
            entries = entries.filter(created_at__gte=timezone.make_aware(datetime.combine(since, time.min)))

        write = write_json if options["format"] == "json" else write_csv
        if options["output"]:
            os.makedirs(os.path.dirname(options["output"]) or ".", exist_ok=True)
            with open(options["output"], "w", encoding="utf-8", newline="") as stream:
                count = write(entries, stream)
            # stderr, so it never mixes with data printed to stdout
            self.stderr.write(f"Wrote {count} feedback entr{'y' if count == 1 else 'ies'} to {options['output']}.")
        else:
            buffer = io.StringIO()
            write(entries, buffer)
            self.stdout.write(buffer.getvalue(), ending="")
