import csv
import io
import json
import os
import tempfile
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from rest_framework.throttling import SimpleRateThrottle

from core.tests.factories import make_user
from feedback.export import COLUMNS
from feedback.models import Feedback
from feedback.throttling import FeedbackIPRateThrottle, FeedbackRateThrottle
from feedback.views import FeedbackCreateView

URL = "/api/v1/feedback"
SUMMARY_URL = "/api/v1/feedback/summary"


def bloom(**changes):
    return override_settings(BLOOM={**settings.BLOOM, **changes})


def anonymous_on(**changes):
    return bloom(FEEDBACK_ALLOW_ANONYMOUS=True, **changes)


def make_feedback(**extra):
    extra.setdefault("kind", Feedback.Kind.LIKE)
    extra.setdefault("message", "Nice app")
    return Feedback.objects.create(**extra)


class FeedbackCreateTests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_anonymous_feedback_is_off_by_default(self):
        self.assertFalse(settings.BLOOM["FEEDBACK_ALLOW_ANONYMOUS"])
        response = self.client.post(URL, {"kind": "like", "message": "Great"})
        self.assertEqual(response.status_code, 401)
        self.assertFalse(Feedback.objects.exists())

    def test_logged_in_user_can_send_feedback_and_is_linked(self):
        user = make_user()
        self.client.force_authenticate(user)
        response = self.client.post(URL, {"kind": "idea", "message": "Add a dark mode", "area": "profile"})
        self.assertEqual(response.status_code, 201, response.data)
        feedback = Feedback.objects.get()
        self.assertEqual(feedback.user, user)
        self.assertEqual(feedback.kind, "idea")
        self.assertEqual(feedback.area, "profile")
        self.assertEqual(feedback.status, Feedback.Status.NEW)

    def test_unverified_user_can_send_feedback(self):
        self.client.force_authenticate(make_user(is_email_verified=False))
        response = self.client.post(URL, {"kind": "bug", "message": "Map froze"})
        self.assertEqual(response.status_code, 201, response.data)

    @anonymous_on()
    def test_anonymous_feedback_when_allowed(self):
        device = uuid.uuid4()
        response = self.client.post(URL, {
            "kind": "like",
            "rating": 5,
            "message": "  Love the bloom pins!  ",
            "device_id": str(device),
            "platform": "ios",
            "app_version": "1.0.0",
        })
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(set(response.data), {"id", "created_at"})
        feedback = Feedback.objects.get(pk=response.data["id"])
        self.assertIsNone(feedback.user)
        self.assertEqual(feedback.rating, 5)
        self.assertEqual(feedback.message, "Love the bloom pins!")
        self.assertEqual(feedback.device_id, device)
        self.assertEqual(feedback.platform, "ios")
        self.assertEqual(feedback.app_version, "1.0.0")
        self.assertEqual(feedback.area, Feedback.Area.GENERAL)
        self.assertEqual(feedback.event, "")

    @anonymous_on()
    def test_logged_in_user_is_still_linked_when_anonymous_is_allowed(self):
        user = make_user()
        self.client.force_authenticate(user)
        response = self.client.post(URL, {"kind": "like", "rating": 4})
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(Feedback.objects.get().user, user)

    @anonymous_on(FEEDBACK_EVENT_TAG="demo-2026-12")
    def test_event_tag_comes_from_the_server_not_the_client(self):
        response = self.client.post(URL, {"kind": "like", "rating": 5, "event": "something-else"})
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(Feedback.objects.get().event, "demo-2026-12")

    @anonymous_on()
    def test_client_cannot_set_status_or_staff_note(self):
        response = self.client.post(URL, {"kind": "like", "rating": 5, "status": "actioned", "staff_note": "x"})
        self.assertEqual(response.status_code, 201, response.data)
        feedback = Feedback.objects.get()
        self.assertEqual(feedback.status, Feedback.Status.NEW)
        self.assertEqual(feedback.staff_note, "")

    @bloom(FEEDBACK_ENABLED=False, FEEDBACK_ALLOW_ANONYMOUS=True)
    def test_closed_feedback_returns_403_for_everyone(self):
        response = self.client.post(URL, {"kind": "like", "rating": 5})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["detail"], "Feedback is closed.")

        self.client.force_authenticate(make_user())
        response = self.client.post(URL, {"kind": "like", "rating": 5})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Feedback.objects.exists())

    @anonymous_on()
    def test_rating_only_and_message_only_are_both_fine(self):
        self.assertEqual(self.client.post(URL, {"kind": "like", "rating": 3}).status_code, 201)
        self.assertEqual(self.client.post(URL, {"kind": "dislike", "message": "Too slow"}).status_code, 201)

    @anonymous_on()
    def test_needs_a_message_or_a_rating(self):
        for body in ({"kind": "like"}, {"kind": "like", "message": "   "}, {"kind": "like", "rating": None}):
            with self.subTest(body=body):
                response = self.client.post(URL, body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data["message"], ["Write a comment or give a rating."])

    @anonymous_on()
    def test_invalid_fields_are_rejected(self):
        cases = [
            ({"rating": 5}, "kind"),
            ({"kind": "love", "rating": 5}, "kind"),
            ({"kind": "like", "rating": 0}, "rating"),
            ({"kind": "like", "rating": 6}, "rating"),
            ({"kind": "like", "rating": "great"}, "rating"),
            ({"kind": "like", "message": "x" * 2001}, "message"),
            ({"kind": "like", "rating": 5, "area": "kitchen"}, "area"),
            ({"kind": "like", "rating": 5, "platform": "windows"}, "platform"),
            ({"kind": "like", "rating": 5, "device_id": "not-a-uuid"}, "device_id"),
            ({"kind": "like", "rating": 5, "app_version": "1" * 41}, "app_version"),
        ]
        for body, field in cases:
            with self.subTest(body=body):
                response = self.client.post(URL, body)
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn(field, response.data)
        self.assertFalse(Feedback.objects.exists())

    @anonymous_on()
    def test_longest_message_is_accepted(self):
        response = self.client.post(URL, {"kind": "other", "message": "x" * 2000})
        self.assertEqual(response.status_code, 201, response.data)

    @anonymous_on()
    def test_every_documented_area_is_accepted(self):
        for area in ["general", "map", "search", "plant_details", "submit", "seasons",
                     "alerts", "profile", "account", "review", "other"]:
            with self.subTest(area=area):
                # A new device each time, so the 10/hour per-device limit doesn't kick in.
                body = {"kind": "like", "rating": 5, "area": area, "device_id": str(uuid.uuid4())}
                response = self.client.post(URL, body)
                self.assertEqual(response.status_code, 201, response.data)

    @anonymous_on()
    def test_malformed_json_is_a_400(self):
        response = self.client.post(URL, data="{not json", content_type="application/json")
        self.assertEqual(response.status_code, 400)

    @anonymous_on()
    def test_feedback_is_not_listed_publicly(self):
        make_feedback()
        self.assertEqual(self.client.get(URL).status_code, 405)


