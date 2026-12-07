from django.db import migrations, models


def delete_pending_submissions(apps, schema_editor):
    submission_model = apps.get_model("submissions", "Submission")
    submission_model.objects.using(schema_editor.connection.alias).filter(status="pending").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("submissions", "0004_merge_auto_accept_and_filter_indexes"),
    ]

    operations = [
        migrations.RunPython(delete_pending_submissions, migrations.RunPython.noop),
        migrations.RunSQL(
            "SET CONSTRAINTS ALL IMMEDIATE",
            reverse_sql=migrations.RunSQL.noop,
        ),
        migrations.RemoveIndex(
            model_name="submission",
            name="submission_pending_idx",
        ),
        migrations.RemoveConstraint(
            model_name="submission",
            name="submission_status_valid",
        ),
        migrations.AlterField(
            model_name="submission",
            name="status",
            field=models.CharField(
                choices=[
                    ("approved", "Approved"),
                    ("changes_requested", "Changes Requested"),
                    ("rejected", "Rejected"),
                    ("removed", "Removed"),
                ],
                default="approved",
                max_length=20,
            ),
        ),
        migrations.AddConstraint(
            model_name="submission",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("status__in", ["approved", "changes_requested", "rejected", "removed"])
                ),
                name="submission_status_valid",
            ),
        ),
    ]
