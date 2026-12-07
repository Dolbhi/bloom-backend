from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("plants", "0004_plant_name_limits"),
    ]

    operations = [
        migrations.AddField(
            model_name="plant",
            name="gdd_base_temp_c",
            field=models.FloatField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="plant",
            name="gdd_threshold",
            field=models.FloatField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="plant",
            name="bloom_duration_days",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="plant",
            name="chill_units_required",
            field=models.FloatField(blank=True, null=True),
        ),
    ]
