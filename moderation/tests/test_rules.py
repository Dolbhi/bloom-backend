from django.conf import settings
from rest_framework.test import APITestCase

from core.tests.factories import make_moderator, make_plant, make_submission, make_user
from moderation.models import Review
from plants.models import PlantEdit
from submissions.models import SubmissionReport

RULES = settings.BLOOM


class PlantEditRuleTests(APITestCase):
    def setUp(self):
        self.mod = make_moderator()
        self.author = make_user()
        self.plant = make_plant("Golden Wattle")

    def make_edit(self, changes=None):
        return PlantEdit.objects.create(
            plant=self.plant,
            user=self.author,
            proposed_changes=changes or {"description": "More detail"},
        )

    def decide(self, edit, decision, comment=""):
        self.client.force_authenticate(self.mod)
        return self.client.post(
            f"/api/v1/moderation/plant-edits/{edit.id}/decision",
            {"decision": decision, "comment": comment},
        )

    def test_request_changes_requires_a_non_blank_comment(self):
        edit = self.make_edit()

        for comment in ("", "   "):
            response = self.decide(edit, "request_changes", comment)
            self.assertEqual(response.status_code, 400, response.data)

        edit.refresh_from_db()
        self.assertEqual(edit.status, "pending")
        self.assertFalse(Review.objects.exists())

    def test_request_changes_with_a_comment_does_not_change_reputation(self):
        edit = self.make_edit()

        response = self.decide(edit, "request_changes", "Please add a source.")

        self.assertEqual(response.status_code, 200, response.data)
        edit.refresh_from_db()
        self.author.refresh_from_db()
        self.mod.refresh_from_db()
        self.assertEqual(edit.status, "changes_requested")
        self.assertEqual(self.author.reputation, 0)
        self.assertEqual(self.mod.reputation, RULES["REP_REVIEW_COMPLETED"])

    def test_moderator_cannot_review_their_own_plant_edit(self):
        edit = PlantEdit.objects.create(
            plant=self.plant,
            user=self.mod,
            proposed_changes={"description": "My own change"},
        )

        response = self.decide(edit, "approve")

        self.assertEqual(response.status_code, 403)
        edit.refresh_from_db()
        self.assertEqual(edit.status, "pending")

    def test_a_plant_edit_can_only_be_decided_once(self):
        edit = self.make_edit()
        self.assertEqual(self.decide(edit, "approve").status_code, 200)

        other_mod = make_moderator()
        self.client.force_authenticate(other_mod)
        response = self.client.post(
            f"/api/v1/moderation/plant-edits/{edit.id}/decision",
            {"decision": "reject"},
        )

        self.assertEqual(response.status_code, 422, response.data)
        self.assertEqual(Review.objects.filter(plant_edit=edit).count(), 1)
        other_mod.refresh_from_db()
        self.assertEqual(other_mod.reputation, 0)

    def test_reject_subtracts_reputation_from_the_author(self):
        edit = self.make_edit()

        response = self.decide(edit, "reject", "Incorrect change.")

        self.assertEqual(response.status_code, 200, response.data)
        self.author.refresh_from_db()
        self.mod.refresh_from_db()
        self.assertEqual(self.author.reputation, RULES["REP_EDIT_REJECTED"])
        self.assertEqual(self.mod.reputation, RULES["REP_REVIEW_COMPLETED"])
        self.assertEqual(Review.objects.get().decision, "reject")

    def test_approve_applies_only_editable_fields(self):
        edit = self.make_edit(
            {"common_name": "Silver Wattle", "description": "New text", "status": "removed"}
        )

        response = self.decide(edit, "approve")

        self.assertEqual(response.status_code, 200, response.data)
        self.plant.refresh_from_db()
        self.author.refresh_from_db()
        self.assertEqual(self.plant.common_name, "Silver Wattle")
        self.assertEqual(self.plant.description, "New text")
        self.assertEqual(self.plant.status, "approved")
        self.assertEqual(self.author.reputation, RULES["REP_EDIT_APPROVED"])

    def test_non_moderator_and_anonymous_cannot_decide(self):
        edit = self.make_edit()

        self.client.force_authenticate(self.author)
        self.assertEqual(
            self.client.post(
                f"/api/v1/moderation/plant-edits/{edit.id}/decision",
                {"decision": "approve"},
            ).status_code,
            403,
        )

        self.client.force_authenticate(None)
        self.assertEqual(
            self.client.post(
                f"/api/v1/moderation/plant-edits/{edit.id}/decision",
                {"decision": "approve"},
            ).status_code,
            401,
        )


class SubmissionDecisionRuleTests(APITestCase):
    def setUp(self):
        self.mod = make_moderator()
        self.author = make_user()

    def decide(self, submission, decision, comment=""):
        self.client.force_authenticate(self.mod)
        return self.client.post(
            f"/api/v1/moderation/submissions/{submission.id}/decision",
            {"decision": decision, "comment": comment},
        )

    def test_request_changes_is_not_a_submission_decision(self):
        submission = make_submission(user=self.author)

        response = self.decide(submission, "request_changes", "Needs a better photo")

        self.assertEqual(response.status_code, 400, response.data)
        submission.refresh_from_db()
        self.assertEqual(submission.status, "approved")

    def test_cannot_take_down_a_changes_requested_submission(self):
        submission = make_submission(user=self.author, status="changes_requested")

        response = self.decide(submission, "remove")

        self.assertEqual(response.status_code, 422, response.data)
        submission.refresh_from_db()
        self.assertEqual(submission.status, "changes_requested")

    def test_moderator_cannot_restore_their_own_hidden_submission(self):
        submission = make_submission(user=self.mod, status="hidden")

        response = self.decide(submission, "approve")

        self.assertEqual(response.status_code, 403)
        submission.refresh_from_db()
        self.assertEqual(submission.status, "hidden")

    def test_anonymous_cannot_decide(self):
        submission = make_submission(user=self.author)
        self.client.force_authenticate(None)

        response = self.client.post(
            f"/api/v1/moderation/submissions/{submission.id}/decision",
            {"decision": "remove"},
        )

        self.assertEqual(response.status_code, 401)


class ReportDismissalRuleTests(APITestCase):
    def setUp(self):
        self.mod = make_moderator()
        self.author = make_user()
        self.reporter = make_user()
        self.submission = make_submission(user=self.author)
        self.report = SubmissionReport.objects.create(
            submission=self.submission,
            reporter=self.reporter,
            reason="The photo does not show this plant.",
        )

    def dismiss(self, user):
        self.client.force_authenticate(user)
        return self.client.post(f"/api/v1/moderation/reports/{self.report.id}/dismiss")

    def test_a_report_can_only_be_dismissed_once(self):
        self.assertEqual(self.dismiss(self.mod).status_code, 200)

        response = self.dismiss(self.mod)

        self.assertEqual(response.status_code, 409, response.data)
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, SubmissionReport.Status.DISMISSED)
        self.assertEqual(self.report.resolved_by, self.mod)

    def test_only_moderators_can_dismiss_reports(self):
        self.assertEqual(self.dismiss(self.author).status_code, 403)
        self.assertEqual(self.dismiss(self.reporter).status_code, 403)
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, SubmissionReport.Status.OPEN)

    def test_anonymous_cannot_dismiss_reports(self):
        self.assertEqual(self.dismiss(None).status_code, 401)
