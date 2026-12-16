from datetime import date
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import CommandError, call_command
from django.conf import settings
from django.test import TestCase, override_settings

from core.choices import AllergenLevel, PlantStatus
from core.tests.factories import make_plant, make_submission, make_user
from notifications.alerts import generate_alerts_for_user
from notifications.demo import BLOOM, HAY_FEVER, MODERATION, DemoAlertError, send_demo_alert
from notifications.models import AlertDispatch, AlertPreference, Notification

TODAY = date(2026, 9, 15)


class SendDemoAlertTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_bloom_alert_uses_the_real_alert_wording(self):
        plant = make_plant("Golden Wattle")
        notification = send_demo_alert(self.user, BLOOM, today=TODAY)

        self.assertEqual(notification.user, self.user)
        self.assertEqual(notification.kind, Notification.Kind.BLOOM_ALERT)
        self.assertEqual(notification.title, "Golden Wattle is blooming near you")
        self.assertEqual(notification.body, "Is blooming now within 5 km of your saved location.")
        self.assertEqual(notification.data["plant_id"], str(plant.id))
        self.assertEqual(notification.data["bloom_status"], "blooming_now")
        self.assertEqual(notification.data["start"], "09-15")
        self.assertEqual(notification.data["end"], "10-06")
        self.assertIs(notification.data["demo"], True)

    def test_uses_the_saved_alert_radius(self):
        make_plant()
        AlertPreference.objects.create(user=self.user, radius_km=12)
        notification = send_demo_alert(self.user, BLOOM, today=TODAY)
        self.assertIn("within 12 km", notification.body)
        self.assertEqual(notification.data["radius_km"], 12)

    def test_only_approved_plants_are_picked(self):
        make_plant("Pending Plant", status=PlantStatus.PENDING)
        with self.assertRaisesMessage(DemoAlertError, "no approved plants"):
            send_demo_alert(self.user, BLOOM)
        self.assertFalse(Notification.objects.exists())

    def test_hay_fever_alert_picks_an_allergen_plant(self):
        make_plant("Harmless Fern", allergen_level=AllergenLevel.NONE)
        ryegrass = make_plant("Ryegrass", allergen_level=AllergenLevel.HIGH)

        notification = send_demo_alert(self.user, HAY_FEVER, today=TODAY)

        self.assertEqual(notification.kind, Notification.Kind.HAY_FEVER_ALERT)
        self.assertEqual(notification.title, "Hay fever risk: Ryegrass")
        self.assertIn("high allergen", notification.body)
        self.assertEqual(notification.data["plant_id"], str(ryegrass.id))
        self.assertIs(notification.data["demo"], True)

    def test_hay_fever_alert_explains_when_no_allergen_plant_exists(self):
        make_plant(allergen_level=AllergenLevel.LOW)
        with self.assertRaisesMessage(DemoAlertError, "allergen level"):
            send_demo_alert(self.user, HAY_FEVER)

    def test_hay_fever_alert_rejects_a_chosen_non_allergen_plant(self):
        plant = make_plant(allergen_level=AllergenLevel.NONE)
        with self.assertRaisesMessage(DemoAlertError, "not a moderate or high allergen"):
            send_demo_alert(self.user, HAY_FEVER, plant=plant)

    def test_chosen_plant_is_used(self):
        make_plant("Other Plant")
        chosen = make_plant("Silver Wattle")
        notification = send_demo_alert(self.user, BLOOM, plant=chosen)
        self.assertEqual(notification.data["plant_id"], str(chosen.id))

    def test_moderation_notice_names_the_users_latest_sighting(self):
        make_submission(user=self.user, plant=make_plant("Old Plant"))
        latest = make_submission(user=self.user, plant=make_plant("Bottlebrush"))
        make_submission(plant=make_plant("Someone Else's Plant"))

        notification = send_demo_alert(self.user, MODERATION)

        self.assertEqual(notification.kind, Notification.Kind.SYSTEM)
        self.assertIn("Bottlebrush", notification.title)
        self.assertIn("Thanks for the clear photo!", notification.body)
        self.assertEqual(notification.data["submission_id"], str(latest.id))
        self.assertEqual(notification.data["decision"], "approve")
        self.assertIs(notification.data["demo"], True)

    def test_moderation_notice_needs_a_sighting(self):
        with self.assertRaisesMessage(DemoAlertError, "no sightings"):
            send_demo_alert(self.user, MODERATION)

    def test_unknown_type_is_rejected(self):
        with self.assertRaises(ValueError):
            send_demo_alert(self.user, "earthquake")

    def test_demo_alerts_do_not_block_real_alerts(self):
        plant = make_plant("Golden Wattle")
        send_demo_alert(self.user, BLOOM, plant=plant)
        self.assertFalse(AlertDispatch.objects.exists())

        # Repeating a demo alert is allowed: there is no cooldown.
        send_demo_alert(self.user, BLOOM, plant=plant)
        self.assertEqual(Notification.objects.filter(user=self.user).count(), 2)

    def test_demo_alerts_are_listed_in_the_app(self):
        make_plant()
        notification = send_demo_alert(self.user, BLOOM)
        self.client.force_login(self.user)
        # The app uses JWT; session login is accepted too, which keeps this test simple.
        response = self.client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.json()["results"]], [str(notification.id)])

    def test_real_alert_wording_is_unchanged(self):
        """The shared wording helpers still drive the real alert engine."""
        plant = make_plant("Golden Wattle")
        make_submission(plant=plant)
        AlertPreference.objects.create(user=self.user, latitude=-37.8136, longitude=144.9631, radius_km=10)

        prediction = {"bloom_status": "blooming_now", "start": "09-01", "end": "10-01"}
        with mock.patch("notifications.alerts.predict_for_plant", return_value=prediction):
            counts = generate_alerts_for_user(self.user, today=TODAY)

        self.assertEqual(counts[Notification.Kind.BLOOM_ALERT], 1)
        notification = Notification.objects.get(user=self.user)
        self.assertEqual(notification.title, "Golden Wattle is blooming near you")
        self.assertEqual(notification.body, "Is blooming now within 10 km of your saved location.")
        self.assertNotIn("demo", notification.data)


