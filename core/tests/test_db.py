from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings

from core.db import lock_down_tables, unlocked_tables


class RowLevelSecurityTests(TestCase):
    def rls_on(self, table):
        with connection.cursor() as cur:
            cur.execute("SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", [table])
            return cur.fetchone()[0]

    def test_migrate_switches_rls_on_for_our_tables(self):
        # The test database was built by migrate, so post_migrate has already run
        for table in ("users_user", "plants_plant", "submissions_submission", "moderation_review", "django_migrations"):
            self.assertTrue(self.rls_on(table), table)
        self.assertEqual(unlocked_tables(), [])

    def test_extension_tables_are_left_alone(self):
        # PostGIS owns spatial_ref_sys; altering it would fail on Supabase
        self.assertFalse(self.rls_on("spatial_ref_sys"))

    def test_lock_down_is_idempotent_and_catches_new_tables(self):
        with connection.cursor() as cur:
            cur.execute("CREATE TABLE rls_probe (id int)")
        self.assertEqual(lock_down_tables(), ["rls_probe"])
        self.assertEqual(lock_down_tables(), [])
        self.assertTrue(self.rls_on("rls_probe"))


class CheckDbCommandTests(TestCase):
    def test_reports_healthy_local_database(self):
        out = StringIO()
        call_command("check_db", stdout=out)
        text = out.getvalue()
        self.assertIn("PostGIS", text)
        self.assertIn("RLS", text)
        self.assertIn("Database looks good", text)
        self.assertNotIn("bloom:bloom", text)   # never print the password


class SeedDemoCommandTests(TestCase):
    @override_settings(DEBUG=True, DATABASE_TARGET="local")
    def test_writes_demo_photos_to_configured_storage(self):
        class FakeStorage:
            def __init__(self):
                self.writes = []

            def write(self, key, data, content_type=None):
                self.writes.append((key, data, content_type))

        storage = FakeStorage()
        out = StringIO()
        with patch("core.management.commands.seed_demo.get_storage", return_value=storage):
            call_command("seed_demo", password="test-password", stdout=out)

        self.assertEqual(len(storage.writes), 32)   # 8 plants x 3 sightings + 1 nearby second sighting each
        self.assertTrue(all(content_type == "image/png" for _, _, content_type in storage.writes))

    @override_settings(DEBUG=True, DATABASE_TARGET="local")
    def test_seed_demo_resets_and_verifies_demo_account_passwords_on_rerun(self):
        class FakeStorage:
            def write(self, key, data, content_type=None):
                pass

        out = StringIO()
        with patch("core.management.commands.seed_demo.get_storage", return_value=FakeStorage()):
            call_command("seed_demo", password="seed-password-one", stdout=out)

        User = get_user_model()
        moderator = User.objects.get(email="demo-moderator@bloom.local")
        contributor = User.objects.get(email="demo-user@bloom.local")
        self.assertTrue(moderator.check_password("seed-password-one"))
        self.assertTrue(contributor.check_password("seed-password-one"))

        moderator.set_password("reset-password")
        moderator.save(update_fields=["password"])
        moderator.is_email_verified = False
        moderator.save(update_fields=["is_email_verified"])

        with patch("core.management.commands.seed_demo.get_storage", return_value=FakeStorage()):
            call_command("seed_demo", password="seed-password-two", stdout=out)

        moderator.refresh_from_db()
        contributor.refresh_from_db()
        self.assertTrue(moderator.check_password("seed-password-two"))
        self.assertFalse(moderator.check_password("reset-password"))
        self.assertTrue(contributor.check_password("seed-password-two"))
        self.assertTrue(moderator.is_email_verified)
        self.assertTrue(contributor.is_email_verified)
