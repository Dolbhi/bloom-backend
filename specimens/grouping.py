"""
Group observations of the same species into specimens (physical plants).

Rule: an observation joins the nearest specimen of the same species whose anchor point is
within ``SPECIMEN_RADIUS_M``. If there is none, it starts a new specimen anchored at its own
location. Anchors never move, so a chain of observations a-b-c-d each 15 m apart cannot pull
d into a's specimen: every member is within the radius of the anchor itself.

Two places use the rule:

* ``specimen_for``: when one submission or external sighting is saved (uses PostGIS).
* ``regroup``: rebuilds every group from the logs, e.g. after changing the radius. The logs
  (submissions, external sightings) are never changed apart from their specimen link.
"""
import math
from dataclasses import dataclass, field

from django.conf import settings
from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.measure import D
from django.db import connection, transaction
from django.db.models import Q

from core.choices import PlantStatus

from .models import ExternalSighting, Specimen

# First key of the two-key Postgres advisory lock, so ours can't clash with other locks.
_LOCK_NAMESPACE = 7311
EARTH_RADIUS_M = 6_371_008.8


def radius_m():
    return float(settings.BLOOM["SPECIMEN_RADIUS_M"])


def lock_plant(plant_id):
    """Serialise grouping per species until the transaction ends.

    Without it, two people submitting the same new plant at the same moment could each
    create a specimen for it.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", [_LOCK_NAMESPACE, str(plant_id)])


def nearest_specimen(plant_id, location, radius=None):
    radius = radius_m() if radius is None else radius
    return (
        Specimen.objects.filter(plant_id=plant_id, location__dwithin=(location, D(m=radius)))
        .annotate(distance=Distance("location", location))
        .order_by("distance", "created_at")
        .first()
    )


@transaction.atomic
def specimen_for(plant_id, location, radius=None):
    """The specimen an observation at `location` belongs to. Returns (specimen, created).

    Call it inside the transaction that saves the observation, so the lock is held until the
    observation exists (see ``prune_if_empty``).
    """
    lock_plant(plant_id)
    found = nearest_specimen(plant_id, location, radius)
    if found is not None:
        return found, False
    return Specimen.objects.create(plant_id=plant_id, location=location), True


def find_named_specimen(name, location, radius=None):
    """Nearest specimen of an approved plant called `name` (common or scientific), or None.

    Used when a user types a plant name instead of picking one, so a typed "golden wattle"
    next to an existing Golden Wattle joins it instead of creating a duplicate plant.
    """
    radius = radius_m() if radius is None else radius
    return (
        Specimen.objects.filter(
            Q(plant__common_name__iexact=name) | Q(plant__scientific_name__iexact=name),
            plant__status=PlantStatus.APPROVED,
            location__dwithin=(location, D(m=radius)),
        )
        .select_related("plant")
        .annotate(distance=Distance("location", location))
        .order_by("distance", "created_at")
        .first()
    )


@transaction.atomic
def prune_if_empty(specimen_id):
    """Delete an unlocked specimen that no longer has any observations.

    Takes the plant's lock first: otherwise a submission joining this specimen in another
    transaction could see it, then fail to save because it was deleted in between.
    """
    if specimen_id is None:
        return
    plant_id = Specimen.objects.filter(pk=specimen_id).values_list("plant_id", flat=True).first()
    if plant_id is None:
        return
    lock_plant(plant_id)
    Specimen.objects.filter(pk=specimen_id, locked=False, submissions__isnull=True,
                            external_sightings__isnull=True).delete()


# --- Regrouping -------------------------------------------------------------

def haversine_m(lat1, lng1, lat2, lng2):
    """Great-circle distance in metres. Within 0.5% of PostGIS's spheroid distance."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


@dataclass
class RegroupStats:
    plants: int = 0
    specimens_created: int = 0
    specimens_moved: int = 0
    specimens_deleted: int = 0
    links_changed: int = 0
    notes: list = field(default_factory=list)

    def summary(self):
        return (f"{self.plants} plant(s): {self.specimens_created} specimen(s) created, "
                f"{self.specimens_moved} re-anchored, {self.specimens_deleted} deleted, "
                f"{self.links_changed} observation link(s) changed")


