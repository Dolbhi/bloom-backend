from django.conf import settings
from django.test import override_settings
from rest_framework.test import APITestCase

from core.tests.factories import make_moderator, make_plant, make_submission, make_user
from moderation.models import ReputationEvent, Review
from moderation.services import add_reputation, rebuild_reputation
from plants.models import PlantEdit
from submissions.models import Submission, SubmissionReport

REP = settings.BLOOM


def decide(client, sub, decision, comment=""):
    return client.post(f"/api/v1/moderation/submissions/{sub.id}/decision", {"decision": decision, "comment": comment})


class PermissionTests(APITestCase):
    def test_normal_user_blocked(self):
        self.client.force_authenticate(make_user())
        self.assertEqual(self.client.get("/api/v1/moderation/queue").status_code, 403)

    def test_anonymous_blocked(self):
        self.assertEqual(self.client.get("/api/v1/moderation/queue").status_code, 401)

    def add_submissions(self, user, approved=0, rejected=0):
        plant = make_plant()
        for status, count in (("approved", approved), ("rejected", rejected)):
            for _ in range(count):
                make_submission(user=user, plant=plant, status=status)

    def test_high_reputation_and_good_contribution_history_allowed(self):
        user = make_user(reputation=REP["MODERATOR_REPUTATION"])
        self.add_submissions(user, approved=REP["REVIEWER_MIN_SUBMISSIONS"])
        self.client.force_authenticate(user)
        self.assertEqual(self.client.get("/api/v1/moderation/queue").status_code, 200)

    def test_high_reputation_without_enough_submissions_blocked(self):
        self.client.force_authenticate(make_user(reputation=REP["MODERATOR_REPUTATION"]))
        self.assertEqual(self.client.get("/api/v1/moderation/queue").status_code, 403)

    def test_high_reputation_with_too_many_declined_blocked(self):
        rejected = REP["REVIEWER_MIN_SUBMISSIONS"] * REP["REVIEWER_MAX_DECLINED_PERCENT"] // 100
        user = make_user(reputation=REP["MODERATOR_REPUTATION"])
        self.add_submissions(
            user,
            approved=REP["REVIEWER_MIN_SUBMISSIONS"] - rejected,
            rejected=rejected,
        )
        self.client.force_authenticate(user)
        self.assertEqual(self.client.get("/api/v1/moderation/queue").status_code, 403)


class QueueTests(APITestCase):
    def test_queue_contains_pending_edits_but_not_accepted_submissions(self):
        mod = make_moderator()
        first = PlantEdit.objects.create(plant=make_plant(), user=make_user(), proposed_changes={"description": "x"})
        second = PlantEdit.objects.create(plant=make_plant(), user=make_user(), proposed_changes={"description": "y"})
        PlantEdit.objects.create(plant=make_plant(), user=mod, proposed_changes={"description": "own"})
        make_submission(status="approved")
        self.client.force_authenticate(mod)
        res = self.client.get("/api/v1/moderation/queue")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            [(item["type"], item["id"]) for item in res.data["results"]],
            [("plant_edit", first.id), ("plant_edit", second.id)],
        )
        self.assertEqual(
            self.client.get("/api/v1/moderation/queue", {"type": "plant_edit"}).data["results"],
            res.data["results"],
        )
        self.assertEqual(self.client.get("/api/v1/moderation/queue", {"type": "submission"}).status_code, 400)

    def test_queue_cursor_paginates_mixed_records(self):
        moderator = make_moderator()
        for name in ("First", "Second"):
            PlantEdit.objects.create(
                plant=make_plant(name),
                user=make_user(),
                proposed_changes={"description": name},
            )
        self.client.force_authenticate(moderator)
        first = self.client.get("/api/v1/moderation/queue", {"limit": 1})
        self.assertEqual(len(first.data["results"]), 1)
        self.assertIsNotNone(first.data["next"])
        second = self.client.get(first.data["next"])
        self.assertEqual(len(second.data["results"]), 1)
        self.assertNotEqual(first.data["results"][0]["id"], second.data["results"][0]["id"])
        previous = self.client.get(second.data["previous"])
        self.assertEqual(previous.data["results"][0]["id"], first.data["results"][0]["id"])

    def test_low_reputation_flag(self):
        PlantEdit.objects.create(
            plant=make_plant(),
            user=make_user(reputation=-20),
            proposed_changes={"description": "x"},
        )
        self.client.force_authenticate(make_moderator())
        item = self.client.get("/api/v1/moderation/queue", {"type": "plant_edit"}).data["results"][0]
        self.assertTrue(item["contributor"]["low_reputation"])


