"""Tests for the external data importers. No network: a fake client returns canned API responses."""
import gzip
import io
import os
import tempfile
from datetime import date
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from core.choices import ExternalSource
from core.storage import get_storage
from core.tests.factories import (
    TempMediaMixin,
    make_external_sighting,
    make_image_bytes,
    make_plant,
    make_submission,
)
from plants import importers
from plants.models import Plant
from plants.sources import ala, austraits, inaturalist
from plants.sources.http import Client, SourceError
from plants.sources.regions import get_region
from specimens.models import ExternalSighting
from submissions.models import Submission

MELB = get_region("melbourne")
INAT = inaturalist.BASE


# --- canned API data -----------------------------------------------------------

def species_row(taxon_id, name, common="", rank="species", count=10):
    return {"count": count, "taxon": {"id": taxon_id, "name": name, "rank": rank, "preferred_common_name": common}}


def ala_hit(name, guid, family="Fabaceae", common="", rank="species", kingdom="Plantae"):
    return {"success": True, "scientificName": name, "taxonConceptID": guid, "family": family,
            "vernacularName": common, "rank": rank, "kingdom": kingdom, "matchType": "exactMatch"}


def observation(obs_id, lat=-37.8, lng=145.0, observed="2025-09-14", license="cc-by", **extra):
    obs = {
        "id": obs_id,
        "uri": f"https://www.inaturalist.org/observations/{obs_id}",
        "observed_on": observed,
        "geojson": {"type": "Point", "coordinates": [lng, lat]},
        "obscured": False,
        "geoprivacy": None,
        "taxon_geoprivacy": None,
        "photos": [{
            "id": obs_id * 10,
            "license_code": license,
            "url": f"https://inaturalist-open-data.s3.amazonaws.com/photos/{obs_id * 10}/square.jpeg",
            "attribution": f"(c) Observer {obs_id}, some rights reserved (CC BY)",
        }],
    }
    obs.update(extra)
    return obs


class FakeClient:
    """Stands in for plants.sources.http.Client."""

    def __init__(self, species=(), ala_matches=None, observations=None, photo=None, bad_photos=()):
        self.species = list(species)
        self.ala_matches = ala_matches or {}
        self.observations = observations or {}   # taxon_id -> list of observation dicts
        self.photo = photo if photo is not None else make_image_bytes("JPEG", size=(64, 48))
        self.bad_photos = set(bad_photos)
        self.calls = []

    def get_json(self, url, params=None):
        params = params or {}
        self.calls.append((url, params))
        if url == f"{INAT}/observations/species_counts":
            return {"results": self.species}
        if url == ala.NAME_MATCH_URL:
            return self.ala_matches.get(params["q"], {"success": False})
        if url == f"{INAT}/observations":
            rows = self.observations.get(params["taxon_id"], [])
            return {"total_results": len(rows), "per_page": params["per_page"], "page": 1, "results": rows}
        raise AssertionError(f"unexpected URL {url}")

    def get_bytes(self, url, max_bytes):
        self.calls.append((url, {}))
        if any(str(bad) in url for bad in self.bad_photos):
            raise SourceError("HTTP 404")
        return self.photo


# --- source parsing --------------------------------------------------------------

class AusTraitsParsingTests(SimpleTestCase):
    def test_months_from_code(self):
        self.assertEqual(austraits.months_from("nnnnnnyyyyyn"), [7, 8, 9, 10, 11])
        self.assertEqual(austraits.months_from("YNNNNNNNNNNY"), [1, 12])

    def test_months_fall_back_to_counts_when_no_majority(self):
        self.assertEqual(austraits.months_from("nnnnnnnnnnnn", "Sep (1); Oct (1); Mar (1)"), [3, 9, 10])
        self.assertIsNone(austraits.months_from("", ""))
        self.assertIsNone(austraits.months_from("bad"))

    def test_growth_habit_mapping(self):
        self.assertEqual(austraits.growth_habit_from("shrub"), "shrub")
        self.assertEqual(austraits.growth_habit_from("mallee"), "tree")
        self.assertEqual(austraits.growth_habit_from("tussock"), "grass")
        self.assertEqual(austraits.growth_habit_from("climber_woody"), "climber")
        self.assertEqual(austraits.growth_habit_from("unknown_form herb"), "herb")   # tie: first known
        self.assertIsNone(austraits.growth_habit_from(""))


