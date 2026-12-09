from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from core.tests.factories import make_moderator, make_plant, make_submission, make_user
from notifications.models import Device, Notification
from notifications.services import notify


def make_notification(user, **extra):
    extra.setdefault("kind", Notification.Kind.BLOOM_ALERT)
    extra.setdefault("title", "Bloom alert")
    return Notification.objects.create(user=user, **extra)


class SubmissionReviewNotificationTests(APITestCase):
    def setUp(self):
        self.author = make_user()
        self.moderator = make_moderator()
        self.submission = make_submission(user=self.author, plant=make_plant("Golden Wattle"))
        self.client.force_authenticate(self.moderator)

    def decide(self, submission, decision, comment=""):
        return self.client.post(
            f"/api/v1/moderation/submissions/{submission.id}/decision",
            {"decision": decision, "comment": comment},
        )

    def test_removing_a_submission_notifies_the_author(self):
        response = self.decide(self.submission, "remove", "Photo is misleading.")
        self.assertEqual(response.status_code, 200, response.data)

        notification = Notification.objects.get(user=self.author)
        self.assertEqual(notification.kind, Notification.Kind.SYSTEM)
        self.assertIn("Golden Wattle", notification.title)
        self.assertIn("Photo is misleading.", notification.body)
        self.assertEqual(notification.data["submission_id"], str(self.submission.id))
        self.assertEqual(notification.data["decision"], "remove")
        self.assertGreater(notification.expires_at, timezone.now())
        self.assertFalse(Notification.objects.filter(user=self.moderator).exists())

    def test_restoring_a_hidden_submission_notifies_the_author(self):
        hidden = make_submission(user=self.author, plant=make_plant("Silver Wattle"), status="hidden")
        response = self.decide(hidden, "approve", "Reports were mistaken.")
        self.assertEqual(response.status_code, 200, response.data)

        notification = Notification.objects.get(user=self.author, data__submission_id=str(hidden.id))
        self.assertEqual(notification.data["decision"], "approve")
        self.assertIn("Silver Wattle", notification.title)

    def test_failed_decision_does_not_create_a_notification(self):
        response = self.decide(make_submission(), "approve")
        self.assertEqual(response.status_code, 422)
        self.assertFalse(Notification.objects.exists())


class DeviceEndpointTests(APITestCase):
    def test_registration_requires_authentication(self):
        response = self.client.post("/api/v1/devices", {"token": "ExponentPushToken[abc]", "platform": "ios"})
        self.assertEqual(response.status_code, 401)

    def test_register_creates_and_reuses_device_by_token(self):
        user = make_user()
        self.client.force_authenticate(user)

        response = self.client.post("/api/v1/devices", {"token": "ExponentPushToken[abc]", "platform": "ios"})
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["platform"], "ios")
        self.assertEqual(Device.objects.count(), 1)

        again = self.client.post("/api/v1/devices", {"token": "ExponentPushToken[abc]", "platform": "android"})
        self.assertEqual(again.status_code, 200, again.data)
        self.assertEqual(again.data["id"], response.data["id"])
        self.assertEqual(Device.objects.get().platform, "android")

    def test_token_moves_to_the_user_who_registers_it_last(self):
        first = make_user()
        second = make_user()
        self.client.force_authenticate(first)
        self.client.post("/api/v1/devices", {"token": "ExponentPushToken[abc]", "platform": "ios"})

        self.client.force_authenticate(second)
        response = self.client.post("/api/v1/devices", {"token": "ExponentPushToken[abc]", "platform": "ios"})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Device.objects.get().user, second)

    def test_invalid_platform_is_rejected(self):
        self.client.force_authenticate(make_user())
        response = self.client.post("/api/v1/devices", {"token": "ExponentPushToken[abc]", "platform": "blackberry"})
        self.assertEqual(response.status_code, 400)

    def test_delete_only_removes_own_device(self):
        owner = make_user()
        other = make_user()
        self.client.force_authenticate(owner)
        created = self.client.post(
            "/api/v1/devices", {"token": "ExponentPushToken[abc]", "platform": "ios"}
        ).data

        self.client.force_authenticate(other)
        self.assertEqual(self.client.delete(f"/api/v1/devices/{created['id']}").status_code, 404)

        self.client.force_authenticate(owner)
        self.assertEqual(self.client.delete(f"/api/v1/devices/{created['id']}").status_code, 204)
        self.assertEqual(Device.objects.count(), 0)


