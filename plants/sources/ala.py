"""
Atlas of Living Australia name matching (https://docs.ala.org.au). Free, no key needed.

Turns any name (including old names/synonyms) into the accepted Australian Plant Census name,
with its family, common name and taxon ID.
"""
from dataclasses import dataclass

from .http import Client

NAME_MATCH_URL = "https://api.ala.org.au/namematching/api/search"


@dataclass(frozen=True)
class NameMatch:
    scientific_name: str     # accepted name (ALA already resolves synonyms)
    guid: str                # taxonConceptID, e.g. https://id.biodiversity.org.au/taxon/apni/51435941
    family: str
    common_name: str
    match_type: str


def match_name(client: Client, name):
    """Accepted species-level plant name for `name`, or None if ALA doesn't know it."""
    data = client.get_json(NAME_MATCH_URL, {"q": name})
    if not data.get("success") or not data.get("taxonConceptID") or not data.get("scientificName"):
        return None
    if data.get("kingdom") != "Plantae" or data.get("rank") != "species":
        return None
    return NameMatch(
        scientific_name=data["scientificName"].strip(),
        guid=data["taxonConceptID"],
        family=(data.get("family") or "").strip(),
        common_name=(data.get("vernacularName") or "").strip(),
        match_type=data.get("matchType") or "",
    )
