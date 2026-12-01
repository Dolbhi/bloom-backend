from django.db import migrations, models


def mark_existing_users_verified(apps, schema_editor):
    """Accounts that existed before verification was introduced are trusted."""
    User = apps.get_model("users", "User")
    User.objects.update(is_email_verified=True)


def unmark_users(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("users", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="is_email_verified",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(mark_existing_users_verified, unmark_users),
    ]
