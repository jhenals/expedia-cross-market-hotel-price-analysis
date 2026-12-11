"""
Fixed configuration for the Digital Markets & Price Discrimination project.

Group 2 - Expedia.com - Milan, Italy.

Everything in this file is part of the experimental protocol and MUST be
identical across all six country runs. Do not edit it between runs.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"          # one sub-folder per country run, never edited by hand
INTERIM = DATA / "interim"  # parsed output, regenerable from RAW
FINAL = DATA / "final"      # the deliverable dataset
LOGS = ROOT / "logs"

for _p in (RAW, INTERIM, FINAL, LOGS):
    _p.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Search parameters - identical for every group and every run (see brief)
# ---------------------------------------------------------------------------
PLATFORM = "Expedia.com"
CITY = "Milan, Lombardy, Italy"
CHECK_IN = "2027-01-25"   # Monday
CHECK_OUT = "2027-02-01"  # Monday, 7 nights
NIGHTS = 7
ADULTS = 2
ROOMS = 1

MILAN_REGION_ID = "180012"

BASE_DOMAIN = "https://www.expedia.com"
ACCEPT_LANGUAGE = "en-GB,en;q=0.9"
LOCALE = "en-GB"
TIMEZONE = "Europe/Rome"

FORCE_CURRENCY: str | None = None

# ---------------------------------------------------------------------------
# Countries (VPN exit nodes). country_id values are mandated by the brief.
# Each country carries its own localized Expedia storefront, locale, and timezone.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Country:
    code: str            # ISO-2, used for folder names and --country
    name: str
    country_id: int      # 1..6, exactly as the brief specifies
    richer: int          # 1 = Western EU, 0 = Eastern Europe
    domain: str          # Localized Expedia Point of Sale
    locale: str          # Browser locale matching the VPN country
    timezone: str        # Browser timezone matching the VPN country
    accept_language: str


COUNTRIES: dict[str, Country] = {
    "IT": Country("IT", "Italy",    1, 1, "https://www.expedia.it",  "it-IT", "Europe/Rome",      "it-IT,it;q=0.9,en;q=0.8"),
    "FR": Country("FR", "France",   2, 1, "https://www.expedia.fr",  "fr-FR", "Europe/Paris",     "fr-FR,fr;q=0.9,en;q=0.8"),
    "DE": Country("DE", "Germany",  3, 1, "https://www.expedia.de",  "de-DE", "Europe/Berlin",    "de-DE,de;q=0.9,en;q=0.8"),
    "HU": Country("HU", "Hungary",  4, 0, "https://www.expedia.com", "hu-HU", "Europe/Budapest",  "hu-HU,hu;q=0.9,en;q=0.8"),
    "RO": Country("RO", "Romania",  5, 0, "https://www.expedia.com", "ro-RO", "Europe/Bucharest", "ro-RO,ro;q=0.9,en;q=0.8"),
    "BG": Country("BG", "Bulgaria", 6, 0, "https://www.expedia.com", "bg-BG", "Europe/Sofia",     "bg-BG,bg;q=0.9,en;q=0.8"),
}

WESTERN = ("IT", "FR", "DE")
EASTERN = ("HU", "RO", "BG")

# ---------------------------------------------------------------------------
# Reference points for the distance variables (WGS84)
# ---------------------------------------------------------------------------
DUOMO = (45.46420, 9.19190)            # Piazza del Duomo
MILANO_CENTRALE = (45.48670, 9.20470)  # Milano Centrale railway station
MAX_CENTER_DISTANCE_KM = 30.0

# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------
TARGET_HOTELS = 150
CAPTURE_PROPERTIES = 1000

# ---------------------------------------------------------------------------
# Politeness, timeouts, and retries
# ---------------------------------------------------------------------------
DELAY_MIN_S = 6.0      # minimum pause between "show more" interactions
DELAY_MAX_S = 14.0     # maximum pause
PAGE_TIMEOUT_MS = 60_000
MAX_SHOW_MORE_CLICKS = 40
MAX_RETRIES = 3
CARD_WAIT_MS = 45_000

# ---------------------------------------------------------------------------
# Block detection & network capture patterns
# ---------------------------------------------------------------------------
BLOCK_SIGNALS = (
    "pardon our interruption",
    "access denied",
    "are you a human",
    "verify you are a human",
    "verify you are human",
    "unusual activity",
    "complete the security check",
    "press and hold",
    "request blocked",
    "suspicious activity",
)

CAPTURE_URL_PATTERNS = ("/graphql", "/api/", "/searchresults")