"""
Step 2 of 3: move existing data to the specimen model.

1. Every submission gets `observed_at` = when it was created (the best we know).
2. Imported sightings (source != "user") move to specimens.ExternalSighting. Photos that users
   had grouped onto an imported sighting become their own submissions.
3. Grouped photos stop being merged: every extra photo on a user submission becomes its own
   submission (same plant, place and bloom window, by the user who uploaded it).
4. Specimens are built from all submissions and external sightings, using the same rule as
   specimens.grouping (nearest anchor within SPECIMEN_RADIUS_M, anchors never move).

The grouping rule is copied here on purpose: a migration must keep doing what it did when it
was written, even if specimens.grouping changes later.

Going backwards keeps the data where it is: imported sightings are not moved back into the
submission table, so re-run `import_sightings` after rolling back.
"""
import math
from datetime import datetime, time

from django.conf import settings
from django.db import migrations
from django.db.models import F
from django.utils import timezone

EARTH_RADIUS_M = 6_371_008.8


def _haversine_m(a, b):
    lat1, lng1, lat2, lng2 = map(math.radians, (a.y, a.x, b.y, b.x))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


def _split_photo_into_submission(Submission, parent, photo):
    """Turn one extra photo on `parent` into its own submission and move the photo row there."""
    child = Submission.objects.create(
        user_id=photo.user_id or parent.user_id,
        plant_id=parent.plant_id,
        location=parent.location,
        bloom_start=parent.bloom_start,
        bloom_end=parent.bloom_end,
        description="",
        photo_key=photo.photo_key,
        status=parent.status,
        observed_at=photo.created_at,
    )
    Submission.objects.filter(pk=child.pk).update(created_at=photo.created_at)
    photo.submission_id = child.pk
    photo.position = 0
    photo.save(update_fields=["submission", "position"])


def forwards(apps, schema_editor):
    Submission = apps.get_model("submissions", "Submission")
    SubmissionPhoto = apps.get_model("submissions", "SubmissionPhoto")
    ExternalSighting = apps.get_model("specimens", "ExternalSighting")
    Specimen = apps.get_model("specimens", "Specimen")
    Plant = apps.get_model("plants", "Plant")

    # 1. Observation time
    Submission.objects.filter(observed_at__isnull=True).update(observed_at=F("created_at"))

    # 2. Imported sightings -> external sightings
    for sub in Submission.objects.exclude(source="user").order_by("created_at"):
        midpoint = sub.bloom_start + (sub.bloom_end - sub.bloom_start) / 2   # the importer centred the window
        ExternalSighting.objects.create(
            plant_id=sub.plant_id,
            location=sub.location,
            observed_at=timezone.make_aware(datetime.combine(midpoint, time(12))),
            bloom_start=sub.bloom_start,
            bloom_end=sub.bloom_end,
            source=sub.source,
            source_id=sub.source_id or str(sub.pk),
            source_url=sub.source_url,
            photo_key=sub.photo_key,
            photo_license=sub.photo_license,
            photo_attribution=sub.photo_attribution,
        )
        for photo in SubmissionPhoto.objects.filter(submission=sub).exclude(photo_key=sub.photo_key):
            if photo.user_id is None:
                continue   # uploader account deleted: nothing to attribute it to
            _split_photo_into_submission(Submission, sub, photo)
        Plant.objects.filter(hero_submission_id=sub.pk).update(hero_submission=None)
        sub.delete()

    # 3. One submission per photo
    extra = (
        SubmissionPhoto.objects.exclude(photo_key=F("submission__photo_key"))
        .select_related("submission")
        .order_by("created_at")
    )
    for photo in extra:
        _split_photo_into_submission(Submission, photo.submission, photo)

    # 4. Specimens
    radius = float(getattr(settings, "BLOOM", {}).get("SPECIMEN_RADIUS_M", 20))
    plant_ids = set(Submission.objects.values_list("plant_id", flat=True))
    plant_ids |= set(ExternalSighting.objects.values_list("plant_id", flat=True))
    for plant_id in plant_ids:
        subs = list(Submission.objects.filter(plant_id=plant_id).order_by("observed_at", "created_at"))
        exts = list(ExternalSighting.objects.filter(plant_id=plant_id).order_by("observed_at", "created_at"))
        anchors, new = [], []
        for member in [*subs, *exts]:   # community data first, so it provides the anchors
            near = [(d, s) for s in anchors if (d := _haversine_m(member.location, s.location)) <= radius]
            if near:
                target = min(near, key=lambda pair: pair[0])[1]
            else:
                target = Specimen(plant_id=plant_id, location=member.location)
                anchors.append(target)
                new.append(target)
            member.specimen_id = target.id
        Specimen.objects.bulk_create(new)
        Submission.objects.bulk_update(subs, ["specimen"])
        ExternalSighting.objects.bulk_update(exts, ["specimen"])


class Migration(migrations.Migration):

    dependencies = [
        ("plants", "0007_trackedplant"),
        ("specimens", "0001_initial"),
        ("submissions", "0010_submission_specimen_observed_at"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
