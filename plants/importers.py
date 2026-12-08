"""
Import plants and sightings from external sources into our database.

Three steps, each a management command (run them in this order):

1. import_plants     iNaturalist: species most often seen flowering in a region
                     -> ALA name matching: accepted Australian name, family, common name
                     -> create or update Plant rows
2. import_austraits  AusTraits CSV -> Plant.growth_habit and Plant.flowering_months
3. import_sightings  iNaturalist: flowering, research-grade sightings with openly licensed photos
                     -> photo copied into our storage -> approved Submission by the import account

Every step is safe to re-run: rows are matched on their external IDs, so nothing is duplicated.
Fields people can edit in the app (common name, description) are never overwritten.
"""
from dataclasses import dataclass, field
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction

from core.choices import PlantStatus, SubmissionSource, SubmissionStatus
from core.images import ImageValidationError, validate_and_scrub
from core.params import point
from core.storage import get_storage
from submissions.models import MAX_WINDOW_DAYS, Submission

from .models import Plant
from .sources import ala, austraits, inaturalist
from .sources.http import SourceError

COMMON_NAME_MAX = Plant._meta.get_field("common_name").max_length
SCIENTIFIC_NAME_MAX = Plant._meta.get_field("scientific_name").max_length
FAMILY_MAX = Plant._meta.get_field("family").max_length

IMPORT_ACCOUNTS = {
    SubmissionSource.INATURALIST: ("import-inaturalist@bloom.local", "iNaturalist"),
}


@dataclass
class Stats:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    failed: int = 0
    notes: list = field(default_factory=list)

    def summary(self):
        return (f"created {self.created}, updated {self.updated}, unchanged {self.unchanged}, "
                f"skipped {self.skipped}, failed {self.failed}")


def _noop(_msg):
    pass


def get_import_account(source):
    """The account imported sightings belong to. It can't log in or review."""
    email, display_name = IMPORT_ACCOUNTS[source]
    User = get_user_model()
    user, created = User.objects.get_or_create(
        email=email,
        defaults={"display_name": display_name, "is_email_verified": True, "reviewer_disabled": True},
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=["password"])
    return user


def _capitalise(name):
    return name[:1].upper() + name[1:]


# --- 1. Plants ---------------------------------------------------------------

def _find_plant(taxon_id, match):
    return (
        Plant.objects.filter(inat_taxon_id=taxon_id).first()
        or Plant.objects.filter(ala_guid=match.guid).first()
        or Plant.objects.filter(scientific_name__iexact=match.scientific_name).first()
    )


def import_plants(client, region, limit=100, dry_run=False, log=_noop):
    stats = Stats()
    species = inaturalist.flowering_species(client, region, limit=limit)
    log(f"iNaturalist: {len(species)} flowering species in {region.name}")
    seen_guids = set()   # two iNaturalist taxa can map to one accepted Australian name

    for sp in species:
        try:
            match = ala.match_name(client, sp.name)
        except SourceError as exc:
            stats.failed += 1
            log(f"  ! {sp.name}: ALA name matching failed ({exc})")
            continue
        if match is None:
            stats.skipped += 1
            log(f"  - {sp.name}: no species-level match in ALA, skipped")
            continue
        if len(match.scientific_name) > SCIENTIFIC_NAME_MAX:
            stats.skipped += 1
            continue
        if match.guid in seen_guids:
            stats.unchanged += 1
            log(f"  = {sp.name}: same accepted name as an earlier species ({match.scientific_name})")
            continue
        seen_guids.add(match.guid)

        plant = _find_plant(sp.taxon_id, match)
        if plant is None:
            common = (match.common_name or _capitalise(sp.common_name) or match.scientific_name)[:COMMON_NAME_MAX]
            plant = Plant(
                common_name=common,
                scientific_name=match.scientific_name,
                family=match.family[:FAMILY_MAX],
                ala_guid=match.guid,
                inat_taxon_id=sp.taxon_id,
                status=PlantStatus.APPROVED,
            )
            stats.created += 1
            log(f"  + {plant.common_name} ({plant.scientific_name}), {sp.count} flowering sightings")
            if not dry_run:
                plant.save()
            continue

        # Existing plant: only fill gaps. Never change names people may have edited.
        changed = []
        if plant.inat_taxon_id is None and not Plant.objects.filter(inat_taxon_id=sp.taxon_id).exists():
            plant.inat_taxon_id = sp.taxon_id
            changed.append("inat_taxon_id")
        if plant.ala_guid is None and not Plant.objects.filter(ala_guid=match.guid).exists():
            plant.ala_guid = match.guid
            changed.append("ala_guid")
        if not plant.family and match.family:
            plant.family = match.family[:FAMILY_MAX]
            changed.append("family")
        if changed:
            stats.updated += 1
            log(f"  ~ {plant.common_name}: set {', '.join(changed)}")
            if not dry_run:
                plant.save(update_fields=[*changed, "updated_at"])
        else:
            stats.unchanged += 1
    return stats


