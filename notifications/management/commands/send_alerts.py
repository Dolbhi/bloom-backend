from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from notifications.alerts import generate_alerts


class Command(BaseCommand):
    help = "Create due bloom and hay-fever notifications for users who saved an alert location."

    def add_arguments(self, parser):
        parser.add_argument("--user", action="append", help="Only run for this user UUID (repeatable).")
        parser.add_argument("--dry-run", action="store_true", help="Report what would be sent without writing rows.")

    def handle(self, *args, **options):
        user_ids = None
        if options["user"]:
            user_ids = []
            for raw in options["user"]:
                try:
                    user_ids.append(UUID(raw))
                except (TypeError, ValueError):
                    raise CommandError(f"Invalid user UUID: {raw}")

        counts = generate_alerts(user_ids=user_ids, dry_run=options["dry_run"])
        verb = "Would send" if options["dry_run"] else "Sent"
        self.stdout.write(
            f"{verb} {counts['bloom_alert']} bloom alert(s) "
            f"and {counts['hay_fever_alert']} hay-fever alert(s)."
        )