class DecisionTests(APITestCase):
    def setUp(self):
        self.mod = make_moderator()
        self.author = make_user()
        self.plant = make_plant("Purple tree")
        self.sub = make_submission(user=self.author, plant=self.plant)
        add_reputation(
            self.author.id,
            REP["REP_SUBMISSION_APPROVED"],
            ReputationEvent.Reason.SUBMISSION_APPROVED,
            submission=self.sub,
        )
        self.client.force_authenticate(self.mod)

    def rep(self, user):
        user.refresh_from_db()
        return user.reputation

    def test_takedown_reverses_reputation_and_records_review(self):
        res = decide(self.client, self.sub, "remove", "Confirmed by report.")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["submission"]["status"], "removed")
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, "removed")
        self.assertEqual(self.rep(self.author), 0)
        self.assertEqual(self.rep(self.mod), REP["REP_REVIEW_COMPLETED"])
        review = Review.objects.get()
        self.assertEqual(review.submission_revision, 1)
        self.assertEqual(review.decision, "remove")
        self.assertEqual(review.comment, "Confirmed by report.")

    def test_second_decision_is_422_and_no_double_reputation(self):
        decide(self.client, self.sub, "remove")
        other_mod = make_moderator()
        self.client.force_authenticate(other_mod)
        self.assertEqual(decide(self.client, self.sub, "remove").status_code, 422)
        self.assertEqual(self.rep(self.author), 0)
        self.assertEqual(self.rep(other_mod), 0)
        self.assertEqual(Review.objects.count(), 1)

    def test_cannot_review_own(self):
        own = make_submission(user=self.mod)
        res = decide(self.client, own, "remove")
        self.assertEqual(res.status_code, 403)

    def test_invalid_decision(self):
        self.assertEqual(decide(self.client, self.sub, "maybe").status_code, 400)
        self.assertEqual(decide(self.client, self.sub, "approve").status_code, 422)

    def test_owner_sees_reviewer_comment(self):
        decide(self.client, self.sub, "remove", "Photo is misleading")
        self.client.force_authenticate(self.author)
        me = self.client.get("/api/v1/users/me").data
        self.assertEqual(me["submissions"]["results"][0]["latest_review"]["comment"], "Photo is misleading")

    def test_rebuild_matches_cached_scores(self):
        decide(self.client, self.sub, "remove")
        type(self.author).objects.filter(pk=self.author.pk).update(reputation=999)
        self.assertEqual(rebuild_reputation(), 1)
        self.assertEqual(self.rep(self.author), 0)


