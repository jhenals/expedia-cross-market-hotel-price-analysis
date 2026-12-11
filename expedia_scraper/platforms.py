"""
Platform registry.

The three OTAs in this course differ in URL shape and markup, but the
collection protocol and every downstream step are identical. This module
holds what differs; everything else in the package is platform-agnostic.
"""
from __future__ import annotations

import urllib.parse
from dataclasses import dataclass


@dataclass(frozen=True)
class Platform:
    key: str                      # --platform value
    name: str                     # goes in the dataset's `platform` column
    base_domain: str
    group: int                    # which course group is assigned to it
    region_id: str | None = None  # Expedia-family destination id
    card_selectors: tuple[str, ...] = ()
    show_more_selectors: tuple[str, ...] = ()
    dismiss_selectors: tuple[str, ...] = ()
    api_url_patterns: tuple[str, ...] = ()
    property_id_re: str = r"(?:[./]h|hotelId=|propertyId=)(\d{3,})"
    verified: bool = False
    notes: str = ""

    def search_url(self, city: str, check_in: str, check_out: str,
                   adults: int, rooms: int) -> str:
        """Build the results URL for the fixed itinerary."""
        if self.key in ("expedia", "hotels"):
            params = {
                "destination": city,
                "startDate": check_in,
                "endDate": check_out,
                "adults": str(adults),
                "rooms": str(rooms),
                "sort": "RECOMMENDED",
            }
            if self.region_id:
                params["regionId"] = self.region_id
            return f"{self.base_domain}/Hotel-Search?" + urllib.parse.urlencode(params)

        if self.key == "booking":
            params = {
                "ss": city,
                "checkin": check_in,
                "checkout": check_out,
                "group_adults": str(adults),
                "no_rooms": str(rooms),
                "group_children": "0",
            }
            return f"{self.base_domain}/searchresults.html?" + urllib.parse.urlencode(params)

        raise ValueError(f"no URL builder for platform {self.key!r}")


# Verified against saved Expedia result pages (Dec 2026) in it_IT, fr_FR,
# de_DE and en_US. `lodging-card-responsive` is the live card wrapper;
# `open-product-information` replaced the older `open-hotel-information`.
_EXPEDIA_CARDS = (
    '[data-stid="lodging-card-responsive"]',
    '[data-stid="property-listing-results"] [data-stid="open-product-information"]',
    'div[data-stid="section-results"] > div > div[role="listitem"]',
    'section[data-stid="property-listing"]',
    '[data-stid="open-product-information"]',
    '[data-stid="open-hotel-information"]',
)
_EXPEDIA_MORE = (
    'button[data-stid="show-more-results"]',
    'button:has-text("Show more")',
    'button:has-text("See more")',
    'button[data-testid="show-more-button"]',
)
_EXPEDIA_API = ("/graphql", "/api/", "/searchresults")

PLATFORMS: dict[str, Platform] = {
    "expedia": Platform(
        key="expedia",
        name="Expedia.com",
        base_domain="https://www.expedia.com",
        group=2,
        region_id="180012",
        card_selectors=_EXPEDIA_CARDS,
        show_more_selectors=_EXPEDIA_MORE,
        api_url_patterns=_EXPEDIA_API,
        verified=True,
        notes="Group 2. Automated via Patchright persistent context.",
    )
}

DEFAULT = "expedia"


def get(key: str | None) -> Platform:
    k = (key or DEFAULT).lower()
    if k not in PLATFORMS:
        raise SystemExit(f"--platform must be one of {sorted(PLATFORMS)} or 'all'")
    return PLATFORMS[k]


def by_name(name: str | None) -> Platform:
    """Look a platform up by the string stored in a dataset's platform column."""
    for p in PLATFORMS.values():
        if p.name.lower() == str(name).lower():
            return p
    return PLATFORMS[DEFAULT]