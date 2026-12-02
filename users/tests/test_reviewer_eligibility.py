from django.conf import settings
from rest_framework.test import APITestCase

from core.tests.factories import make_moderator, make_plant, make_submission, make_user

RULES = settings.BLOOM
MIN_SUBMISSIONS = RULES["REVIEWER_MIN_SUBMISSIONS"]
MAX_DECLINED_PERCENT = RULES["REVIEWER_MAX_DECLINED_PERCENT"]


def add_submissions(user, approved=0, rejected=0, changes_requested=0, removed=0):
    plant = make_plant()
    for status, count in (
        ("approved", approved),
        ("rejected", rejected),
        ("changes_requested", changes_requested),
        ("removed", removed),
    ):
        for _ in range(count):
            make_submission(user=user, plant=plant, status=status)
    return user


class ReviewerEligibilityTests(APITestCase):
    def make_eligible_user(self, **extra):
        user = make_user(reputation=RULES["MODERATOR_REPUTATION"], **extra)
        return add_submissions(user, approved=MIN_SUBMISSIONS)

    def test_new_user_cannot_review(self):
        user = make_user()
        self.assertFalse(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["reason"], "reputation_too_low")

    def test_reputation_alone_is_not_enough(self):
        user = make_user(reputation=RULES["MODERATOR_REPUTATION"])
        self.assertFalse(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["reason"], "not_enough_submissions")

    def test_changes_requested_submissions_do_not_count_toward_the_review_history(self):
        user = add_submissions(
            make_user(reputation=RULES["MODERATOR_REPUTATION"]),
            changes_requested=MIN_SUBMISSIONS,
        )
        self.assertFalse(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["submissions"], 0)
        self.assertEqual(user.reviewer_eligibility["reason"], "not_enough_submissions")

    def test_submissions_alone_are_not_enough(self):
        user = add_submissions(make_user(), approved=MIN_SUBMISSIONS)
        self.assertFalse(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["reason"], "reputation_too_low")

    def test_meeting_all_metrics_unlocks_reviewing(self):
        user = self.make_eligible_user()
        self.assertTrue(user.can_moderate)
        eligibility = user.reviewer_eligibility
        self.assertTrue(eligibility["eligible"])
        self.assertEqual(eligibility["reason"], "eligible")
        self.assertEqual(eligibility["reputation"], RULES["MODERATOR_REPUTATION"])
        self.assertEqual(eligibility["submissions"], MIN_SUBMISSIONS)
        self.assertEqual(eligibility["declined_submissions"], 0)
        self.assertEqual(eligibility["max_declined_percent"], MAX_DECLINED_PERCENT)

    def test_exactly_the_decline_limit_blocks_reviewing(self):
        # 3/20 = 15%, which is not "less than 15%".
        rejected = MIN_SUBMISSIONS * MAX_DECLINED_PERCENT // 100
        user = make_user(reputation=RULES["MODERATOR_REPUTATION"])
        add_submissions(user, approved=MIN_SUBMISSIONS - rejected, rejected=rejected)
        self.assertFalse(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["reason"], "too_many_declined_submissions")

    def test_removed_submissions_count_as_declined(self):
        rejected = MIN_SUBMISSIONS * MAX_DECLINED_PERCENT // 100
        user = make_user(reputation=RULES["MODERATOR_REPUTATION"])
        add_submissions(
            user,
            approved=MIN_SUBMISSIONS - rejected,
            removed=rejected,
        )
        self.assertFalse(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["reason"], "too_many_declined_submissions")

    def test_decline_percentage_is_rounded_down(self):
        # 3/21 = 14.28%, rounded down to 14%, so this user is still eligible.
        rejected = MIN_SUBMISSIONS * MAX_DECLINED_PERCENT // 100
        user = make_user(reputation=RULES["MODERATOR_REPUTATION"])
        add_submissions(user, approved=MIN_SUBMISSIONS + 1 - rejected, rejected=rejected)
        self.assertTrue(user.can_moderate)
        self.assertEqual(user.reviewer_eligibility["declined_percent"], 14)
        self.assertEqual(user.reviewer_eligibility["reason"], "eligible")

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
        self.assertEqual(data["reviewer_eligibility"]["submissions_required"], MIN_SUBMISSIONS)
        self.assertEqual(
            data["reviewer_eligibility"]["max_declined_percent"], MAX_DECLINED_PERCENT
        )


class ReviewerStatusTests(APITestCase):
    def setUp(self):
        self.moderator = make_moderator()
        self.admin = make_user(role="admin")
        self.target = make_user(reputation=RULES["MODERATOR_REPUTATION"])
        add_submissions(self.target, approved=MIN_SUBMISSIONS)

    def set_status(self, user, disabled, target=None):
        self.client.force_authenticate(user)
        return self.client.patch(
            f"/api/v1/users/{(target or self.target).id}/reviewer-status",
            {"disabled": disabled},
        )

    def test_moderator_can_disable_and_reenable_reviewer(self):
        res = self.set_status(self.moderator, True)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertFalse(res.data["can_moderate"])
        self.assertEqual(res.data["reviewer_eligibility"]["reason"], "disabled")
        self.target.refresh_from_db()
        self.assertTrue(self.target.reviewer_disabled)

        res = self.set_status(self.moderator, False)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertTrue(res.data["can_moderate"])
        self.target.refresh_from_db()
        self.assertFalse(self.target.reviewer_disabled)

    def test_admin_can_change_reviewer_status(self):
        res = self.set_status(self.admin, True)
        self.assertEqual(res.status_code, 200, res.data)

    def test_regular_user_cannot_change_reviewer_status(self):
        res = self.set_status(make_user(), True)
        self.assertEqual(res.status_code, 403)
        self.target.refresh_from_db()
        self.assertFalse(self.target.reviewer_disabled)

    def test_anonymous_cannot_change_reviewer_status(self):
        res = self.client.patch(
            f"/api/v1/users/{self.target.id}/reviewer-status", {"disabled": True}
        )
        self.assertEqual(res.status_code, 401)
