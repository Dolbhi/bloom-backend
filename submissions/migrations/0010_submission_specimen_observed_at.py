import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Step 1 of 3: add the specimen link and observation time (filled in by 0011)."""

    dependencies = [
        ("specimens", "0001_initial"),
        ("submissions", "0009_submission_source"),
    ]

    operations = [
        migrations.AddField(
            model_name="submission",
            name="observed_at",
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name="submission",
            name="specimen",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name="submissions", to="specimens.specimen",
            ),
        ),
        migrations.AddField(
            model_name="submission",
            name="specimen_pinned",
            field=models.BooleanField(default=False),
        ),
        migrations.AddIndex(
            model_name="submission",
            index=models.Index(fields=["specimen", "-observed_at"], name="submission_specimen_idx"),
        ),
    ]
