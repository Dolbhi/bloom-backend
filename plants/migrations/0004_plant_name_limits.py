from django.db import migrations, models
from django.db.models.functions import Length


def validate_existing_names(apps, schema_editor):
    Plant = apps.get_model("plants", "Plant")
    if Plant.objects.annotate(name_length=Length("common_name")).filter(name_length__gt=80).exists():
        raise RuntimeError("Plant.common_name values longer than 80 characters must be corrected before migration.")
    if Plant.objects.annotate(name_length=Length("scientific_name")).filter(name_length__gt=120).exists():
        raise RuntimeError(
            "Plant.scientific_name values longer than 120 characters must be corrected before migration."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("plants", "0003_uuid_primary_keys"),
    ]

    operations = [
        migrations.RunPython(validate_existing_names, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="plant",
            name="common_name",
            field=models.CharField(max_length=80),
        ),
        migrations.AlterField(
            model_name="plant",
            name="scientific_name",
            field=models.CharField(blank=True, max_length=120, null=True),
        ),
    ]
