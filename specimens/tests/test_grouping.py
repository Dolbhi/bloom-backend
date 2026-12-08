import io

from django.core.management import CommandError, call_command
from django.test import TestCase

from core.params import point
from core.tests.factories import make_external_sighting, make_plant, make_submission
from specimens.grouping import haversine_m, regroup, specimen_for
from specimens.models import Specimen
from submissions.models import Submission

LAT, LNG = -37.88, 145.06
# Moving this far north is ~1.11 m per 0.00001 degree of latitude
M = 0.00001 / 1.11


def north(metres):
    return LAT + metres * M


class SpecimenForTests(TestCase):
    def setUp(self):
        self.plant = make_plant("Golden Wattle")

    def test_within_radius_joins_outside_creates(self):
        first, created = specimen_for(self.plant.id, point(LAT, LNG))
        self.assertTrue(created)
        same, created = specimen_for(self.plant.id, point(north(19), LNG))
        self.assertFalse(created)
        self.assertEqual(same, first)
        other, created = specimen_for(self.plant.id, point(north(21), LNG))
        self.assertTrue(created)
        self.assertNotEqual(other, first)

    def test_nearest_anchor_wins(self):
        a, _ = specimen_for(self.plant.id, point(LAT, LNG))
        b, _ = specimen_for(self.plant.id, point(north(30), LNG))
        found, _ = specimen_for(self.plant.id, point(north(18), LNG))   # 18 m from a, 12 m from b
        self.assertEqual(found, b)
        self.assertNotEqual(found, a)

    def test_anchors_do_not_move_so_chains_cannot_drift(self):
        # a, b, c, d each 15 m apart: only those within 20 m of a's anchor join a
        specimens = [specimen_for(self.plant.id, point(north(15 * i), LNG))[0] for i in range(4)]
        self.assertEqual(specimens[0], specimens[1])
        self.assertNotEqual(specimens[0], specimens[2])
        self.assertEqual(specimens[2], specimens[3])
        anchor = Specimen.objects.get(pk=specimens[0].pk)
        self.assertAlmostEqual(anchor.lat, LAT)

    def test_species_are_kept_apart(self):
        a, _ = specimen_for(self.plant.id, point(LAT, LNG))
        b, _ = specimen_for(make_plant("Jacaranda").id, point(LAT, LNG))
        self.assertNotEqual(a, b)

    def test_submissions_and_external_sightings_share_specimens(self):
        sub = make_submission(plant=self.plant, lat=LAT, lng=LNG)
        ext = make_external_sighting(plant=self.plant, lat=north(10), lng=LNG)
        self.assertEqual(sub.specimen_id, ext.specimen_id)

    def test_haversine_matches_postgis_closely(self):
        self.assertAlmostEqual(haversine_m(LAT, LNG, north(100), LNG), 100, delta=0.5)


class RegroupTests(TestCase):
    def setUp(self):
        self.plant = make_plant("Golden Wattle")

    def sub(self, metres, **extra):
        return make_submission(plant=self.plant, lat=north(metres), lng=LNG, **extra)

    def specimen_of(self, obj):
        obj.refresh_from_db()
        return obj.specimen_id

    def test_larger_radius_merges_smaller_splits(self):
        a, b = self.sub(0), self.sub(30)
        self.assertNotEqual(self.specimen_of(a), self.specimen_of(b))

        stats = regroup(radius=40)
        self.assertEqual(self.specimen_of(a), self.specimen_of(b))
        self.assertEqual(stats.specimens_deleted, 1)
        self.assertEqual(Specimen.objects.count(), 1)

        regroup(radius=20)
        self.assertNotEqual(self.specimen_of(a), self.specimen_of(b))
        self.assertEqual(Specimen.objects.count(), 2)

    def test_rerun_changes_nothing_and_keeps_ids(self):
        a, b = self.sub(0), self.sub(10)
        before = self.specimen_of(a)
        stats = regroup()
        self.assertEqual((stats.links_changed, stats.specimens_created, stats.specimens_deleted), (0, 0, 0))
        self.assertEqual(self.specimen_of(a), before)
        self.assertEqual(self.specimen_of(b), before)

    def test_dry_run_saves_nothing(self):
        a, b = self.sub(0), self.sub(30)
        stats = regroup(radius=40, dry_run=True)
        self.assertEqual(stats.links_changed, 1)
        self.assertNotEqual(self.specimen_of(a), self.specimen_of(b))

    def test_locked_specimens_keep_their_members(self):
        a, b = self.sub(0), self.sub(10)
        Specimen.objects.filter(pk=a.specimen_id).update(locked=True)
        regroup(radius=5)   # would split them if unlocked
        self.assertEqual(self.specimen_of(a), self.specimen_of(b))

    def test_pinned_submissions_keep_their_specimen(self):
        a = self.sub(0)
        far = self.sub(100)
        Submission.objects.filter(pk=far.pk).update(specimen_id=a.specimen_id, specimen_pinned=True)
        regroup()
        self.assertEqual(self.specimen_of(far), a.specimen_id)

    def test_external_sightings_are_regrouped_too(self):
        sub = self.sub(0)
        ext = make_external_sighting(plant=self.plant, lat=north(30), lng=LNG)
        self.assertNotEqual(sub.specimen_id, ext.specimen_id)
        regroup(radius=40)
        self.assertEqual(self.specimen_of(ext), self.specimen_of(sub))

    def test_community_submissions_provide_the_anchors(self):
        ext = make_external_sighting(plant=self.plant, lat=north(0), lng=LNG)
        sub = self.sub(15)
        self.assertEqual(sub.specimen_id, ext.specimen_id)   # joined the imported anchor at first
        regroup()
        specimen = Specimen.objects.get(pk=self.specimen_of(sub))
        self.assertAlmostEqual(specimen.lat, north(15))      # re-anchored on our own data
        self.assertEqual(self.specimen_of(ext), specimen.id)


class RegroupCommandTests(TestCase):
    def test_command_reports_and_validates(self):
        plant = make_plant("Golden Wattle", "Acacia pycnantha")
        make_submission(plant=plant)
        out = io.StringIO()
        call_command("regroup_specimens", "--dry-run", "--plant", "acacia pycnantha", stdout=out)
        self.assertIn("Dry run", out.getvalue())
        self.assertIn("1 plant(s)", out.getvalue())
        call_command("regroup_specimens", "--plant", str(plant.id), "--radius", "15", stdout=out)
        self.assertIn("radius 15 m", out.getvalue())
        with self.assertRaises(CommandError):
            call_command("regroup_specimens", "--radius", "0", stdout=io.StringIO())
        with self.assertRaises(CommandError):
            call_command("regroup_specimens", "--plant", "Nothing", stdout=io.StringIO())