@anonymous_on()
class FeedbackThrottleTests(APITestCase):
    def setUp(self):
        cache.clear()

    def post(self, device=None, **extra):
        body = {"kind": "like", "rating": 5}
        if device:
            body["device_id"] = str(device)
        return self.client.post(URL, body, **extra)

    def test_view_uses_both_feedback_throttles(self):
        self.assertEqual(FeedbackCreateView.throttle_classes, [FeedbackIPRateThrottle, FeedbackRateThrottle])

    def test_each_device_has_its_own_limit_on_a_shared_ip(self):
        first, second = uuid.uuid4(), uuid.uuid4()
        with patch.dict(SimpleRateThrottle.THROTTLE_RATES, {"feedback": "2/hour", "feedback_ip": "100/hour"}):
            self.assertEqual([self.post(first).status_code for _ in range(3)], [201, 201, 429])
            # Same IP (the venue Wi-Fi), another phone: not blocked.
            self.assertEqual(self.post(second).status_code, 201)

    def test_ip_ceiling_stops_made_up_device_ids(self):
        with patch.dict(SimpleRateThrottle.THROTTLE_RATES, {"feedback": "100/hour", "feedback_ip": "3/hour"}):
            statuses = [self.post(uuid.uuid4()).status_code for _ in range(4)]
        self.assertEqual(statuses, [201, 201, 201, 429])
        self.assertEqual(Feedback.objects.count(), 3)

    def test_without_a_device_id_the_limit_is_per_ip(self):
        with patch.dict(SimpleRateThrottle.THROTTLE_RATES, {"feedback": "2/hour", "feedback_ip": "100/hour"}):
            statuses = [self.post().status_code for _ in range(3)]
            self.assertEqual(statuses, [201, 201, 429])
            other_ip = self.post(REMOTE_ADDR="203.0.113.9")
        self.assertEqual(other_ip.status_code, 201)

    def test_logged_in_users_are_limited_per_user_not_per_device(self):
        self.client.force_authenticate(make_user())
        with patch.dict(SimpleRateThrottle.THROTTLE_RATES, {"feedback": "2/hour", "feedback_ip": "100/hour"}):
            statuses = [self.post(uuid.uuid4()).status_code for _ in range(3)]
        self.assertEqual(statuses, [201, 201, 429])

    def test_throttled_response_says_when_to_retry(self):
        with patch.dict(SimpleRateThrottle.THROTTLE_RATES, {"feedback": "1/hour", "feedback_ip": "100/hour"}):
            self.post()
            response = self.post()
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response.headers)


