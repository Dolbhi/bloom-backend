from django.db import migrations, models


ACTIONS = [
    "submission_removed",
    "submission_restored",
    "plant_edit_approved",
    "plant_edit_changes_requested",
    "plant_edit_rejected",
    "report_dismissed",
    "reviewer_disabled",
    "reviewer_enabled",
]


class Migration(migrations.Migration):

    dependencies = [
        ("moderation", "0005_moderationlog"),
    ]

    operations = [
        migrations.AlterField(
            model_name="moderationlog",
            name="action",
            field=models.CharField(
                choices=[
                    ("submission_removed", "Submission Removed"),
                    ("submission_restored", "Submission Restored"),
                    ("plant_edit_approved", "Plant Edit Approved"),
                    ("plant_edit_changes_requested", "Plant Edit Changes Requested"),
                    ("plant_edit_rejected", "Plant Edit Rejected"),
                    ("report_dismissed", "Report Dismissed"),
                    ("reviewer_disabled", "Reviewer Disabled"),
                    ("reviewer_enabled", "Reviewer Enabled"),
                ],
                max_length=40,
            ),
        ),
        migrations.RemoveConstraint(
            model_name="moderationlog",
            name="moderation_log_action_valid",
        ),
        migrations.AddConstraint(
            model_name="moderationlog",
            constraint=models.CheckConstraint(
                condition=models.Q(("action__in", ACTIONS)),
                name="moderation_log_action_valid",
            ),
        ),
    ]
