from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from notifications.models import Notification


class Command(BaseCommand):
    help = "Delete expired and dismissed notifications. Use --dry-run to only count them."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Report how many would be deleted.")

    def handle(self, *args, **options):
        stale = Notification.objects.filter(Q(expires_at__lte=timezone.now()) | Q(dismissed_at__isnull=False))
        count = stale.count()
        if options["dry_run"]:
            self.stdout.write(f"Would delete {count} notification(s).")
            return
        deleted, _ = stale.delete()
        self.stdout.write(f"Deleted {deleted} notification(s).")
