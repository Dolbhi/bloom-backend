from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from notifications.demo import PRESETS, DemoAlertError, send_demo_alert
from plants.models import Plant


class Command(BaseCommand):
    help = (
        "Send a demo notification to one user right away, for presentations. "
        "Same wording as real alerts; ignores alert preferences and cooldowns."
    )

    def add_arguments(self, parser):
        parser.add_argument("email", help="Email of the user to notify.")
        parser.add_argument(
            "--type", choices=(*PRESETS, "all"), default="bloom",
            help="Which notification to send (default: bloom). 'all' sends one of each.",
        )
        parser.add_argument("--plant", help="Plant UUID or exact common name (default: a random one).")

    def handle(self, *args, **options):
        User = get_user_model()
        try:
            user = User.objects.get(email__iexact=options["email"].strip())
        except User.DoesNotExist:
            raise CommandError(f"No user with email {options['email']}")

        plant = self._plant(options["plant"]) if options["plant"] else None
        presets = PRESETS if options["type"] == "all" else (options["type"],)
        failed = False
        for preset in presets:
            try:
                notification = send_demo_alert(user, preset, plant=plant)
            except DemoAlertError as error:
                failed = True
                self.stderr.write(f"Skipped {preset}: {error}")
            else:
                self.stdout.write(f"Sent {preset}: {notification.title}")
        if failed and len(presets) == 1:
            raise CommandError("No demo alert was sent.")

    def _plant(self, value):
        try:
            return Plant.objects.get(id=UUID(value))
        except ValueError:
            pass
        except Plant.DoesNotExist:
            raise CommandError(f"No plant with id {value}")
        matches = Plant.objects.filter(common_name__iexact=value.strip())
        if matches.count() != 1:
            raise CommandError(f"Found {matches.count()} plants named {value!r}; pass the plant UUID instead.")
        return matches.get()
