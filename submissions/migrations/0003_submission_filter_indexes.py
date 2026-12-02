import django.contrib.gis.db.models.fields
import django.contrib.postgres.indexes
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("submissions", "0002_initial"),
    ]

    operations = [
        migrations.AlterField(
            model_name="submission",
            name="location",
            field=django.contrib.gis.db.models.fields.PointField(geography=True, srid=4326, spatial_index=False),
        ),
        migrations.AddIndex(
            model_name="submission",
            index=models.Index(fields=["bloom_start", "bloom_end"], name="submission_bloom_window_idx"),
        ),
        migrations.AddIndex(
            model_name="submission",
            index=models.Index(fields=["status"], name="submission_status_idx"),
        ),
        migrations.AddIndex(
            model_name="submission",
            index=django.contrib.postgres.indexes.GistIndex(fields=["location"], name="submission_location_idx"),
        ),
    ]
