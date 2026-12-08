"""Named areas the importers can pull data for. Add a city here to import it."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Region:
    name: str
    swlat: float   # south-west corner
    swlng: float
    nelat: float   # north-east corner
    nelng: float

    def contains(self, lat, lng):
        return self.swlat <= lat <= self.nelat and self.swlng <= lng <= self.nelng

    def as_inat_params(self):
        return {"swlat": self.swlat, "swlng": self.swlng, "nelat": self.nelat, "nelng": self.nelng}


REGIONS = {
    # Greater Melbourne, roughly from Werribee to the Dandenongs, Mornington Peninsula top to Sunbury
    "melbourne": Region("Melbourne", swlat=-38.5, swlng=144.4, nelat=-37.4, nelng=145.6),
}


def get_region(name):
    try:
        return REGIONS[name.lower()]
    except KeyError:
        raise KeyError(f"Unknown region {name!r}. Known: {', '.join(sorted(REGIONS))}") from None
