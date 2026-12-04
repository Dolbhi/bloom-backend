"""
Clients for the external plant data sources used by the import commands.

See bloom-backend/08-plant-data-sources.md (project docs) for why each source was chosen.

- inaturalist: flowering plant species and flowering sightings with photos
- ala:         Atlas of Living Australia name matching (accepted Australian name, family, common name)
- austraits:   plant type and flowering months, from a downloaded CSV (no live API)

Nothing here runs in a request: only management commands call these.
"""