class FeedbackSummaryTests(APITestCase):
    def setUp(self):
        self.staff = make_user(is_staff=True)

    def summary(self, **params):
        self.client.force_authenticate(self.staff)
        return self.client.get(SUMMARY_URL, params)

    def test_staff_only(self):
        self.assertEqual(self.client.get(SUMMARY_URL).status_code, 401)
        self.client.force_authenticate(make_user(role="moderator"))
        self.assertEqual(self.client.get(SUMMARY_URL).status_code, 403)
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get(SUMMARY_URL).status_code, 200)

    def test_empty_summary(self):
        response = self.summary()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total"], 0)
        self.assertEqual(response.data["rating_count"], 0)
        self.assertIsNone(response.data["average_rating"])
        self.assertIsNone(response.data["event"])
        self.assertEqual(response.data["by_kind"], dict.fromkeys(Feedback.Kind.values, 0))
        self.assertEqual(response.data["by_area"], dict.fromkeys(Feedback.Area.values, 0))
        self.assertEqual(response.data["latest"], [])

    def test_counts_and_average_leave_out_spam(self):
        make_feedback(kind="like", rating=5, area="map")
        make_feedback(kind="like", rating=4, area="map")
        make_feedback(kind="idea", rating=4, area="submit")
        make_feedback(kind="bug", rating=None, area="map")
        make_feedback(kind="dislike", rating=1, status=Feedback.Status.SPAM)

        data = self.summary().data
        self.assertEqual(data["total"], 4)
        self.assertEqual(data["rating_count"], 3)
        self.assertEqual(data["average_rating"], 4.33)
        self.assertEqual(data["by_kind"], {"like": 2, "dislike": 0, "bug": 1, "idea": 1, "other": 0})
        self.assertEqual(data["by_area"]["map"], 3)
        self.assertEqual(data["by_area"]["submit"], 1)
        self.assertEqual(data["by_area"]["general"], 0)
        self.assertEqual(sum(data["by_area"].values()), 4)

    def test_event_filter(self):
        make_feedback(event="demo-2026-12", rating=5)
        make_feedback(event="demo-2026-12", rating=3)
        make_feedback(event="", rating=1)

        self.assertEqual(self.summary().data["total"], 3)
        demo = self.summary(event="demo-2026-12").data
        self.assertEqual(demo["event"], "demo-2026-12")
        self.assertEqual(demo["total"], 2)
        self.assertEqual(demo["average_rating"], 4.0)
        self.assertEqual(self.summary(event="all").data["total"], 3)

        with bloom(FEEDBACK_EVENT_TAG="demo-2026-12"):
            current = self.summary().data
            self.assertEqual(current["event"], "demo-2026-12")
            self.assertEqual(current["total"], 2)
            self.assertEqual(self.summary(event="all").data["total"], 3)

    def test_latest_is_newest_first_and_limited(self):
        now = timezone.now()
        for minutes in range(12):
            entry = make_feedback(message=f"entry {minutes}")
            Feedback.objects.filter(pk=entry.pk).update(created_at=now - timedelta(minutes=minutes))

        latest = self.summary().data["latest"]
        self.assertEqual(len(latest), 10)
        self.assertEqual(latest[0]["message"], "entry 0")
        self.assertEqual(set(latest[0]), {"id", "kind", "rating", "area", "message", "created_at"})
        self.assertEqual(len(self.summary(limit=3).data["latest"]), 3)
        self.assertEqual(self.summary(limit=0).data["latest"], [])

    def test_bad_limit_is_a_400(self):
        for limit in ("-1", "51", "ten"):
            with self.subTest(limit=limit):
                response = self.summary(limit=limit)
                self.assertEqual(response.status_code, 400)
                self.assertIn("limit", response.data)