def write_austraits_csv(rows, gz=True):
    header = ["taxon_name", "trait_name", "value_mode", "value_count", "family"]
    lines = [",".join(header)] + [",".join(f'"{v}"' for v in row) for row in rows]
    data = ("\n".join(lines) + "\n").encode()
    fd, path = tempfile.mkstemp(suffix=".csv.gz" if gz else ".csv")
    with os.fdopen(fd, "wb") as f:
        f.write(gzip.compress(data) if gz else data)
    return path


AUSTRAITS_ROWS = [
    ("Acacia pycnantha", "plant_growth_form", "tree", "shrub (10); tree (11)", "Fabaceae"),
    ("Acacia pycnantha", "flowering_time", "nnnnnnyyyyyn", "Jul (2); Aug (3)", "Fabaceae"),
    ("Acacia pycnantha", "leaf_length", "", "", "Fabaceae"),
    ("Callistemon citrinus", "plant_growth_form", "shrub", "shrub (10)", "Myrtaceae"),
    ("Not in our database", "plant_growth_form", "herb", "herb (1)", "Poaceae"),
]


class AusTraitsReadTests(SimpleTestCase):
    def test_reads_only_wanted_taxa_gz_and_plain(self):
        for gz in (True, False):
            path = write_austraits_csv(AUSTRAITS_ROWS, gz=gz)
            self.addCleanup(os.unlink, path)
            traits = austraits.read_traits(path, ["Acacia pycnantha", "callistemon citrinus"])
            self.assertEqual(set(traits), {"acacia pycnantha", "callistemon citrinus"})
            self.assertEqual(traits["acacia pycnantha"].growth_habit, "tree")
            self.assertEqual(traits["acacia pycnantha"].flowering_months, [7, 8, 9, 10, 11])
            self.assertEqual(traits["callistemon citrinus"].family, "Myrtaceae")
            self.assertIsNone(traits["callistemon citrinus"].flowering_months)


class INaturalistParsingTests(SimpleTestCase):
    licenses = inaturalist.DEFAULT_PHOTO_LICENSES

    def test_parses_coordinates_lng_first_and_larger_photo(self):
        s = inaturalist.parse_sighting(observation(5, lat=-37.9, lng=145.1), self.licenses)
        self.assertEqual((s.lat, s.lng), (-37.9, 145.1))
        self.assertEqual(s.observed_on, date(2025, 9, 14))
        self.assertTrue(s.photo_url.endswith("/50/large.jpeg"))
        self.assertEqual(s.photo_license, "cc-by")
        self.assertIn("Observer 5", s.photo_attribution)

    def test_skips_unusable_observations(self):
        self.assertIsNone(inaturalist.parse_sighting(observation(1, obscured=True), self.licenses))
        self.assertIsNone(inaturalist.parse_sighting(observation(1, geoprivacy="obscured"), self.licenses))
        self.assertIsNone(inaturalist.parse_sighting(observation(1, taxon_geoprivacy="private"), self.licenses))
        self.assertIsNone(inaturalist.parse_sighting(observation(1, license="cc-by-nc"), self.licenses))
        self.assertIsNone(inaturalist.parse_sighting(observation(1, observed_on=None), self.licenses))
        self.assertIsNone(inaturalist.parse_sighting(observation(1, geojson=None), self.licenses))

    def test_flowering_species_drops_non_species(self):
        client = FakeClient(species=[species_row(1, "Acacia", rank="genus"),
                                     species_row(2, "Acacia pycnantha", "golden wattle"),
                                     species_row(3, "Acacia x", rank="hybrid")])
        result = inaturalist.flowering_species(client, MELB, limit=10)
        self.assertEqual([s.taxon_id for s in result], [2])
        params = client.calls[0][1]
        self.assertEqual((params["term_id"], params["term_value_id"]), (12, 13))
        self.assertEqual(params["quality_grade"], "research")

    def test_flowering_sightings_filters_region_and_caps(self):
        rows = [observation(1), observation(2, lat=-33.9, lng=151.2), observation(3), observation(4)]
        client = FakeClient(observations={99: rows})
        result = inaturalist.flowering_sightings(client, 99, MELB, limit=2)
        self.assertEqual([s.observation_id for s in result], [1, 3])   # Sydney one dropped


