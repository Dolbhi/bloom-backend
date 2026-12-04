"""
AusTraits: a curated plant trait database for the Australian flora. No live API; a versioned
download from Zenodo. Licence CC-BY 4.0, so the app must credit it (see CITATION below).

We read the "observed means" CSV: one row per (taxon, trait), already summarised:
- plant_growth_form: value_mode is the most common growth form ("shrub", ties joined by a space)
- flowering_time:    value_mode is a 12-letter y/n string, January first ("nnnnnnyyyyyn" = Jul-Nov),
                     marking the months at least half the records mark

Taxon names are aligned to the Australian Plant Census, the same names ALA name matching returns.
"""
import csv
import gzip
import io
import re
from dataclasses import dataclass

from core.choices import GrowthHabit

VERSION = "8.0.0"
ZENODO_RECORD = "24543275"
CSV_NAME = f"austraits-{VERSION}-observed-means.csv.gz"
CSV_URL = f"https://zenodo.org/api/records/{ZENODO_RECORD}/files/{CSV_NAME}/content"
CITATION = (
    f"AusTraits {VERSION} (CC-BY 4.0), https://doi.org/10.5281/zenodo.{ZENODO_RECORD}. "
    "Falster, Gallagher et al. (2021) AusTraits, a curated plant trait database for the Australian flora. "
    "Scientific Data 8: 254."
)

# AusTraits plant_growth_form -> our simpler GrowthHabit
GROWTH_FORM_MAP = {
    "tree": GrowthHabit.TREE,
    "mallee": GrowthHabit.TREE,
    "shrub": GrowthHabit.SHRUB,
    "subshrub": GrowthHabit.SHRUB,
    "herb": GrowthHabit.HERB,
    "geophyte": GrowthHabit.HERB,
    "basal_large": GrowthHabit.HERB,
    "graminoid": GrowthHabit.GRASS,
    "graminoid_not_tussock": GrowthHabit.GRASS,
    "tussock": GrowthHabit.GRASS,
    "hummock": GrowthHabit.GRASS,
    "climber": GrowthHabit.CLIMBER,
    "climber_herbaceous": GrowthHabit.CLIMBER,
    "climber_woody": GrowthHabit.CLIMBER,
    "fern": GrowthHabit.FERN,
    "lycophyte": GrowthHabit.FERN,
    "palmoid": GrowthHabit.PALM,
}

MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_COUNT_RE = re.compile(r"([A-Za-z]{3}) \((\d+)\)")


@dataclass
class Traits:
    growth_habit: str | None = None
    flowering_months: list | None = None
    family: str = ""


def growth_habit_from(value_mode):
    """'shrub' -> 'shrub'; a tie like 'shrub tree' takes the first form we know."""
    for form in (value_mode or "").split():
        if form in GROWTH_FORM_MAP:
            return GROWTH_FORM_MAP[form].value
    return None


def months_from(value_mode, value_count=""):
    """'nnnnnnyyyyyn' -> [7, 8, 9, 10, 11].

    If no month reaches the majority (all 'n'), fall back to every month any record marks
    ('Jul (2); Aug (3)' in value_count), since sources that disagree still tell us something.
    """
    code = (value_mode or "").strip().lower()
    if len(code) == 12 and set(code) <= {"y", "n"} and "y" in code:
        return [i + 1 for i, flag in enumerate(code) if flag == "y"]
    months = sorted({MONTH_ABBR.index(m.title()) + 1 for m, _ in _COUNT_RE.findall(value_count or "")
                     if m.title() in MONTH_ABBR})
    return months or None


def open_csv(path):
    """Text stream for the CSV, whether it's gzipped or not."""
    with open(path, "rb") as f:
        gz = f.read(2) == b"\x1f\x8b"
    if gz:
        return gzip.open(path, "rt", encoding="utf-8", newline="")
    return io.open(path, "r", encoding="utf-8", newline="")


def read_traits(path, names):
    """Traits for the given scientific names. Returns {lowercased name: Traits}.

    Streams the file (~770k rows), so memory stays small.
    """
    wanted = {n.strip().lower() for n in names if n}
    found = {}
    with open_csv(path) as f:
        for row in csv.DictReader(f):
            key = (row.get("taxon_name") or "").strip().lower()
            if key not in wanted:
                continue
            trait = row.get("trait_name")
            if trait not in ("plant_growth_form", "flowering_time"):
                continue
            traits = found.setdefault(key, Traits())
            traits.family = traits.family or (row.get("family") or "").strip()
            if trait == "plant_growth_form":
                traits.growth_habit = growth_habit_from(row.get("value_mode"))
            else:
                traits.flowering_months = months_from(row.get("value_mode"), row.get("value_count"))
    return found