class ReportModerationTests(APITestCase):
    def setUp(self):
        self.mod = make_moderator()
        self.author = make_user()
        self.submission = make_submission(user=self.author)
        self.client.force_authenticate(make_user())
        report_response = self.client.post(
            f"/api/v1/submissions/{self.submission.id}/reports",
            {"reason": "The photo is unrelated to the plant."},
        )
        self.assertEqual(report_response.status_code, 201, report_response.data)
        self.report = SubmissionReport.objects.get(pk=report_response.data["id"])
        self.client.force_authenticate(self.mod)

    def test_report_appears_in_moderator_queue_and_can_be_dismissed(self):
        response = self.client.get("/api/v1/moderation/queue", {"type": "report"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"][0]["id"], self.report.id)

        detail = self.client.get(f"/api/v1/moderation/submissions/{self.submission.id}")
        self.assertEqual(detail.data["reports"][0]["reason"], self.report.reason)

        response = self.client.post(f"/api/v1/moderation/reports/{self.report.id}/dismiss")
        self.assertEqual(response.status_code, 200, response.data)
        self.submission.refresh_from_db()
        self.report.refresh_from_db()
        self.assertEqual(self.submission.status, "approved")
        self.assertEqual(self.report.status, SubmissionReport.Status.DISMISSED)
        self.assertIsNotNone(self.report.resolved_at)

    def test_takedown_hides_submission_and_reverses_auto_accept_reputation(self):
        add_reputation(
            self.author.id,
            REP["REP_SUBMISSION_APPROVED"],
            ReputationEvent.Reason.SUBMISSION_APPROVED,
            submission=self.submission,
        )
        response = decide(self.client, self.submission, "remove", "Confirmed by report.")
        self.assertEqual(response.status_code, 200, response.data)

        self.submission.refresh_from_db()
        self.author.refresh_from_db()
        self.report.refresh_from_db()
        self.assertEqual(self.submission.status, "removed")
        self.assertEqual(self.author.reputation, 0)
        self.assertEqual(self.report.status, SubmissionReport.Status.REMOVED)
        self.assertTrue(Submission.objects.filter(pk=self.submission.pk).exists())
        self.client.force_authenticate(None)
        self.assertEqual(
            self.client.get(f"/api/v1/submissions/{self.submission.id}").status_code, 404
        )

        self.client.force_authenticate(self.mod)
        repeat = decide(self.client, self.submission, "remove")
        self.assertEqual(repeat.status_code, 422)

    def test_own_submission_report_cannot_be_dismissed(self):
        own_mod = make_moderator()
        own_submission = make_submission(user=own_mod)
        report_response = self.client.post(
            f"/api/v1/submissions/{own_submission.id}/reports",
            {"reason": "Needs review."},
        )
        report = SubmissionReport.objects.get(pk=report_response.data["id"])
        self.client.force_authenticate(own_mod)
        response = self.client.post(f"/api/v1/moderation/reports/{report.id}/dismiss")
        self.assertEqual(response.status_code, 403)


class DuplicateTests(APITestCase):
    def test_nearby_same_plant_overlapping_dates(self):
        plant = make_plant()
        target = make_submission(plant=plant, lat=-37.8800, lng=145.0600)
        dup = make_submission(plant=plant, lat=-37.8803, lng=145.0602, status="approved")   # ~40 m away
        make_submission(plant=plant, lat=-37.90, lng=145.10, status="approved")             # km away
        self.client.force_authenticate(make_moderator())
        res = self.client.get(f"/api/v1/moderation/submissions/{target.id}")
        self.assertEqual([d["id"] for d in res.data["possible_duplicates"]], [dup.id])
        self.assertLess(res.data["possible_duplicates"][0]["metres_away"], 100)


class PlantEditDecisionTests(APITestCase):
    def test_approve_applies_changes(self):
        plant = make_plant("Golden Wattle")
        author = make_user()
        edit = PlantEdit.objects.create(plant=plant, user=author, proposed_changes={"scientific_name": "Acacia pycnantha"})
        self.client.force_authenticate(make_moderator())
        res = self.client.post(f"/api/v1/moderation/plant-edits/{edit.id}/decision", {"decision": "approve"})
        self.assertEqual(res.status_code, 200, res.data)
        plant.refresh_from_db()
        author.refresh_from_db()
        self.assertEqual(plant.scientific_name, "Acacia pycnantha")
        self.assertEqual(author.reputation, REP["REP_EDIT_APPROVED"])

    def test_plant_edit_cannot_be_taken_down_as_a_submission(self):
        edit = PlantEdit.objects.create(
            plant=make_plant(),
            user=make_user(),
            proposed_changes={"description": "Updated description"},
        )
        self.client.force_authenticate(make_moderator())
        res = self.client.post(
            f"/api/v1/moderation/plant-edits/{edit.id}/decision",
            {"decision": "remove"},
        )
        self.assertEqual(res.status_code, 400)
        edit.refresh_from_db()
        self.assertEqual(edit.status, "pending")

    def test_duplicate_scientific_name_is_409(self):
        make_plant("A", "Acacia pycnantha")
        plant = make_plant("B")
        edit = PlantEdit.objects.create(plant=plant, user=make_user(), proposed_changes={"scientific_name": "acacia PYCNANTHA"})
        self.client.force_authenticate(make_moderator())
        res = self.client.post(f"/api/v1/moderation/plant-edits/{edit.id}/decision", {"decision": "approve"})
        self.assertEqual(res.status_code, 409)
        edit.refresh_from_db()
        self.assertEqual(edit.status, "pending")   # rolled back


@override_settings(BLOOM={**settings.BLOOM, "REPORT_HIDE_THRESHOLD": 3})
class HiddenSubmissionModerationTests(APITestCase):
    def setUp(self):
        self.mod = make_moderator()
        self.author = make_user()
        self.submission = make_submission(user=self.author)
        self.reports = []
        for index, reputation in enumerate((-50, 10, 100)):
            self.client.force_authenticate(make_user(reputation=reputation))
            response = self.client.post(
                f"/api/v1/submissions/{self.submission.id}/reports",
                {"reason": f"Report {index + 1}."},
            )
            self.assertEqual(response.status_code, 201, response.data)
            self.reports.append(SubmissionReport.objects.get(pk=response.data["id"]))
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.status, "hidden")
        self.client.force_authenticate(self.mod)

    def test_queue_serves_thumbnail_urls(self):
        response = self.client.get("/api/v1/moderation/queue", {"type": "report"})
        self.assertEqual(response.status_code, 200)
        item = next(
            i for i in response.data["results"] if str(i["submission_id"]) == str(self.submission.id)
        )
        self.assertIn("size=thumbnail", item["thumbnail_url"])

    def test_queue_prioritises_higher_weight_reports(self):
        low_submission = make_submission()
        high_submission = make_submission()
        low = SubmissionReport.objects.create(
            submission=low_submission,
            reporter=make_user(),
            reason="Low weight",
            weight=1,
        )
        high = SubmissionReport.objects.create(
            submission=high_submission,
            reporter=make_user(),
            reason="High weight",
            weight=10,
        )
        response = self.client.get("/api/v1/moderation/queue", {"type": "report"})
        self.assertEqual(response.status_code, 200)
        ids = [item["id"] for item in response.data["results"]]
        self.assertLess(ids.index(high.id), ids.index(low.id))
        weights = {item["id"]: item["weight"] for item in response.data["results"]}
        self.assertEqual(weights[high.id], 10)
        self.assertEqual(weights[low.id], 1)

    def test_moderator_can_restore_hidden_submission_and_dismiss_reports(self):
        response = decide(self.client, self.submission, "approve", "Reports were mistaken.")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["submission"]["status"], "approved")
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.status, "approved")
        for report in self.reports:
            report.refresh_from_db()
            self.assertEqual(report.status, SubmissionReport.Status.DISMISSED)
            self.assertIsNotNone(report.resolved_at)
        self.client.force_authenticate(None)
        self.assertEqual(
            self.client.get(f"/api/v1/submissions/{self.submission.id}").status_code, 200
        )

    def test_moderator_can_take_down_hidden_submission_and_mark_reports_removed(self):
        add_reputation(
            self.author.id,
            REP["REP_SUBMISSION_APPROVED"],
            ReputationEvent.Reason.SUBMISSION_APPROVED,
            submission=self.submission,
        )
        response = decide(self.client, self.submission, "remove", "Confirmed by reports.")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["submission"]["status"], "removed")
        self.submission.refresh_from_db()
        self.author.refresh_from_db()
        self.assertEqual(self.submission.status, "removed")
        self.assertEqual(self.author.reputation, 0)
        for report in self.reports:
            report.refresh_from_db()
            self.assertEqual(report.status, SubmissionReport.Status.REMOVED)

    def test_approve_is_only_for_hidden_submissions(self):
        self.client.force_authenticate(self.mod)
        response = decide(self.client, make_submission(), "approve")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(Review.objects.filter(submission__status="approved", decision="approve").count(), 0)
