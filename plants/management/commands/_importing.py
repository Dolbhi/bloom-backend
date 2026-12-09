"""Shared bits for the import_* commands. The leading underscore stops Django listing it as a command."""
from django.conf import settings

from plants.sources.http import Client
from plants.sources.regions import REGIONS, get_region


def add_region_argument(parser):
    parser.add_argument(
        "--region", default="melbourne", choices=sorted(REGIONS),
        help="Area to import (default: melbourne). Add more in plants/sources/regions.py.",
    )


def add_dry_run_argument(parser):
    parser.add_argument("--dry-run", action="store_true", help="Show what would change without saving anything")


def make_client():
    return Client(min_interval=1.0)   # iNaturalist asks for about 1 request per second


def region_from(opts):
    return get_region(opts["region"])


def describe_target(stdout):
    stdout.write(f"Database target: {settings.DATABASE_TARGET}, photo storage: {settings.PHOTO_STORAGE}")
