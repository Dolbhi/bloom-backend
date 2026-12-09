import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    """Step 3 of 3: imported sightings now live in specimens.ExternalSighting, so drop their columns."""

    dependencies = [
        ("submissions", "0011_split_submissions_into_specimens"),
    ]

    operations = [
        migrations.RemoveConstraint(model_name="submission", name="submission_source_id_uq"),
        migrations.RemoveConstraint(model_name="submission", name="submission_source_valid"),
        migrations.RemoveField(model_name="submission", name="photo_attribution"),
        migrations.RemoveField(model_name="submission", name="photo_license"),
        migrations.RemoveField(model_name="submission", name="source"),
        migrations.RemoveField(model_name="submission", name="source_id"),
        migrations.RemoveField(model_name="submission", name="source_url"),
        migrations.AlterField(
            model_name="submission",
            name="observed_at",
            field=models.DateTimeField(default=django.utils.timezone.now),
        ),
    ]