class ALAParsingTests(SimpleTestCase):
    def test_only_species_level_plants(self):
        client = FakeClient(ala_matches={
            "Good": ala_hit("Acacia pycnantha", "guid-1", common="Golden Wattle"),
            "Genus": ala_hit("Acacia", "guid-2", rank="genus"),
            "Bird": ala_hit("Corvus coronoides", "guid-3", kingdom="Animalia"),
        })
        self.assertEqual(ala.match_name(client, "Good").scientific_name, "Acacia pycnantha")
        self.assertIsNone(ala.match_name(client, "Genus"))
        self.assertIsNone(ala.match_name(client, "Bird"))
        self.assertIsNone(ala.match_name(client, "Unknown"))


class HttpClientTests(SimpleTestCase):
    def response(self, status, body=b"{}", headers=None):
        resp = mock.Mock(status_code=status, headers=headers or {}, url="https://x.test/a")
        resp.json.return_value = {"ok": True}
        resp.iter_content.return_value = [body]
        return resp

    def test_retries_on_429_then_succeeds(self):
        session = mock.Mock(headers={})
        session.get.side_effect = [self.response(429, headers={"Retry-After": "1"}), self.response(200)]
        sleeps = []
        client = Client(min_interval=0, session=session, sleep=sleeps.append)
        self.assertEqual(client.get_json("https://x.test/a"), {"ok": True})
        self.assertEqual(session.get.call_count, 2)
        self.assertIn(1, sleeps)

    def test_client_error_is_not_retried(self):
        session = mock.Mock(headers={})
        session.get.return_value = self.response(404)
        client = Client(min_interval=0, session=session, sleep=lambda s: None)
        with self.assertRaises(SourceError):
            client.get_json("https://x.test/a")
        self.assertEqual(session.get.call_count, 1)

    def test_get_bytes_enforces_size_limit(self):
        session = mock.Mock(headers={})
        session.get.return_value = self.response(200, body=b"x" * 100)
        client = Client(min_interval=0, session=session, sleep=lambda s: None)
        with self.assertRaises(SourceError):
            client.get_bytes("https://x.test/a", max_bytes=50)

    def test_sets_user_agent(self):
        session = mock.Mock(headers={})
        Client(session=session)
        self.assertIn("BloomApp", session.headers["User-Agent"])


# --- 1. import_plants ------------------------------------------------------------

def plant_client():
    return FakeClient(
        species=[
            species_row(101, "Acacia pycnantha", "golden wattle", count=50),
            species_row(102, "Daviesia leptophylla", "narrow-leaf bitter-pea", count=40),
            species_row(103, "Eucalyptus ficifolia", "", count=30),      # synonym of an accepted name
            species_row(104, "Corymbia ficifolia", "red flowering gum", count=20),
            species_row(105, "Mysteria unknownii", "", count=10),
        ],
        ala_matches={
            "Acacia pycnantha": ala_hit("Acacia pycnantha", "apc-1", common="Golden Wattle"),
            "Daviesia leptophylla": ala_hit("Daviesia leptophylla", "apc-2"),   # no ALA common name
            "Eucalyptus ficifolia": ala_hit("Corymbia ficifolia", "apc-3", "Myrtaceae", "Red-flowering Gum"),
            "Corymbia ficifolia": ala_hit("Corymbia ficifolia", "apc-3", "Myrtaceae", "Red-flowering Gum"),
        },
    )


class ImportPlantsTests(TestCase):
    def test_creates_plants_with_accepted_names(self):
        stats = importers.import_plants(plant_client(), MELB, limit=10)

        self.assertEqual((stats.created, stats.skipped, stats.unchanged), (3, 1, 1))
        wattle = Plant.objects.get(scientific_name="Acacia pycnantha")
        self.assertEqual((wattle.common_name, wattle.family, wattle.ala_guid, wattle.inat_taxon_id),
                         ("Golden Wattle", "Fabaceae", "apc-1", 101))
        self.assertEqual(wattle.status, "approved")
        # Falls back to the iNaturalist common name, capitalised
        self.assertEqual(Plant.objects.get(ala_guid="apc-2").common_name, "Narrow-leaf bitter-pea")
        # The synonym came first, so it supplies the taxon id; the accepted name isn't duplicated
        self.assertEqual(Plant.objects.get(ala_guid="apc-3").inat_taxon_id, 103)

    def test_rerun_changes_nothing(self):
        importers.import_plants(plant_client(), MELB)
        stats = importers.import_plants(plant_client(), MELB)
        self.assertEqual((stats.created, stats.updated), (0, 0))
        self.assertEqual(Plant.objects.count(), 3)

    def test_existing_plant_keeps_edited_names_and_gets_ids(self):
        mine = make_plant("Our Wattle", "acacia pycnantha", description="Edited by a moderator")
        stats = importers.import_plants(plant_client(), MELB)
        mine.refresh_from_db()
        self.assertEqual(stats.updated, 1)
        self.assertEqual((mine.common_name, mine.description), ("Our Wattle", "Edited by a moderator"))
        self.assertEqual((mine.ala_guid, mine.inat_taxon_id, mine.family), ("apc-1", 101, "Fabaceae"))

    def test_dry_run_saves_nothing(self):
        stats = importers.import_plants(plant_client(), MELB, dry_run=True)
        self.assertEqual(stats.created, 3)
        self.assertFalse(Plant.objects.exists())