# Admin pages link static files; the manifest store needs `collectstatic`, which tests skip.
@override_settings(STORAGES={
    **settings.STORAGES,
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
})
class DemoAlertAdminActionTests(TestCase):
    url = "/admin/users/user/"

    def setUp(self):
        self.plant = make_plant("Golden Wattle")
        self.target = make_user()

    def run_action(self, action, users):
        return self.client.post(
            self.url,
            {"action": action, "_selected_action": [str(user.pk) for user in users]},
            follow=True,
        )

    def login_admin(self):
        admin = get_user_model().objects.create_superuser(email="admin@example.com", password="pw-not-used-1234")
        self.client.force_login(admin)
        return admin

    def test_bloom_action_notifies_each_selected_user(self):
        self.login_admin()
        other = make_user()

        response = self.run_action("send_demo_bloom_alert", [self.target, other])

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sent a demo bloom alert to 2 user(s)")
        for user in (self.target, other):
            notification = Notification.objects.get(user=user)
            self.assertEqual(notification.kind, Notification.Kind.BLOOM_ALERT)

    def test_users_who_cannot_get_the_alert_are_reported(self):
        self.login_admin()
        make_submission(user=self.target)
        no_sightings = make_user()

        response = self.run_action("send_demo_moderation_alert", [self.target, no_sightings])

        self.assertContains(response, "Sent a demo sighting-reviewed notice to 1 user(s)")
        self.assertContains(response, f"{no_sightings.email}: has no sightings to review")
        self.assertFalse(Notification.objects.filter(user=no_sightings).exists())

    def test_hay_fever_action(self):
        self.login_admin()
        make_plant("Ryegrass", allergen_level=AllergenLevel.HIGH)
        self.run_action("send_demo_hay_fever_alert", [self.target])
        self.assertEqual(Notification.objects.get(user=self.target).kind, Notification.Kind.HAY_FEVER_ALERT)

    def test_actions_need_permission_to_add_notifications(self):
        staff = make_user(is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename="view_user"))
        self.client.force_login(staff)

        changelist = self.client.get(self.url)
        self.assertEqual(changelist.status_code, 200)
        self.assertNotContains(changelist, "send_demo_bloom_alert")

        self.run_action("send_demo_bloom_alert", [self.target])
        self.assertFalse(Notification.objects.exists())

        staff.user_permissions.add(Permission.objects.get(codename="add_notification"))
        staff = get_user_model().objects.get(pk=staff.pk)   # clear the cached permissions
        self.client.force_login(staff)
        self.assertContains(self.client.get(self.url), "send_demo_bloom_alert")


class SendDemoAlertCommandTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.plant = make_plant("Golden Wattle")

    def call(self, *args):
        out, err = StringIO(), StringIO()
        call_command("send_demo_alert", *args, stdout=out, stderr=err)
        return out.getvalue(), err.getvalue()

    def test_sends_a_bloom_alert_by_default(self):
        out, _ = self.call(self.user.email.upper())
        self.assertIn("Sent bloom: Golden Wattle is blooming near you", out)
        self.assertEqual(Notification.objects.get(user=self.user).kind, Notification.Kind.BLOOM_ALERT)

    def test_plant_by_name_or_id(self):
        silver = make_plant("Silver Wattle")
        self.call(self.user.email, "--plant", "silver wattle")
        self.call(self.user.email, "--plant", str(silver.id))
        plant_ids = set(Notification.objects.values_list("data__plant_id", flat=True))
        self.assertEqual(plant_ids, {str(silver.id)})

    def test_all_sends_what_it_can_and_reports_the_rest(self):
        out, err = self.call(self.user.email, "--type", "all")
        self.assertIn("Sent bloom", out)
        self.assertIn("Skipped hay_fever", err)
        self.assertIn("Skipped moderation", err)
        self.assertEqual(Notification.objects.filter(user=self.user).count(), 1)

    def test_single_type_that_cannot_be_sent_fails(self):
        with self.assertRaisesMessage(CommandError, "No demo alert was sent"):
            self.call(self.user.email, "--type", "moderation")

    def test_unknown_user_fails(self):
        with self.assertRaisesMessage(CommandError, "No user with email"):
            self.call("nobody@example.com")

    def test_ambiguous_or_missing_plant_fails(self):
        make_plant("Golden Wattle")
        with self.assertRaisesMessage(CommandError, "Found 2 plants"):
            self.call(self.user.email, "--plant", "Golden Wattle")
        with self.assertRaisesMessage(CommandError, "No plant with id"):
            self.call(self.user.email, "--plant", "00000000-0000-0000-0000-000000000000")