class NotificationEndpointTests(APITestCase):
    def test_listing_requires_authentication(self):
        self.assertEqual(self.client.get("/api/v1/notifications").status_code, 401)

    def test_list_only_returns_the_callers_active_notifications(self):
        user = make_user()
        other = make_user()
        active = make_notification(user, title="Active")
        make_notification(user, title="Expired", expires_at=timezone.now() - timedelta(minutes=1))
        make_notification(user, title="Dismissed", dismissed_at=timezone.now())
        make_notification(other, title="Someone else's")
        self.client.force_authenticate(user)

        response = self.client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([item["id"] for item in response.data["results"]], [str(active.id)])

    def test_unread_filter(self):
        user = make_user()
        unread = make_notification(user, title="Unread")
        make_notification(user, title="Read", read_at=timezone.now())
        self.client.force_authenticate(user)

        response = self.client.get("/api/v1/notifications", {"unread": "true"})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([item["id"] for item in response.data["results"]], [str(unread.id)])

    def test_mark_read_is_idempotent(self):
        user = make_user()
        notification = make_notification(user)
        self.client.force_authenticate(user)

        first = self.client.post(f"/api/v1/notifications/{notification.id}/read")
        self.assertEqual(first.status_code, 200, first.data)
        self.assertTrue(first.data["is_read"])
        read_at = first.data["read_at"]

        second = self.client.post(f"/api/v1/notifications/{notification.id}/read")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.data["read_at"], read_at)

    def test_cannot_touch_another_users_notification(self):
        notification = make_notification(make_user())
        self.client.force_authenticate(make_user())
        self.assertEqual(self.client.post(f"/api/v1/notifications/{notification.id}/read").status_code, 404)
        self.assertEqual(self.client.post(f"/api/v1/notifications/{notification.id}/dismiss").status_code, 404)

    def test_dismiss_removes_notification_from_the_list(self):
        user = make_user()
        notification = make_notification(user)
        self.client.force_authenticate(user)

        response = self.client.post(f"/api/v1/notifications/{notification.id}/dismiss")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNotNone(response.data["dismissed_at"])
        self.assertEqual(self.client.get("/api/v1/notifications").data["results"], [])

    @override_settings(NOTIFICATION_TTL_DAYS=3)
    def test_notify_sets_an_expiry(self):
        before = timezone.now()
        notification = notify(make_user(), title="Bloom alert")
        expected = before + timedelta(days=3)
        self.assertGreaterEqual(notification.expires_at, expected - timedelta(seconds=5))
        self.assertLessEqual(notification.expires_at, expected + timedelta(seconds=5))


class PurgeNotificationsCommandTests(APITestCase):
    def test_purge_deletes_expired_and_dismissed_rows(self):
        user = make_user()
        keep = make_notification(user, title="Active")
        make_notification(user, title="Expired", expires_at=timezone.now() - timedelta(minutes=1))
        make_notification(user, title="Dismissed", dismissed_at=timezone.now())

        out = StringIO()
        call_command("purge_notifications", stdout=out)

        self.assertEqual(list(Notification.objects.values_list("id", flat=True)), [keep.id])
        self.assertIn("Deleted 2 notification(s).", out.getvalue())

    def test_dry_run_keeps_rows(self):
        make_notification(make_user(), expires_at=timezone.now() - timedelta(minutes=1))
        out = StringIO()
        call_command("purge_notifications", "--dry-run", stdout=out)
        self.assertEqual(Notification.objects.count(), 1)
        self.assertIn("Would delete 1 notification(s).", out.getvalue())