def _nearest(anchors, lat, lng, radius):
    best, best_distance = None, None
    for specimen in anchors:
        distance = haversine_m(lat, lng, specimen.location.y, specimen.location.x)
        if distance <= radius and (best_distance is None or distance < best_distance):
            best, best_distance = specimen, distance
    return best


def _regroup_plant(plant_id, radius, stats, dry_run):
    from submissions.models import Submission

    lock_plant(plant_id)
    specimens = {s.id: s for s in Specimen.objects.filter(plant_id=plant_id)}
    submissions = list(
        Submission.objects.filter(plant_id=plant_id)
        .only("id", "location", "specimen_id", "specimen_pinned", "observed_at", "created_at")
        .order_by("observed_at", "created_at")
    )
    externals = list(
        ExternalSighting.objects.filter(plant_id=plant_id)
        .only("id", "location", "specimen_id", "observed_at", "created_at")
        .order_by("observed_at", "created_at")
    )

    def fixed(member):
        """Stays where it is: inside a locked specimen, or a submission the user pinned."""
        current = specimens.get(member.specimen_id)
        if current is None:
            return False
        return current.locked or getattr(member, "specimen_pinned", False)

    kept = {m.specimen_id for m in [*submissions, *externals] if fixed(m)}
    kept.update(s.id for s in specimens.values() if s.locked)
    anchors = [specimens[i] for i in kept]
    used = set(kept)
    new_specimens, moved = [], []

    # Community data first, so anchors come from our own users where we have them.
    changed_subs, changed_exts = [], []
    for member, changed in [*((s, changed_subs) for s in submissions), *((e, changed_exts) for e in externals)]:
        if fixed(member):
            continue
        lat, lng = member.location.y, member.location.x
        target = _nearest(anchors, lat, lng, radius)
        if target is None:
            previous = specimens.get(member.specimen_id)
            if previous is not None and previous.id not in used:
                # Reuse the old row so its ID stays stable; anchor it on this observation.
                if previous.location.x != lng or previous.location.y != lat:
                    previous.location = member.location
                    moved.append(previous)
                target = previous
            else:
                target = Specimen(plant_id=plant_id, location=member.location)
                new_specimens.append(target)
            used.add(target.id)
            anchors.append(target)
        if member.specimen_id != target.id:
            member.specimen_id = target.id
            changed.append(member)

    unused = [s.id for s in specimens.values() if s.id not in used and not s.locked]
    stats.specimens_created += len(new_specimens)
    stats.specimens_moved += len(moved)
    stats.specimens_deleted += len(unused)
    stats.links_changed += len(changed_subs) + len(changed_exts)
    if dry_run:
        return

    Specimen.objects.bulk_create(new_specimens)
    if moved:
        Specimen.objects.bulk_update(moved, ["location"])
    if changed_subs:
        Submission.objects.bulk_update(changed_subs, ["specimen"])
    if changed_exts:
        ExternalSighting.objects.bulk_update(changed_exts, ["specimen"])
    Specimen.objects.filter(pk__in=unused).delete()


def regroup(radius=None, plant_ids=None, dry_run=False):
    """Rebuild specimen groups from the submission and external-sighting logs."""
    from plants.models import Plant

    radius = radius_m() if radius is None else float(radius)
    stats = RegroupStats()
    plants = Plant.objects.filter(
        Q(submissions__isnull=False) | Q(external_sightings__isnull=False) | Q(specimens__isnull=False)
    ).distinct()
    if plant_ids is not None:
        plants = plants.filter(pk__in=plant_ids)
    for plant_id in plants.values_list("id", flat=True).order_by("id"):
        with transaction.atomic():
            _regroup_plant(plant_id, radius, stats, dry_run)
        stats.plants += 1
    return stats