class ExportFeedbackCommandTests(TestCase):
    def export(self, *args):
        out = io.StringIO()
        call_command("export_feedback", *args, stdout=out, stderr=io.StringIO())
        return out.getvalue()

    def csv_rows(self, *args):
        return list(csv.DictReader(io.StringIO(self.export(*args))))

    def test_csv_has_every_column_and_no_email(self):
        user = make_user()
        make_feedback(user=user, rating=5, platform="android", app_version="1.0.0", device_id=uuid.uuid4())
        output = self.export()
        rows = list(csv.DictReader(io.StringIO(output)))
        self.assertEqual(list(rows[0]), COLUMNS)
        self.assertEqual(rows[0]["user_id"], str(user.id))
        self.assertEqual(rows[0]["logged_in"], "True")
        self.assertEqual(rows[0]["rating"], "5")
        self.assertNotIn(user.email, output)

    def test_spam_is_left_out_unless_asked_for(self):
        make_feedback(message="real")
        make_feedback(message="junk", status=Feedback.Status.SPAM)
        self.assertEqual([r["message"] for r in self.csv_rows()], ["real"])
        self.assertEqual(len(self.csv_rows("--include-spam")), 2)

    def test_event_and_since_filters(self):
        make_feedback(message="demo", event="demo-2026-12")
        old = make_feedback(message="old", event="demo-2026-12")
        Feedback.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=30))
        make_feedback(message="other", event="")

        self.assertEqual({r["message"] for r in self.csv_rows("--event", "demo-2026-12")}, {"demo", "old"})
        since = (timezone.localdate() - timedelta(days=1)).isoformat()
        self.assertEqual({r["message"] for r in self.csv_rows("--since", since)}, {"demo", "other"})
        with self.assertRaises(CommandError):
            self.export("--since", "16/12/2026")

    def test_spreadsheet_formulas_are_neutralised(self):
        make_feedback(message='=HYPERLINK("http://example.com","click")')
        make_feedback(message="-1 star, too slow")
        messages = {r["message"] for r in self.csv_rows()}
        self.assertEqual(messages, {"'=HYPERLINK(\"http://example.com\",\"click\")", "'-1 star, too slow"})

    def test_json_format(self):
        make_feedback(message="Hello 🌸", rating=4)
        data = json.loads(self.export("--format", "json"))
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["message"], "Hello 🌸")
        self.assertEqual(data[0]["rating"], 4)
        self.assertIs(data[0]["logged_in"], False)
        self.assertEqual(list(data[0]), COLUMNS)

    def test_output_file(self):
        make_feedback()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "exports", "feedback.csv")
            err = io.StringIO()
            call_command("export_feedback", "--output", path, stdout=io.StringIO(), stderr=err)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(len(list(csv.DictReader(f))), 1)
        self.assertIn("Wrote 1 feedback entry", err.getvalue())


# Admin pages use {% static %}; the production manifest storage needs collectstatic first.
@override_settings(STORAGES={
    **settings.STORAGES,
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
})
class FeedbackAdminTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(email="admin@example.com", password="pw-not-used-1234")
        self.client.force_login(self.admin)
        self.url = "/admin/feedback/feedback/"

    def test_changelist_and_change_page_load(self):
        entry = make_feedback(message="Lovely", rating=5)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.get(f"{self.url}{entry.pk}/change/").status_code, 200)

    def test_feedback_cannot_be_added_in_admin(self):
        self.assertEqual(self.client.get(f"{self.url}add/").status_code, 403)

    def test_mark_spam_action(self):
        first, second = make_feedback(), make_feedback()
        response = self.client.post(self.url, {"action": "mark_spam", "_selected_action": [first.pk]})
        self.assertEqual(response.status_code, 302)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, Feedback.Status.SPAM)
        self.assertEqual(second.status, Feedback.Status.NEW)

    def test_export_csv_action(self):
        make_feedback(message="Great 🌸")
        entry = make_feedback(message="=1+1")
        response = self.client.post(self.url, {"action": "export_csv", "_selected_action": [entry.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("attachment;", response["Content-Disposition"])
        rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual([r["message"] for r in rows], ["'=1+1"])

    def test_staff_can_triage_status_and_note_only(self):
        entry = make_feedback(message="Original", rating=2)
        response = self.client.post(f"{self.url}{entry.pk}/change/", {
            "status": "actioned",
            "staff_note": "Fixed in 1.0.1",
            "message": "Changed",
        })
        self.assertEqual(response.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(entry.status, "actioned")
        self.assertEqual(entry.staff_note, "Fixed in 1.0.1")
        self.assertEqual(entry.message, "Original")
