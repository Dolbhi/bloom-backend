import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("moderation", "0002_initial"),
        ("submissions", "0003_auto_accept_and_reports"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="review",
            name="review_decision_valid",
        ),
        migrations.AlterField(
            model_name="review",
            name="decision",
            field=models.CharField(
                choices=[
                    ("approve", "Approve"),
                    ("request_changes", "Request Changes"),
                    ("reject", "Reject"),
                    ("remove", "Remove"),
                ],
                max_length=20,
            ),
        ),
        migrations.AddConstraint(
            model_name="review",
            constraint=models.CheckConstraint(
                condition=models.Q(("decision__in", ["approve", "request_changes", "reject", "remove"])),
                name="review_decision_valid",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="review",
            name="review_one_per_revision",
        ),
        migrations.AddConstraint(
            model_name="review",
            constraint=models.UniqueConstraint(
                condition=models.Q(("submission__isnull", False)),
                fields=("submission", "submission_revision", "decision"),
                name="review_one_decision_per_revision",
            ),
        ),
        migrations.AddField(
            model_name="reputationevent",
            name="submission",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="reputation_events",
                to="submissions.submission",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="reputationevent",
            name="reputation_reason_valid",
        ),
        migrations.AlterField(
            model_name="reputationevent",
            name="reason",
            field=models.CharField(
                choices=[
                    ("submission_approved", "Submission Approved"),
                    ("submission_rejected", "Submission Rejected"),
                    ("submission_removed", "Submission Removed"),
                    ("edit_approved", "Edit Approved"),
                    ("edit_rejected", "Edit Rejected"),
                    ("review_completed", "Review Completed"),
                    ("admin_adjustment", "Admin Adjustment"),
                ],
                max_length=30,
            ),
        ),
        migrations.AddConstraint(
            model_name="reputationevent",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "reason__in",
                        [
                            "submission_approved",
                            "submission_rejected",
                            "submission_removed",
                            "edit_approved",
                            "edit_rejected",
                            "review_completed",
                            "admin_adjustment",
                        ],
                    )
                ),
                name="reputation_reason_valid",
            ),
        ),
    ]
