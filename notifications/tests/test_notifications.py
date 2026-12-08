from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.test import APITestCase

from core.tests.factories import make_moderator, make_plant, make_submission, make_user

from notifications.models import Device, Notification
from notifications.services import create_notification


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


class DeviceTests(APITestCase):
    def test_registering_the_same_token_updates_owner_and_platform(self):
        first = make_user()
        self.client.force_authenticate(first)
        response = self.client.post(
            "/api/v1/devices", {"token": "ExponentPushToken[abc]", "platform": "ios"}
        )
        self.assertEqual(response.status_code, 201, response.data)
        device_id = response.data["id"]

        second = make_user()
        self.client.force_authenticate(second)
        response = self.client.post(
            "/api/v1/devices", {"token": "ExponentPushToken[abc]", "platform": "android"}
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["id"], device_id)
        self.assertEqual(Device.objects.count(), 1)
        device = Device.objects.get()
        self.assertEqual(device.user, second)
        self.assertEqual(device.platform, Device.Platform.ANDROID)

    def test_only_the_owner_can_delete_a_device(self):
        owner = make_user()
        device = Device.objects.create(user=owner, token="ExponentPushToken[abc]", platform="ios")

        self.client.force_authenticate(make_user())
        self.assertEqual(self.client.delete(f"/api/v1/devices/{device.id}").status_code, 404)

        self.client.force_authenticate(owner)
        self.assertEqual(self.client.delete(f"/api/v1/devices/{device.id}").status_code, 204)
        self.assertFalse(Device.objects.exists())


class NotificationEndpointTests(APITestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_authenticate(self.user)

    def make(self, **extra):
        return create_notification(
            self.user,
            kind=extra.pop("kind", Notification.Kind.SYSTEM),
            title=extra.pop("title", "Title"),
            body=extra.pop("body", "Body"),
            **extra,
        )

    def test_list_excludes_expired_and_dismissed_notifications(self):
        visible = self.make(title="Visible")
        self.make(title="Expired", ttl_days=-1)
        dismissed = self.make(title="Dismissed")
        dismissed.dismissed_at = timezone.now()
        dismissed.save(update_fields=["dismissed_at"])

        response = self.client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.data["results"]], [str(visible.id)])

    def test_unread_filter(self):
        unread = self.make(title="Unread")
        read = self.make(title="Read")
        read.read_at = timezone.now()
        read.save(update_fields=["read_at"])

        response = self.client.get("/api/v1/notifications", {"unread": "true"})
        self.assertEqual([item["id"] for item in response.data["results"]], [str(unread.id)])
        self.assertFalse(response.data["results"][0]["is_read"])

        response = self.client.get("/api/v1/notifications", {"unread": "false"})
        self.assertEqual([item["id"] for item in response.data["results"]], [str(read.id)])
        self.assertTrue(response.data["results"][0]["is_read"])

    def test_read_is_idempotent(self):
        notification = self.make()
        first = self.client.post(f"/api/v1/notifications/{notification.id}/read")
        self.assertEqual(first.status_code, 200)
        self.assertIsNotNone(first.data["read_at"])

        second = self.client.post(f"/api/v1/notifications/{notification.id}/read")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data["read_at"], second.data["read_at"])
        notification.refresh_from_db()
        self.assertEqual(notification.read_at, parse_datetime(first.data["read_at"]))

    def test_dismiss_removes_from_list_and_is_idempotent(self):
        notification = self.make()
        first = self.client.post(f"/api/v1/notifications/{notification.id}/dismiss")
        self.assertEqual(first.status_code, 200)
        self.assertIsNotNone(first.data["dismissed_at"])

        second = self.client.post(f"/api/v1/notifications/{notification.id}/dismiss")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data["dismissed_at"], second.data["dismissed_at"])
        notification.refresh_from_db()
        self.assertEqual(notification.dismissed_at, parse_datetime(first.data["dismissed_at"]))

        self.assertEqual(self.client.get("/api/v1/notifications").data["results"], [])

    def test_another_users_notification_is_404(self):
        other = make_user()
        notification = create_notification(
            other, kind=Notification.Kind.SYSTEM, title="Not yours", ttl_days=1
        )
        self.assertEqual(self.client.post(f"/api/v1/notifications/{notification.id}/read").status_code, 404)
        self.assertEqual(self.client.post(f"/api/v1/notifications/{notification.id}/dismiss").status_code, 404)

    def test_anonymous_requests_are_rejected(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get("/api/v1/notifications").status_code, 401)
        self.assertEqual(
            self.client.post("/api/v1/devices", {"token": "x", "platform": "ios"}).status_code,
            401,
        )