# --- 2. AusTraits ------------------------------------------------------------

def apply_austraits(path, dry_run=False, log=_noop):
    """Fill growth_habit, flowering_months (and blank family) from the AusTraits CSV."""
    stats = Stats()
    plants = list(Plant.objects.exclude(scientific_name__isnull=True).exclude(scientific_name=""))
    traits = austraits.read_traits(path, [p.scientific_name for p in plants])
    log(f"AusTraits: found {len(traits)} of {len(plants)} plants")

    for plant in plants:
        found = traits.get(plant.scientific_name.lower())
        if found is None:
            stats.skipped += 1
            continue
        changed = []
        if found.growth_habit and plant.growth_habit != found.growth_habit:
            plant.growth_habit = found.growth_habit
            changed.append("growth_habit")
        if found.flowering_months and plant.flowering_months != found.flowering_months:
            plant.flowering_months = found.flowering_months
            changed.append("flowering_months")
        if not plant.family and found.family:
            plant.family = found.family[:FAMILY_MAX]
            changed.append("family")
        if changed:
            stats.updated += 1
            log(f"  ~ {plant.common_name}: {', '.join(f'{c}={getattr(plant, c)}' for c in changed)}")
            if not dry_run:
                plant.save(update_fields=[*changed, "updated_at"])
        else:
            stats.unchanged += 1
    return stats


# --- 3. Sightings ------------------------------------------------------------

def bloom_window(observed_on, window_days):
    """A sighting is one date; a submission needs a window. Centre one on the sighting."""
    half = max(0, min(window_days, MAX_WINDOW_DAYS // 2))
    return observed_on - timedelta(days=half), observed_on + timedelta(days=half)


def photo_key_for(user, sighting):
    return f"submissions/{user.id}/inaturalist/{sighting.observation_id}.jpg"


def import_sightings(client, region, plants=None, per_plant=20, window_days=14,
                     licenses=inaturalist.DEFAULT_PHOTO_LICENSES, dry_run=False, log=_noop):
    """Up to `per_plant` iNaturalist sightings for each plant that has an inat_taxon_id."""
    stats = Stats()
    source = SubmissionSource.INATURALIST
    user = get_import_account(source) if not dry_run else None
    storage = get_storage()
    if plants is None:
        plants = Plant.objects.filter(status=PlantStatus.APPROVED)
    plants = plants.filter(inat_taxon_id__isnull=False).order_by("common_name")

    existing = set(Submission.objects.filter(source=source).values_list("source_id", flat=True))

    for plant in plants:
        have = Submission.objects.filter(plant=plant, source=source).count()
        need = per_plant - have
        if need <= 0:
            stats.unchanged += 1
            continue
        try:
            sightings = inaturalist.flowering_sightings(
                client, plant.inat_taxon_id, region, licenses=licenses, limit=per_plant
            )
        except SourceError as exc:
            stats.failed += 1
            log(f"  ! {plant.common_name}: iNaturalist failed ({exc})")
            continue

        added = 0
        for s in sightings:
            if added >= need:
                break
            if str(s.observation_id) in existing:
                continue
            if dry_run:
                added += 1
                continue
            try:
                raw = client.get_bytes(s.photo_url, settings.PHOTO_MAX_BYTES)
                key = photo_key_for(user, s)
                photo = validate_and_scrub(raw, key)   # re-encodes, drops metadata
            except (SourceError, ImageValidationError) as exc:
                stats.failed += 1
                log(f"  ! observation {s.observation_id}: photo failed ({exc})")
                continue
            start, end = bloom_window(s.observed_on, window_days)
            with transaction.atomic():
                storage.write(key, photo, "image/jpeg")
                Submission.objects.create(
                    user=user,
                    plant=plant,
                    location=point(s.lat, s.lng),
                    bloom_start=start,
                    bloom_end=end,
                    description=f"Seen flowering on {s.observed_on.day} {s.observed_on:%B %Y}. "
                                "Imported from iNaturalist.",
                    photo_key=key,
                    status=SubmissionStatus.APPROVED,
                    source=source,
                    source_id=str(s.observation_id),
                    source_url=s.url[:255],
                    photo_license=s.photo_license,
                    photo_attribution=s.photo_attribution[:255],
                )
            existing.add(str(s.observation_id))
            added += 1
        stats.created += added
        if not sightings:
            stats.skipped += 1
            log(f"  - {plant.common_name}: no usable sightings in {region.name}")
        else:
            log(f"  + {plant.common_name}: {added} new sighting(s)")
    return stats
