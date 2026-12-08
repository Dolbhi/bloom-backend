from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from notifications.models import Notification


class Command(BaseCommand):
    help = "Delete expired or dismissed notifications so they do not persist forever."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Report how many rows would be deleted.")

    def handle(self, *args, **options):
        stale = Notification.objects.filter(Q(expires_at__lte=timezone.now()) | Q(dismissed_at__isnull=False))
        count = stale.count()
        if not options["dry_run"]:
            stale.delete()
        verb = "Would delete" if options["dry_run"] else "Deleted"
        self.stdout.write(f"{verb} {count} notification(s).")
