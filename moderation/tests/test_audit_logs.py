from rest_framework.test import APITestCase

from core.tests.factories import make_moderator, make_plant, make_submission, make_user
from moderation.models import ModerationLog
from plants.models import PlantEdit
from submissions.models import SubmissionReport


def decide_submission(client, submission, decision="remove", comment=""):
    return client.post(
        f"/api/v1/moderation/submissions/{submission.id}/decision",
        {"decision": decision, "comment": comment},
    )


def decide_plant_edit(client, edit, decision, comment=""):
    return client.post(
        f"/api/v1/moderation/plant-edits/{edit.id}/decision",
        {"decision": decision, "comment": comment},
    )


class SubmissionAuditLogTests(APITestCase):
    def setUp(self):
        self.mod = make_moderator()
        self.author = make_user()
        self.submission = make_submission(user=self.author)
        self.client.force_authenticate(self.mod)

    def test_removal_writes_audit_log(self):
        response = decide_submission(self.client, self.submission, comment="Photo is misleading")
        self.assertEqual(response.status_code, 200, response.data)

        log = ModerationLog.objects.get()
        self.assertEqual(log.actor, self.mod)
        self.assertEqual(log.target_user, self.author)
        self.assertEqual(log.action, ModerationLog.Action.SUBMISSION_REMOVED)
        self.assertEqual(log.target_type, ModerationLog.TargetType.SUBMISSION)
        self.assertEqual(log.target_id, self.submission.id)
        self.assertEqual(log.submission, self.submission)
        self.assertEqual(log.review.decision, "remove")
        self.assertEqual(log.comment, "Photo is misleading")
        self.assertEqual(log.details["decision"], "remove")
        self.assertEqual(log.details["previous_status"], "approved")
        self.assertEqual(log.details["new_status"], "removed")
        self.assertIsNotNone(log.created_at)

    def test_restore_writes_restored_audit_log(self):
        hidden = make_submission(user=self.author, status="hidden")
        response = decide_submission(self.client, hidden, "approve", "Reports were mistaken.")
        self.assertEqual(response.status_code, 200, response.data)

        log = ModerationLog.objects.get()
        self.assertEqual(log.action, ModerationLog.Action.SUBMISSION_RESTORED)
        self.assertEqual(log.review.decision, "approve")
        self.assertEqual(log.details["previous_status"], "hidden")
        self.assertEqual(log.details["new_status"], "approved")

    def test_failed_decision_writes_no_log(self):
        decide_submission(self.client, self.submission)
        self.client.force_authenticate(make_moderator())
        self.assertEqual(decide_submission(self.client, self.submission).status_code, 422)
        self.assertEqual(ModerationLog.objects.count(), 1)

    def test_normal_user_cannot_read_audit_log(self):
        self.client.force_authenticate(self.author)
        self.assertEqual(self.client.get("/api/v1/moderation/logs").status_code, 403)

    def test_anonymous_cannot_read_audit_log(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get("/api/v1/moderation/logs").status_code, 401)

    def test_moderator_can_read_and_filter_audit_log(self):
        decide_submission(self.client, self.submission)
        other = make_submission(user=self.author)
        decide_submission(self.client, other)

        response = self.client.get("/api/v1/moderation/logs")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data["results"]), 2)
        self.assertEqual(response.data["results"][0]["action"], "submission_removed")
        self.assertEqual(response.data["results"][0]["actor"]["id"], self.mod.id)
        self.assertEqual(response.data["results"][0]["target_user"]["id"], self.author.id)

        filtered = self.client.get(
            "/api/v1/moderation/logs", {"target_type": "submission", "target_id": self.submission.id}
        )
        self.assertEqual(len(filtered.data["results"]), 1)
        self.assertEqual(filtered.data["results"][0]["target_id"], str(self.submission.id))

        self.assertEqual(
            self.client.get("/api/v1/moderation/logs", {"action": "not-an-action"}).status_code,
            400,
        )


