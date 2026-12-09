from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from core.tests.factories import make_moderator, make_plant, make_submission, make_user
from moderation.models import Review
from plants.models import Plant, PlantEdit
from submissions.models import SubmissionReport
from users.models import User


class UserModelTests(TestCase):
    def test_email_is_trimmed_and_lowercased(self):
        user = User.objects.create_user(email="  ALICE@Example.COM ", password="pw-not-used-1234")

        self.assertEqual(user.email, "alice@example.com")
        self.assertEqual(User.objects.get_by_natural_key("ALICE@example.com"), user)

    def test_submission_counts_only_include_decided_statuses(self):
        user = make_user()
        plant = make_plant()
        for status in ("approved", "rejected", "removed", "hidden", "changes_requested"):
            make_submission(user=user, plant=plant, status=status)

        self.assertEqual(user.submission_count, 3)
        self.assertEqual(user.declined_submission_count, 2)
        self.assertEqual(user.declined_submission_percent, 66)

    def test_declined_percent_is_zero_without_submissions(self):
        user = make_user()

        self.assertEqual(user.submission_count, 0)
        self.assertEqual(user.declined_submission_count, 0)
        self.assertEqual(user.declined_submission_percent, 0)

    def test_declined_percent_rounds_down(self):
        user = make_user()
        plant = make_plant()
        make_submission(user=user, plant=plant, status="approved")
        make_submission(user=user, plant=plant, status="approved")
        make_submission(user=user, plant=plant, status="removed")

        self.assertEqual(user.declined_submission_percent, 33)

    def test_public_name_falls_back_to_anonymous(self):
        user = make_user(display_name="")

        self.assertEqual(user.public_name, "Anonymous")

        user.display_name = "Jane"
        self.assertEqual(user.public_name, "Jane")


class PlantModelTests(TestCase):
    def test_blank_scientific_name_is_stored_as_null(self):
        plant = Plant.objects.create(common_name="Wattle", scientific_name="   ")

        self.assertIsNone(plant.scientific_name)

    def test_scientific_name_is_trimmed(self):
        plant = make_plant(scientific="  Acacia pycnantha  ")

        self.assertEqual(plant.scientific_name, "Acacia pycnantha")

    def test_approved_plant_is_visible_to_everyone(self):
        plant = make_plant()

        self.assertTrue(plant.visible_to(None))
        self.assertTrue(plant.visible_to(make_user()))

    def test_pending_plant_is_only_visible_to_creator_and_moderators(self):
        creator = make_user()
        plant = make_plant("Pending plant", status="pending", created_by=creator)

        self.assertFalse(plant.visible_to(None))
        self.assertFalse(plant.visible_to(make_user()))
        self.assertTrue(plant.visible_to(creator))
        self.assertTrue(plant.visible_to(make_moderator()))

    def test_hero_must_be_an_approved_sighting_of_the_same_plant(self):
        plant = make_plant("Golden Wattle")
        good = make_submission(plant=plant)

        plant.hero_submission = good
        plant.clean()

        other_plant = make_plant("Silver Wattle")
        other_sighting = make_submission(plant=other_plant)
        plant.hero_submission = other_sighting
        with self.assertRaises(ValidationError) as raised:
            plant.clean()
        self.assertIn("hero_submission", raised.exception.message_dict)

    def test_hero_cannot_be_a_non_approved_sighting(self):
        plant = make_plant("Golden Wattle")
        sighting = make_submission(plant=plant, status="removed")

        plant.hero_submission = sighting
        with self.assertRaises(ValidationError) as raised:
            plant.clean()
        self.assertIn("hero_submission", raised.exception.message_dict)


class SubmissionModelTests(TestCase):
    def test_lat_lng_expose_the_geographic_point(self):
        submission = make_submission(lat=-12.5, lng=130.8)

        self.assertEqual(submission.lat, -12.5)
        self.assertEqual(submission.lng, 130.8)

    def test_approved_sighting_on_approved_plant_is_public(self):
        submission = make_submission()

        self.assertTrue(submission.visible_to(None))
        self.assertTrue(submission.visible_to(make_user()))

    def test_non_public_sighting_is_only_visible_to_owner_and_moderators(self):
        owner = make_user()
        submission = make_submission(user=owner, status="removed")

        self.assertFalse(submission.visible_to(None))
        self.assertFalse(submission.visible_to(make_user()))
        self.assertTrue(submission.visible_to(owner))
        self.assertTrue(submission.visible_to(make_moderator()))

    def test_approved_sighting_hidden_with_its_pending_plant(self):
        owner = make_user()
        plant = make_plant("Pending plant", status="pending", created_by=owner)
        submission = make_submission(user=owner, plant=plant, status="approved")

        self.assertFalse(submission.visible_to(None))
        self.assertFalse(submission.visible_to(make_user()))
        self.assertTrue(submission.visible_to(owner))
        self.assertTrue(submission.visible_to(make_moderator()))


class SubmissionReportModelTests(TestCase):
    def test_a_user_can_have_only_one_open_report_per_sighting(self):
        submission = make_submission()
        reporter = make_user()
        SubmissionReport.objects.create(submission=submission, reporter=reporter, reason="First")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SubmissionReport.objects.create(submission=submission, reporter=reporter, reason="Second")

    def test_a_resolved_report_can_be_replaced_by_a_new_open_report(self):
        submission = make_submission()
        reporter = make_user()
        first = SubmissionReport.objects.create(
            submission=submission, reporter=reporter, reason="First"
        )
        first.status = SubmissionReport.Status.DISMISSED
        first.resolved_at = timezone.now()
        first.save(update_fields=["status", "resolved_at"])

        second = SubmissionReport.objects.create(
            submission=submission, reporter=reporter, reason="Second"
        )

        self.assertEqual(second.status, SubmissionReport.Status.OPEN)
        self.assertEqual(SubmissionReport.objects.filter(submission=submission).count(), 2)


class ReviewModelTests(TestCase):
    def setUp(self):
        self.reviewer = make_moderator()
        self.submission = make_submission()

    def test_request_changes_requires_a_comment(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Review.objects.create(
                    reviewer=self.reviewer,
                    submission=self.submission,
                    submission_revision=1,
                    decision="request_changes",
                    comment="",
                )

    def test_review_needs_exactly_one_target(self):
        plant_edit = PlantEdit.objects.create(
            plant=make_plant("Golden Wattle"),
            user=make_user(),
            proposed_changes={"description": "Updated"},
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Review.objects.create(reviewer=self.reviewer, decision="reject")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Review.objects.create(
                    reviewer=self.reviewer,
                    submission=self.submission,
                    submission_revision=1,
                    plant_edit=plant_edit,
                    decision="reject",
                )

    def test_only_one_decision_per_submission_revision(self):
        Review.objects.create(
            reviewer=self.reviewer,
            submission=self.submission,
            submission_revision=1,
            decision="reject",
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Review.objects.create(
                    reviewer=make_moderator(),
                    submission=self.submission,
                    submission_revision=1,
                    decision="reject",
                )

    def test_a_new_revision_can_be_reviewed_again(self):
        Review.objects.create(
            reviewer=self.reviewer,
            submission=self.submission,
            submission_revision=1,
            decision="reject",
        )
        review = Review.objects.create(
            reviewer=make_moderator(),
            submission=self.submission,
            submission_revision=2,
            decision="reject",
        )

        self.assertEqual(review.submission_revision, 2)