# --- 2. import_austraits ---------------------------------------------------------

class ApplyAusTraitsTests(TestCase):
    def setUp(self):
        self.path = write_austraits_csv(AUSTRAITS_ROWS)
        self.addCleanup(os.unlink, self.path)

    def test_fills_traits(self):
        wattle = make_plant("Golden Wattle", "Acacia pycnantha")
        bottlebrush = make_plant("Bottlebrush", "Callistemon citrinus", family="Kept")
        make_plant("No traits", "Banksia marginata")

        stats = importers.apply_austraits(self.path)

        wattle.refresh_from_db()
        bottlebrush.refresh_from_db()
        self.assertEqual((stats.updated, stats.skipped), (2, 1))
        self.assertEqual((wattle.growth_habit, wattle.flowering_months, wattle.family),
                         ("tree", [7, 8, 9, 10, 11], "Fabaceae"))
        self.assertEqual((bottlebrush.growth_habit, bottlebrush.flowering_months, bottlebrush.family),
                         ("shrub", [], "Kept"))
        self.assertEqual(importers.apply_austraits(self.path).updated, 0)   # re-run: nothing to do

    def test_command_with_local_file(self):
        make_plant("Golden Wattle", "Acacia pycnantha")
        out = io.StringIO()
        call_command("import_austraits", "--file", self.path, stdout=out)
        self.assertIn("updated 1", out.getvalue())
        self.assertIn("Falster", out.getvalue())   # citation reminder
        with self.assertRaises(CommandError):
            call_command("import_austraits", "--file", "/no/such/file.csv", stdout=io.StringIO())


# --- 3. import_sightings ---------------------------------------------------------