class PlantEditAuditLogTests(APITestCase):
    def setUp(self):
        self.mod = make_moderator()
        self.author = make_user()
        self.plant = make_plant("Golden Wattle")
        self.client.force_authenticate(self.mod)

    def test_approve_writes_audit_log(self):
        edit = PlantEdit.objects.create(
            plant=self.plant,
            user=self.author,
            proposed_changes={"scientific_name": "Acacia pycnantha"},
            reason="Correct name",
        )
        response = decide_plant_edit(self.client, edit, "approve")
        self.assertEqual(response.status_code, 200, response.data)

        log = ModerationLog.objects.get()
        self.assertEqual(log.actor, self.mod)
        self.assertEqual(log.target_user, self.author)
        self.assertEqual(log.action, ModerationLog.Action.PLANT_EDIT_APPROVED)
        self.assertEqual(log.target_type, ModerationLog.TargetType.PLANT_EDIT)
        self.assertEqual(log.target_id, edit.id)
        self.assertEqual(log.plant_edit, edit)
        self.assertEqual(log.details["previous_status"], "pending")
        self.assertEqual(log.details["new_status"], "approved")
        self.assertEqual(log.details["proposed_changes"], {"scientific_name": "Acacia pycnantha"})
        self.assertEqual(log.details["applied_changes"], {"scientific_name": "Acacia pycnantha"})
        self.assertEqual(log.details["reason"], "Correct name")

    def test_request_changes_writes_audit_log(self):
        edit = PlantEdit.objects.create(
            plant=self.plant,
            user=self.author,
            proposed_changes={"description": "Needs work"},
        )
        response = decide_plant_edit(self.client, edit, "request_changes", "Please add a source")
        self.assertEqual(response.status_code, 200, response.data)

        log = ModerationLog.objects.get()
        self.assertEqual(log.action, ModerationLog.Action.PLANT_EDIT_CHANGES_REQUESTED)
        self.assertEqual(log.comment, "Please add a source")
        self.assertEqual(log.details["new_status"], "changes_requested")

    def test_reject_writes_audit_log(self):
        edit = PlantEdit.objects.create(
            plant=self.plant,
            user=self.author,
            proposed_changes={"description": "Incorrect information"},
        )
        response = decide_plant_edit(self.client, edit, "reject")
        self.assertEqual(response.status_code, 200, response.data)

        log = ModerationLog.objects.get()
        self.assertEqual(log.action, ModerationLog.Action.PLANT_EDIT_REJECTED)
        self.assertEqual(log.target_type, ModerationLog.TargetType.PLANT_EDIT)
        self.assertEqual(log.target_id, edit.id)
        self.assertEqual(log.plant_edit, edit)
        self.assertEqual(log.details["previous_status"], "pending")
        self.assertEqual(log.details["new_status"], "rejected")

    def test_conflict_writes_no_audit_log(self):
        make_plant("A", "Acacia pycnantha")
        edit = PlantEdit.objects.create(
            plant=self.plant,
            user=self.author,
            proposed_changes={"scientific_name": "acacia PYCNANTHA"},
        )
        self.assertEqual(decide_plant_edit(self.client, edit, "approve").status_code, 409)
        self.assertEqual(ModerationLog.objects.count(), 0)


class ReportAuditLogTests(APITestCase):
    def test_dismissing_report_writes_audit_log(self):
        mod = make_moderator()
        author = make_user()
        reporter = make_user()
        submission = make_submission(user=author)

        self.client.force_authenticate(reporter)
        report_response = self.client.post(
            f"/api/v1/submissions/{submission.id}/reports",
            {"reason": "The photo is unrelated to the plant."},
        )
        self.assertEqual(report_response.status_code, 201, report_response.data)
        report = SubmissionReport.objects.get(pk=report_response.data["id"])

        self.client.force_authenticate(mod)
        response = self.client.post(f"/api/v1/moderation/reports/{report.id}/dismiss")
        self.assertEqual(response.status_code, 200, response.data)

        log = ModerationLog.objects.get()
        self.assertEqual(log.actor, mod)
        self.assertEqual(log.target_user, reporter)
        self.assertEqual(log.action, ModerationLog.Action.REPORT_DISMISSED)
        self.assertEqual(log.target_type, ModerationLog.TargetType.SUBMISSION_REPORT)
        self.assertEqual(log.target_id, report.id)
        self.assertEqual(log.report, report)
        self.assertEqual(log.submission, submission)
        self.assertEqual(log.details["reason"], "The photo is unrelated to the plant.")
        self.assertEqual(log.details["new_status"], "dismissed")


class ReviewerStatusAuditLogTests(APITestCase):
    def test_reviewer_status_change_writes_audit_log(self):
        mod = make_moderator()
        user = make_user()
        self.client.force_authenticate(mod)

        response = self.client.patch(
            f"/api/v1/users/{user.id}/reviewer-status", {"disabled": True}
        )
        self.assertEqual(response.status_code, 200, response.data)

        log = ModerationLog.objects.get()
        self.assertEqual(log.actor, mod)
        self.assertEqual(log.target_user, user)
        self.assertEqual(log.action, ModerationLog.Action.REVIEWER_DISABLED)
        self.assertEqual(log.target_type, ModerationLog.TargetType.USER)
        self.assertEqual(log.target_id, user.id)
        self.assertEqual(log.details["previous"], False)
        self.assertEqual(log.details["new"], True)

    def test_unchanged_reviewer_status_writes_no_log(self):
        mod = make_moderator()
        user = make_user()
        self.client.force_authenticate(mod)

        response = self.client.patch(
            f"/api/v1/users/{user.id}/reviewer-status", {"disabled": False}
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(ModerationLog.objects.count(), 0)

    def test_reviewer_reenabled_writes_audit_log(self):
        mod = make_moderator()
        user = make_user(reviewer_disabled=True)
        self.client.force_authenticate(mod)

        response = self.client.patch(
            f"/api/v1/users/{user.id}/reviewer-status", {"disabled": False}
        )
        self.assertEqual(response.status_code, 200, response.data)

        log = ModerationLog.objects.get()
        self.assertEqual(log.actor, mod)
        self.assertEqual(log.target_user, user)
        self.assertEqual(log.action, ModerationLog.Action.REVIEWER_ENABLED)
        self.assertEqual(log.target_type, ModerationLog.TargetType.USER)
        self.assertEqual(log.target_id, user.id)
        self.assertEqual(log.details["previous"], True)
        self.assertEqual(log.details["new"], False)
