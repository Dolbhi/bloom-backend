import uuid

import django.db.models.deletion
from django.db import migrations, models


def copy_primary_photos(apps, schema_editor):
    Submission = apps.get_model("submissions", "Submission")
    SubmissionPhoto = apps.get_model("submissions", "SubmissionPhoto")
    for submission in Submission.objects.exclude(photo_key="").iterator():
        SubmissionPhoto.objects.get_or_create(
            submission=submission,
            photo_key=submission.photo_key,
            defaults={"id": uuid.uuid4(), "position": 0},
        )


class Migration(migrations.Migration):

    dependencies = [
        ("submissions", "0006_uuid_primary_keys"),
    ]

    operations = [
        migrations.CreateModel(
            name="SubmissionPhoto",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("photo_key", models.CharField(max_length=255)),
                ("position", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "submission",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="photos",
                        to="submissions.submission",
                    ),
                ),
            ],
            options={
                "ordering": ["position", "created_at"],
            },
        ),
        migrations.AddConstraint(
            model_name="submissionphoto",
            constraint=models.UniqueConstraint(
                fields=("submission", "photo_key"),
                name="submission_photo_unique_key_per_submission",
            ),
        ),
        migrations.AddIndex(
            model_name="submissionphoto",
            index=models.Index(fields=["submission", "position"], name="submission_photo_order_idx"),
        ),
        migrations.AddIndex(
            model_name="submissionphoto",
            index=models.Index(fields=["photo_key"], name="submission_photo_key_idx"),
        ),
        migrations.RunPython(copy_primary_photos, migrations.RunPython.noop),
    ]