class ImportSightingsTests(TempMediaMixin, TestCase):
    def setUp(self):
        self.wattle = make_plant("Golden Wattle", "Acacia pycnantha", inat_taxon_id=101)
        self.no_taxon = make_plant("Unlinked", "Banksia marginata")
        self.client = FakeClient(observations={101: [observation(1), observation(2, license="cc0"), observation(3)]})

    def test_creates_external_sightings_with_photo_credit_and_specimen(self):
        stats = importers.import_sightings(self.client, MELB, per_plant=10, window_days=14)

        self.assertEqual(stats.created, 3)
        sighting = ExternalSighting.objects.get(source_id="1")
        self.assertEqual(sighting.plant, self.wattle)
        self.assertEqual(sighting.source, ExternalSource.INATURALIST)
        self.assertEqual((sighting.bloom_start, sighting.bloom_end), (date(2025, 8, 31), date(2025, 9, 28)))
        self.assertEqual(timezone.localtime(sighting.observed_at).date(), date(2025, 9, 14))
        self.assertAlmostEqual(sighting.lat, -37.8)
        self.assertAlmostEqual(sighting.lng, 145.0)
        self.assertEqual(sighting.photo_credit, {
            "attribution": "(c) Observer 1, some rights reserved (CC BY)",
            "license": "cc-by",
            "source": "inaturalist",
            "source_url": "https://www.inaturalist.org/observations/1",
        })
        self.assertTrue(get_storage().exists(sighting.photo_key))
        self.assertTrue(sighting.photo_key.startswith("external/inaturalist/"))
        self.assertIsNotNone(sighting.specimen_id)
        self.assertEqual(sighting.specimen.plant, self.wattle)
        # Imported data stays out of the user submission log
        self.assertFalse(Submission.objects.exists())
        self.assertFalse(ExternalSighting.objects.filter(plant=self.no_taxon).exists())

    def test_rerun_and_per_plant_cap(self):
        importers.import_sightings(self.client, MELB, per_plant=2)
        self.assertEqual(ExternalSighting.objects.count(), 2)
        stats = importers.import_sightings(self.client, MELB, per_plant=2)
        self.assertEqual((stats.created, stats.unchanged), (0, 1))
        importers.import_sightings(self.client, MELB, per_plant=5)
        self.assertEqual(sorted(ExternalSighting.objects.values_list("source_id", flat=True)), ["1", "2", "3"])

    def test_photo_failure_skips_only_that_sighting(self):
        client = FakeClient(observations=self.client.observations, bad_photos=[20])   # photo id of obs 2
        stats = importers.import_sightings(client, MELB)
        self.assertEqual((stats.created, stats.failed), (2, 1))

    def test_dry_run_saves_nothing(self):
        stats = importers.import_sightings(self.client, MELB, dry_run=True)
        self.assertEqual(stats.created, 3)
        self.assertFalse(ExternalSighting.objects.exists())

    def test_bloom_window_is_clamped(self):
        start, end = importers.bloom_window(date(2025, 9, 14), 1000)
        self.assertLessEqual((end - start).days, 366)

    @override_settings(DATABASE_TARGET="supabase", PHOTO_STORAGE="local")
    def test_command_refuses_supabase_with_local_photos(self):
        with self.assertRaisesMessage(CommandError, "PHOTO_STORAGE=local"):
            call_command("import_sightings", stdout=io.StringIO())

    def test_command_validates_arguments(self):
        with self.assertRaises(CommandError):
            call_command("import_sightings", "--licenses", "cc-by,all-rights-reserved", stdout=io.StringIO())
        with self.assertRaises(CommandError):
            call_command("import_sightings", "--plant", "Nonexistent plant", stdout=io.StringIO())

    def test_command_runs_with_fake_client(self):
        out = io.StringIO()
        with mock.patch("plants.management.commands.import_sightings.make_client", return_value=self.client):
            call_command("import_sightings", "--plant", "Acacia pycnantha", "--per-plant", "1", stdout=out)
        self.assertIn("created 1", out.getvalue())


# --- API ------------------------------------------------------------------------

class ImportedDataApiTests(APITestCase):
    def test_plant_detail_and_list_show_traits_and_imported_hero_credit(self):
        plant = make_plant("Golden Wattle", "Acacia pycnantha", family="Fabaceae", growth_habit="tree",
                           flowering_months=[10, 7, 8])
        make_external_sighting(plant=plant, photo_attribution="(c) Someone")

        detail = self.client.get(f"/api/v1/plants/{plant.id}").data
        self.assertEqual(detail["family"], "Fabaceae")
        self.assertEqual(detail["growth_habit"], "tree")
        self.assertEqual(detail["flowering_months"], ["07", "08", "10"])
        # No community photo yet: the hero falls back to the imported photo, with its credit
        self.assertIn("external/inaturalist/", detail["hero_photo_url"])
        self.assertEqual(detail["hero_photo_credit"]["attribution"], "(c) Someone")
        # Imported sightings are not user submissions
        self.assertEqual(detail["submission_count"], 0)
        self.assertEqual(detail["submissions"]["results"], [])
        # ...but they still feed the prediction
        self.assertEqual(detail["prediction"]["based_on"], 1)

        listed = self.client.get("/api/v1/plants").data["results"][0]
        self.assertEqual(listed["flowering_months"], ["07", "08", "10"])

    def test_community_photo_wins_over_imported_hero(self):
        plant = make_plant()
        make_external_sighting(plant=plant)
        make_submission(plant=plant, photo_key="submissions/0/own.jpg")
        detail = self.client.get(f"/api/v1/plants/{plant.id}").data
        self.assertIn("submissions/0/own.jpg", detail["hero_photo_url"])
        self.assertIsNone(detail["hero_photo_credit"])

    def test_submission_shapes_have_no_photo_credit(self):
        sub = make_submission()
        res = self.client.get(f"/api/v1/submissions/{sub.id}")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertNotIn("photo_credit", res.data)
        self.assertIsNone(self.client.get(f"/api/v1/plants/{sub.plant_id}").data["hero_photo_credit"])
