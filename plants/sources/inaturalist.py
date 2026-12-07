"""
iNaturalist API (https://api.inaturalist.org/v1/docs/). Free, no key needed for reading.

We only use observations annotated as flowering (Plant Phenology term 12, value 13),
with community-verified ("research grade") IDs and open (not blurred) locations.
"""
from dataclasses import dataclass
from datetime import date

from .http import Client

BASE = "https://api.inaturalist.org/v1"
FLOWERING = {"term_id": 12, "term_value_id": 13}

# Photo licences we can copy into our own storage and show in a public app, with credit.
# NC ("non-commercial") licences are left out by default; pass --licenses to change.
DEFAULT_PHOTO_LICENSES = ("cc0", "cc-by", "cc-by-sa")
KNOWN_LICENSES = ("cc0", "cc-by", "cc-by-sa", "cc-by-nd", "cc-by-nc", "cc-by-nc-sa", "cc-by-nc-nd")
MAX_PER_PAGE = 200


@dataclass(frozen=True)
class SpeciesCount:
    taxon_id: int
    name: str
    common_name: str
    count: int


@dataclass(frozen=True)
class Sighting:
    observation_id: int
    url: str
    observed_on: date
    lat: float
    lng: float
    photo_url: str
    photo_license: str
    photo_attribution: str


def _verified_params(region):
    return {**FLOWERING, "quality_grade": "research", **region.as_inat_params()}


def flowering_species(client: Client, region, limit=100):
    """The plant species most often seen flowering in the region, most sightings first."""
    data = client.get_json(f"{BASE}/observations/species_counts", {
        **_verified_params(region),
        "iconic_taxa": "Plantae",
        "per_page": min(max(limit * 2, 50), 500),   # extra, because non-species ranks are dropped below
    })
    results = []
    for row in data.get("results", []):
        taxon = row.get("taxon") or {}
        if taxon.get("rank") != "species" or not taxon.get("id") or not taxon.get("name"):
            continue
        results.append(SpeciesCount(
            taxon_id=taxon["id"],
            name=taxon["name"],
            common_name=(taxon.get("preferred_common_name") or "").strip(),
            count=row.get("count", 0),
        ))
        if len(results) >= limit:
            break
    return results


def larger_photo(url, size="large"):
    """The API returns the 75px "square" URL; the same photo exists as small/medium/large/original."""
    for small in ("square", "thumb", "small", "medium"):
        marker = f"/{small}."
        if marker in url:
            return url.replace(marker, f"/{size}.", 1)
    return url


def parse_sighting(obs, licenses):
    """Turn one API observation into a Sighting, or None if it can't be used."""
    if obs.get("obscured") or obs.get("geoprivacy") or obs.get("taxon_geoprivacy") not in (None, "open"):
        return None
    coords = (obs.get("geojson") or {}).get("coordinates") or []
    if len(coords) != 2 or not obs.get("observed_on"):
        return None
    try:
        observed_on = date.fromisoformat(obs["observed_on"])
    except (TypeError, ValueError):
        return None
    photo = next(
        (p for p in obs.get("photos") or [] if p.get("license_code") in licenses and p.get("url")),
        None,
    )
    if photo is None:
        return None
    lng, lat = coords   # GeoJSON is [lng, lat]
    return Sighting(
        observation_id=obs["id"],
        url=obs.get("uri") or f"https://www.inaturalist.org/observations/{obs['id']}",
        observed_on=observed_on,
        lat=float(lat),
        lng=float(lng),
        photo_url=larger_photo(photo["url"]),
        photo_license=photo["license_code"],
        photo_attribution=(photo.get("attribution") or "").strip(),
    )


def flowering_sightings(client: Client, taxon_id, region, licenses=DEFAULT_PHOTO_LICENSES, limit=20):
    """Newest flowering sightings of one species in the region, with an openly licensed photo."""
    licenses = tuple(licenses)
    found, page = [], 1
    while len(found) < limit:
        data = client.get_json(f"{BASE}/observations", {
            **_verified_params(region),
            "taxon_id": taxon_id,
            "photos": "true",
            "photo_license": ",".join(licenses),
            "geoprivacy": "open",
            "order_by": "observed_on",
            "order": "desc",
            "per_page": min(MAX_PER_PAGE, max(limit, 30)),
            "page": page,
        })
        rows = data.get("results") or []
        for obs in rows:
            sighting = parse_sighting(obs, licenses)
            if sighting is not None and region.contains(sighting.lat, sighting.lng):
                found.append(sighting)
                if len(found) >= limit:
                    break
        if len(rows) < data.get("per_page", MAX_PER_PAGE) or page * data.get("per_page", MAX_PER_PAGE) >= data.get("total_results", 0):
            break
        page += 1
    return found
