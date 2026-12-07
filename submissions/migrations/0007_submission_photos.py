import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.utils import timezone


def backfill_submission_photos(apps, schema_editor):
    Submission = apps.get_model("submissions", "Submission")
    SubmissionPhoto = apps.get_model("submissions", "SubmissionPhoto")
    db = schema_editor.connection.alias
    photos = [
        SubmissionPhoto(
            submission_id=submission.pk,
            user_id=submission.user_id,
            photo_key=submission.photo_key,
            position=0,
            created_at=timezone.now(),
        )
        for submission in Submission.objects.using(db).exclude(photo_key="").iterator()
    ]
    SubmissionPhoto.objects.using(db).bulk_create(photos)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_uuid_primary_keys"),
        ("submissions", "0006_uuid_primary_keys"),
        ("users", "0004_uuid_primary_key"),
    ]

    operations = [
        migrations.CreateModel(
            name="SubmissionPhoto",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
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
                (
                    "user",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="submission_photos",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["position", "created_at"],
                "indexes": [
                    models.Index(
                        fields=["submission", "position"],
                        name="submission_photo_order_idx",
                    ),
                    models.Index(fields=["photo_key"], name="submission_photo_key_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("submission", "photo_key"),
                        name="submission_photo_unique_key",
                    ),
                ],
            },
        ),
        migrations.RunPython(backfill_submission_photos, migrations.RunPython.noop),
    ]
