from django.conf import settings
from rest_framework.test import APITestCase

from core.tests.factories import make_moderator, make_submission, make_user

RULES = settings.BLOOM


class ReviewerEligibilityTests(APITestCase):
    def make_eligible_user(self, **extra):
        user = make_user(reputation=RULES["MODERATOR_REPUTATION"], **extra)
        for _ in range(RULES["REVIEWER_MIN_APPROVED_SUBMISSIONS"]):
            make_submission(user=user, status="approved")
        return user

    def test_new_user_cannot_review(self):
        user = make_user()
        self.assertFalse(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["reason"], "reputation_too_low")

    def test_reputation_alone_is_not_enough(self):
        user = make_user(reputation=RULES["MODERATOR_REPUTATION"])
        self.assertFalse(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["reason"], "not_enough_approved_submissions")

    def test_approved_submissions_alone_are_not_enough(self):
        user = make_user()
        for _ in range(RULES["REVIEWER_MIN_APPROVED_SUBMISSIONS"]):
            make_submission(user=user, status="approved")
        self.assertFalse(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["reason"], "reputation_too_low")

    def test_meeting_both_metrics_unlocks_reviewing(self):
        user = self.make_eligible_user()
        self.assertTrue(user.can_moderate)
        eligibility = user.reviewer_eligibility
        self.assertTrue(eligibility["eligible"])
        self.assertEqual(eligibility["reason"], "eligible")
        self.assertEqual(eligibility["reputation"], RULES["MODERATOR_REPUTATION"])
        self.assertEqual(
            eligibility["approved_submissions"], RULES["REVIEWER_MIN_APPROVED_SUBMISSIONS"]
        )

    def test_promoted_roles_do_not_need_the_metrics(self):
        self.assertTrue(make_moderator().can_moderate)
        self.assertTrue(make_user(role="admin").can_moderate)
        self.assertEqual(make_moderator().reviewer_eligibility["reason"], "role")

    def test_manual_disable_overrides_the_metrics(self):
        user = self.make_eligible_user(reviewer_disabled=True)
        self.assertFalse(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["reason"], "disabled")
        self.client.force_authenticate(user)
        self.assertEqual(self.client.get("/api/v1/moderation/queue").status_code, 403)

    def test_inactive_user_cannot_review(self):
        user = self.make_eligible_user(is_active=False)
        self.assertFalse(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["reason"], "inactive")

    def test_superuser_keeps_review_access(self):
        user = make_user(is_superuser=True, is_staff=True, reviewer_disabled=True)
        self.assertTrue(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["reason"], "superuser")

    def test_me_exposes_the_eligibility_breakdown(self):
        user = self.make_eligible_user()
        self.client.force_authenticate(user)
        data = self.client.get("/api/v1/users/me").data
        self.assertTrue(data["can_moderate"])
        self.assertFalse(data["reviewer_disabled"])
        self.assertEqual(
            data["reviewer_eligibility"]["approved_submissions_required"],
            RULES["REVIEWER_MIN_APPROVED_SUBMISSIONS"],
        )


class ReviewerStatusAdminTests(APITestCase):
    def setUp(self):
        self.admin = make_user(role="admin")
        self.target = make_user(reputation=RULES["MODERATOR_REPUTATION"])
        for _ in range(RULES["REVIEWER_MIN_APPROVED_SUBMISSIONS"]):
            make_submission(user=self.target, status="approved")

    def set_status(self, user, disabled, target=None):
        self.client.force_authenticate(user)
        return self.client.patch(
            f"/api/v1/users/{(target or self.target).id}/reviewer-status",
            {"disabled": disabled},
        )

    def test_admin_can_disable_and_reenable_reviewer(self):
        res = self.set_status(self.admin, True)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertFalse(res.data["can_moderate"])
        self.assertEqual(res.data["reviewer_eligibility"]["reason"], "disabled")
        self.target.refresh_from_db()
        self.assertTrue(self.target.reviewer_disabled)

        res = self.set_status(self.admin, False)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertTrue(res.data["can_moderate"])
        self.target.refresh_from_db()
        self.assertFalse(self.target.reviewer_disabled)

    def test_regular_user_cannot_change_reviewer_status(self):
        res = self.set_status(make_user(), True)
        self.assertEqual(res.status_code, 403)
        self.target.refresh_from_db()
        self.assertFalse(self.target.reviewer_disabled)

    def test_moderator_cannot_change_reviewer_status(self):
        res = self.set_status(make_moderator(), True)
        self.assertEqual(res.status_code, 403)
        self.target.refresh_from_db()
        self.assertFalse(self.target.reviewer_disabled)
