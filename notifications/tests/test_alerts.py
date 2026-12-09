from datetime import timedelta
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APITestCase

from core.tests.factories import MELBOURNE, make_plant, make_submission, make_user
from notifications.alerts import get_alert_preference
from notifications.models import AlertDispatch, AlertPreference, Notification


class AlertPreferenceEndpointTests(APITestCase):
    def test_requires_authentication(self):
        self.assertEqual(self.client.get("/api/v1/alerts/preferences").status_code, 401)

    def test_get_creates_defaults(self):
        user = make_user()
        self.client.force_authenticate(user)

        response = self.client.get("/api/v1/alerts/preferences")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data["lat"])
        self.assertIsNone(response.data["lng"])
        self.assertEqual(response.data["radius_km"], 50)
        self.assertTrue(response.data["bloom_alerts_enabled"])
        self.assertTrue(response.data["hay_fever_alerts_enabled"])
        self.assertTrue(AlertPreference.objects.filter(user=user).exists())

    def test_patch_saves_location_and_flags(self):
        user = make_user()
        self.client.force_authenticate(user)

        response = self.client.patch(
            "/api/v1/alerts/preferences",
            {
                "lat": MELBOURNE[0],
                "lng": MELBOURNE[1],
                "radius_km": 10,
                "bloom_alerts_enabled": False,
            },
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertAlmostEqual(response.data["lat"], MELBOURNE[0])
        self.assertAlmostEqual(response.data["lng"], MELBOURNE[1])
        self.assertEqual(response.data["radius_km"], 10)
        self.assertFalse(response.data["bloom_alerts_enabled"])

        preference = AlertPreference.objects.get(user=user)
        self.assertAlmostEqual(preference.latitude, MELBOURNE[0])

    def test_coordinates_must_be_sent_together(self):
        self.client.force_authenticate(make_user())
        response = self.client.patch("/api/v1/alerts/preferences", {"lat": MELBOURNE[0]})
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("lat", response.data)

    def test_coordinates_must_be_in_range(self):
        self.client.force_authenticate(make_user())
        response = self.client.patch(
            "/api/v1/alerts/preferences", {"lat": 91, "lng": MELBOURNE[1]}
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("lat", response.data)

    def test_radius_is_bounded(self):
        self.client.force_authenticate(make_user())
        response = self.client.patch("/api/v1/alerts/preferences", {"radius_km": 501})
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("radius_km", response.data)

    def test_location_can_be_cleared(self):
        user = make_user()
        get_alert_preference(user).latitude = MELBOURNE[0]
        preference = get_alert_preference(user)
        preference.latitude, preference.longitude = MELBOURNE
        preference.save()
        self.client.force_authenticate(user)

        response = self.client.patch("/api/v1/alerts/preferences", {"lat": None, "lng": None})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data["lat"])
        self.assertIsNone(response.data["lng"])


class SendAlertsCommandTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.preference = get_alert_preference(self.user)
        self.preference.latitude, self.preference.longitude = MELBOURNE
        self.preference.save()
        self.plant = make_plant("Ragweed", allergen_level="high")
        make_submission(
            user=make_user(), plant=self.plant, lat=MELBOURNE[0], lng=MELBOURNE[1]
        )

    def run_command(self, *args):
        out = StringIO()
        call_command("send_alerts", *args, stdout=out)
        return out.getvalue()

    def test_creates_bloom_and_hay_fever_alerts(self):
        output = self.run_command()

        notifications = Notification.objects.filter(user=self.user)
        self.assertEqual(notifications.count(), 2)
        kinds = set(notifications.values_list("kind", flat=True))
        self.assertEqual(kinds, {Notification.Kind.BLOOM_ALERT, Notification.Kind.HAY_FEVER_ALERT})

        bloom = notifications.get(kind=Notification.Kind.BLOOM_ALERT)
        self.assertIn("Ragweed", bloom.title)
        self.assertEqual(bloom.data["plant_id"], str(self.plant.id))
        self.assertEqual(bloom.data["bloom_status"], "blooming_now")

        hay_fever = notifications.get(kind=Notification.Kind.HAY_FEVER_ALERT)
        self.assertIn("Hay fever", hay_fever.title)
        self.assertEqual(hay_fever.data["allergen_level"], "high")
        self.assertIn("Sent 1 bloom alert(s) and 1 hay-fever alert(s).", output)

    def test_running_again_does_not_duplicate_alerts(self):
        self.run_command()
        output = self.run_command()

        self.assertEqual(Notification.objects.filter(user=self.user).count(), 2)
        self.assertIn("Sent 0 bloom alert(s) and 0 hay-fever alert(s).", output)
        self.assertEqual(AlertDispatch.objects.filter(user=self.user).count(), 2)

    def test_dry_run_writes_nothing(self):
        output = self.run_command("--dry-run")

        self.assertFalse(Notification.objects.filter(user=self.user).exists())
        self.assertFalse(AlertDispatch.objects.filter(user=self.user).exists())
        self.assertIn("Would send 1 bloom alert(s) and 1 hay-fever alert(s).", output)

    def test_disabled_preferences_are_respected(self):
        self.preference.bloom_alerts_enabled = False
        self.preference.hay_fever_alerts_enabled = False
        self.preference.save()

        self.run_command()

        self.assertFalse(Notification.objects.filter(user=self.user).exists())

    def test_only_hay_fever_alerts_can_be_enabled(self):
        self.preference.bloom_alerts_enabled = False
        self.preference.save()

        self.run_command()

        kinds = list(Notification.objects.filter(user=self.user).values_list("kind", flat=True))
        self.assertEqual(kinds, [Notification.Kind.HAY_FEVER_ALERT])

    def test_low_allergen_plant_only_sends_a_bloom_alert(self):
        low = make_plant("Low pollen grass", allergen_level="low")
        make_submission(user=make_user(), plant=low, lat=MELBOURNE[0], lng=MELBOURNE[1])

        self.run_command()

        kinds = list(Notification.objects.filter(user=self.user).values_list("kind", flat=True))
        self.assertEqual(kinds.count(Notification.Kind.BLOOM_ALERT), 2)
        self.assertEqual(kinds.count(Notification.Kind.HAY_FEVER_ALERT), 1)

    def test_far_away_plants_are_ignored(self):
        self.preference.bloom_alerts_enabled = False
        self.preference.hay_fever_alerts_enabled = False
        self.preference.save()

        # Use a location far from the fixture sighting so only the far plant could match.
        user = make_user()
        preference = get_alert_preference(user)
        preference.latitude, preference.longitude = MELBOURNE[0] + 5, MELBOURNE[1] + 5
        preference.radius_km = 5
        preference.save()
        far_plant = make_plant("Far Ragweed", allergen_level="high")
        make_submission(
            user=make_user(), plant=far_plant,
            lat=MELBOURNE[0] + 10, lng=MELBOURNE[1] + 10,
        )

        self.run_command()

        self.assertFalse(Notification.objects.filter(user=user).exists())

    def test_plants_outside_the_bloom_window_are_ignored(self):
        self.preference.bloom_alerts_enabled = False
        self.preference.hay_fever_alerts_enabled = False
        self.preference.save()

        # Keep this user far from the fixture sighting so only the future plant is considered.
        lat, lng = MELBOURNE[0] + 5, MELBOURNE[1] + 5
        user = make_user()
        preference = get_alert_preference(user)
        preference.latitude, preference.longitude = lat, lng
        preference.save()
        future = make_plant("Future Ragweed", allergen_level="high")
        today = timezone.localdate()
        make_submission(
            user=make_user(), plant=future, lat=lat, lng=lng,
            start=today + timedelta(days=100), end=today + timedelta(days=130),
        )

        self.run_command()

        self.assertFalse(Notification.objects.filter(user=user).exists())

    def test_users_without_a_saved_location_are_skipped(self):
        self.preference.latitude = None
        self.preference.longitude = None
        self.preference.save()

        self.run_command()

        self.assertFalse(Notification.objects.filter(user=self.user).exists())

    def test_user_filter_limits_the_run(self):
        other = make_user()
        preference = get_alert_preference(other)
        preference.latitude, preference.longitude = MELBOURNE
        preference.save()

        self.run_command("--user", str(other.id))

        self.assertTrue(Notification.objects.filter(user=other).exists())
        self.assertFalse(Notification.objects.filter(user=self.user).exists())
