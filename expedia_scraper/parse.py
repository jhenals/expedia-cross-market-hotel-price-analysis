"""
Offline parser: turns raw capture folders into tidy per-property rows.

Primary source is Expedia's own `propertySearch` GraphQL payload, read through
LANGUAGE-NEUTRAL keys (`role`, `state`, `__typename`, numeric fields) rather
than through displayed English text. This matters because each VPN country is
served a different storefront locale (it_IT, fr_FR, de_DE, en_US) and a
different display currency (EUR on the Western storefronts, USD on
expedia.com), so any parser keyed on English words silently loses the three
localized countries.

Offer flags use explicit included-price wording in listing cards and the
product cancellation boolean when its displayed price matches the card.
Property-level amenity icons alone do not prove breakfast is included in the
displayed rate. Unknown offers are encoded as 0.

Usage:
    python -m expedia_scraper.parse --all
    python -m expedia_scraper.parse --run data/raw/expedia_IT_...
    python -m expedia_scraper.parse --run data/raw/expedia_IT_... --inspect
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Iterator

from . import config, platforms
from .utils import (
    distance_to_landmarks,
    get_logger,
    localized_number,
    parse_money,
    read_json,
    write_json,
)

log = get_logger("parse")

# ---------------------------------------------------------------------------
# Multilingual offer badges (used as a DOM fallback)
#
# Each entry is (positive pattern, "costs extra" pattern). A badge only counts
# as 1 when the positive pattern matches AND the paid pattern does not, because
# e.g. Italian "Colazione a pagamento" means breakfast is available FOR A FEE,
# which is not the same as breakfast included in the rate.
# ---------------------------------------------------------------------------
# Expedia's result cards abbreviate the included-breakfast amenity: the captures
# of 11 Dec 2026 show "Colazione incl." / "Colazione buffet incl." (it_IT),
# "Frühstück inkl." / "Buffet inkl." (de_DE), "Breakfast incl" / "Buffet incl"
# (en_US) and "Petit déjeuner inclus" (fr_FR). The bare "Buffet incl" forms
# are only counted when they sit on the breakfast amenity icon (see
# BUFFET_INCLUDED_PAT and breakfast_flag_from_card).
BREAKFAST_INCLUDED_PAT = re.compile(
    r"(?:buffet\s+)?breakfast\s+(?:buffet\s+)?incl(?:uded|\.|\b)"       # en
    r"|free\s+(?:buffet\s+)?breakfast|includes\s+breakfast"
    r"|colazione\s+(?:a\s+)?(?:buffet\s+)?(?:incl(?:usa|\.|\b)|gratis|gratuita)"  # it
    r"|petit[-\s]?d[ée]jeuner\s+(?:buffet\s+)?(?:inclus|gratuit)"      # fr
    r"|fr[üu]hst[üu]ck(?:sbuffet)?\s+(?:inkl(?:usive|\.|\b)|inbegriffen|kostenlos|gratis)"  # de
    r"|kostenlose[sn]?\s+fr[üu]hst[üu]ck"
    r"|reggeli\s+(?:az\s+árban|ingyenes)|az\s+ár\s+tartalmazza\s+a\s+reggelit"  # hu
    r"|mic(?:ul)?\s+dejun\s+(?:este\s+)?(?:inclus|gratuit)|include\s+micul\s+dejun"  # ro
    r"|(?:закуска\s+(?:е\s+)?включена|безплатна\s+закуска|цената\s+включва\s+закуска)"  # bg
    r"|inkl\.?\s*fr[üu]hst[üu]ck",
    re.I,
)
# "Buffet incl" with no breakfast word: only meaningful on the breakfast icon.
BUFFET_INCLUDED_PAT = re.compile(r"^\s*buffet\s+(?:incl(?:uded|\.|\b)|inkl(?:usive|\.|\b)|inclus)", re.I)
BREAKFAST_ICON_ID = "free_breakfast"

# Star-category disclaimer: Expedia's own classification vs an official rating.
STAR_DISCLAIMER_KEY = "DUAL_STAR_RATING_MORE_INFO_DISCLAIMER_DATA"
EXPEDIA_CLASS_RE = re.compile(
    r"nostro\s+sistema\s+di\s+classificazione"
    r"|notre\s+syst[eè]me\s+de\s+classement"
    r"|our\s+rating\s+system|provided\s+by\s+our"
    r"|unser(?:em)?\s+(?:eigenen\s+)?(?:klassifizierungs|bewertungs)system",
    re.I,
)
BREAKFAST_PAID_PAT = re.compile(
    r"breakfast\s+(?:(?:available\s+)?for\s+(?:an?\s+)?(?:additional\s+)?(?:fee|charge)"
    r"|\(surcharge\)|surcharge)"
    r"|colazione\s+a\s+pagamento"
    r"|colazione\s+(?:con\s+)?supplemento"
    r"|petit[-\s]?d[ée]jeuner\s+(?:payant|en\s+suppl[eé]ment|avec\s+suppl[eé]ment)"
    r"|fr[üu]hst[üu]ck\s+(?:gegen\s+geb[üu]hr|gegen\s+aufpreis|kostenpflichtig)"
    r"|reggeli\s+(?:felár(?:\s+ellenében)?|díj(?:\s+ellenében)?|külön\s+díj(?:\s+ellenében)?)"
    r"|mic\s+dejun\s+(?:contra\s+cost(?:\s+suplimentar)?|cu\s+plată|cu\s+plata)"
    r"|закуска\s+(?:срещу\s+(?:допълнително\s+)?заплащане|се\s+заплаща|платена)"
    r"|платена\s+закуска",
    re.I,
)
BREAKFAST_NOT_INCLUDED_PAT = re.compile(
    r"no\s+breakfast|breakfast\s+not\s+included"
    r"|colazione\s+non\s+inclusa"
    r"|petit[-\s]?d[ée]jeuner\s+non\s+(?:inclus|compris)"
    r"|fr[üu]hst[üu]ck\s+nicht\s+(?:inklusive|inbegriffen)"
    r"|reggeli\s+(?:nincs\s+az\s+árban|nem\s+része\s+az\s+árnak)"
    r"|mic(?:ul)?\s+dejun\s+(?:nu\s+este\s+inclus|neinclus)"
    r"|закуска\s+не\s+(?:е\s+)?включена|без\s+закуска",
    re.I,
)
FREE_CANCEL_PAT = re.compile(
    r"fully\s+refundable|free\s+cancell?ation"                          # en
    r"|completamente\s+rimborsabile"                                   # it
    r"|cancellazione\s+gratuita"
    r"|annulation\s+gratuite|totalement\s+remboursable"
    r"|enti[èe]rement\s+remboursable"                                  # fr
    r"|kostenlose\s+stornierung|vollst[äa]ndig\s+erstattbar"
    r"|voll(?:st[\u00e4]ndig)?\s+erstattungsf[\u00e4a]hig"            # de
    r"|gratis\s+storno",
    re.I,
)
NON_REFUNDABLE_PAT = re.compile(
    r"non[-\s]?refundable|not\s+(?:fully\s+)?refundable|no\s+free\s+cancell?ation"
    r"|non\s+rimborsabile"
    r"|non\s+remboursable|annulation\s+non\s+gratuite"
    r"|cancellazione\s+non\s+gratuita"
    r"|nicht\s+erstattbar|keine\s+stornierung",
    re.I,
)

# Language-neutral amenity tokens that Expedia ships inside analytics payloads.
AMENITY_TOKEN_RE = re.compile(r'"amenities_shown"\s*:\s*\[([^\]]*)\]')

# Star category as rendered in the DOM. Only the it_IT and fr_FR storefronts
# display it on the results page; en_US and de_DE omit it entirely, which is
# why `stars` has to be consolidated across runs in build_hotel_list.
STAR_LABEL_RE = re.compile(
    r"(?:categoria\s+della\s+struttura"
    r"|cat[ée]gorie\s+d.h[ée]bergement"
    r"|property\s+rating"
    r"|unterkunftsklasse|hotelklasse)"
    r"\s*[:\s]\s*(\d(?:[.,]\d)?)",
    re.I,
)
STAR_SUFFIX_RE = re.compile(r"(\d(?:[.,]\d)?)\s*(?:-|\s)?(?:star|stelle|[ée]toiles?|sterne)\b", re.I)

INVALID_NAMES = {
    "product list", "product_list", "productlist",
    "search results", "search_results",
    "property list", "property_list",
    "lodging list", "lodging_list",
    "hotels", "properties", "sponsored",
}

PROPERTY_ID_RE = re.compile(r"(?:[./]h|hotelId=|propertyId=)(\d{3,})", re.I)

# Price roles / states used by Expedia's PriceDisplayMessage. These enum values
# are identical in every locale, which is exactly why we key on them.
ROLE_LEAD = "LEAD"
ROLE_STRIKEOUT = "STRIKEOUT"
STATE_NIGHTS = "BREAKOUT_TYPE_NUMBER_OF_NIGHTS_UNITS"
STATE_NIGHTLY = "BREAKOUT_TYPE_AVERAGE_NIGHTLY_PRICE"
STATE_NIGHTLY_ALT = "REASSURANCE_DISPLAY_QUALIFIER"
STATE_TAX = "BREAKOUT_TYPE_TAX_AND_FEE_CLARIFY"
PRICE_CURRENT_RE = re.compile(
    r"\b(?:current price|prix actuel|prezzo attuale|aktuell(?:e|er|en) preis)\b",
    re.I,
)
PRICE_PREVIOUS_RE = re.compile(
    r"(?:previous price|price was|prix \u00e9tait|prezzo precedente|alte preis war)",
    re.I,
)
PRICE_NIGHTLY_RE = re.compile(
    r"\b(?:nightly|per\s+night|a\s+notte|per\s+notte|par\s+nuit|pro\s+nacht)\b",
    re.I,
)
PRICE_NIGHTS_RE = re.compile(
    r"\b(?:nights?|notti|nuits?|n\u00e4chte)\b",
    re.I,
)
PRICE_TAX_INCLUSIVE_RE = re.compile(
    r"(?:total\s+with\s+taxes?\s*(?:and|&)\s*fees?"
    r"|taxes?\s*(?:and|&)\s*fees?\s+included"
    r"|taxes?\s+et\s+frais\s+compris"
    r"|tasse\s+e\s+oneri\s+inclusi"
    r"|inkl\.\s*steuern\s*(?:&|und)\s*geb(?:u|\u00fc)hren)",
    re.I,
)

# "25 gen - 1 feb", "Jan 25 - Feb 1", "25. Jan. - 1. Feb." -- a stay-date range,
# not a night count.
DATE_RANGE_RE = re.compile(r"\d[^\d]{0,12}[-\u2013\u2014][^\d]{0,12}\d")


def is_valid_hotel_name(name: str | None) -> bool:
    if not name or not isinstance(name, str):
        return False
    cleaned = name.strip()
    if len(cleaned) < 3 or len(cleaned) > 140:
        return False
    key = re.sub(r"[\s_]+", " ", cleaned.lower()).strip()
    return key not in INVALID_NAMES


def extract_offer_flags(text: str) -> tuple[int | None, int | None]:
    """Return explicit breakfast-included and free-cancellation evidence."""
    breakfast = None
    has_breakfast = bool(BREAKFAST_INCLUDED_PAT.search(text))
    breakfast_paid = bool(BREAKFAST_PAID_PAT.search(text))
    breakfast_excluded = bool(BREAKFAST_NOT_INCLUDED_PAT.search(text))
    if has_breakfast:
        breakfast = 0 if breakfast_paid else 1
    elif breakfast_paid or breakfast_excluded:
        breakfast = 0

    if NON_REFUNDABLE_PAT.search(text):
        free_cancel = 0
    elif FREE_CANCEL_PAT.search(text):
        free_cancel = 1
    else:
        free_cancel = None
    return breakfast, free_cancel


# ---------------------------------------------------------------------------
# Generic JSON walking
# ---------------------------------------------------------------------------
def walk(obj: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    yield path, obj
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk(v, f"{path}[{i}]")


def _get(obj: Any, *keys, default=None):
    """Safe nested getter that tolerates None and wrong types."""
    cur = obj
    for k in keys:
        if isinstance(cur, dict):
            cur = cur.get(k)
        elif isinstance(cur, list) and isinstance(k, int) and -len(cur) <= k < len(cur):
            cur = cur[k]
        else:
            return default
    return cur if cur is not None else default


def _tnl_fields(card: dict) -> dict[str, Any]:
    """headingSection.tnlFields as {key: value}."""
    out: dict[str, Any] = {}
    for field in _get(card, "headingSection", "tnlFields", default=[]) or []:
        if isinstance(field, dict) and field.get("key"):
            out[field["key"]] = field.get("value")
    return out


def card_amenities(card: dict) -> list[tuple[str | None, str]]:
    """(icon id, label) for every amenity shown on a result card.

    fr_FR ships them in `headingSection.amenities`; it_IT, de_DE and en_US ship
    them as a JSON string in the `AMENITIES_ML_RANKING_V1` tnlField instead.
    """
    out: list[tuple[str | None, str]] = []
    for amenity in _get(card, "headingSection", "amenities", default=[]) or []:
        if not isinstance(amenity, dict):
            continue
        label = amenity.get("text") or _get(amenity, "icon", "description")
        if isinstance(label, str) and label.strip():
            out.append((_get(amenity, "icon", "id"), label.strip()))
    ranked = _tnl_fields(card).get("AMENITIES_ML_RANKING_V1")
    if isinstance(ranked, str):
        try:
            items = json.loads(ranked)
        except json.JSONDecodeError:
            items = []
        for amenity in items if isinstance(items, list) else []:
            if not isinstance(amenity, dict):
                continue
            label = _get(amenity, "stylizedText", "text") or _get(amenity, "icon", "description")
            if isinstance(label, str) and label.strip():
                out.append((_get(amenity, "icon", "id"), label.strip()))
    return out


def breakfast_evidence_from_card(card: dict) -> tuple[int | None, str | None]:
    """(breakfast flag, the card text that decided it).

    Decided by the displayed wording only: the `free_breakfast` icon id is
    also used for "Breakfast for a fee" / "Petit déjeuner payant", so the icon
    alone never makes breakfast = 1.
    """
    flag, evidence = None, None
    for icon_id, label in card_amenities(card):
        value, _ = extract_offer_flags(label)
        if value is None and icon_id == BREAKFAST_ICON_ID and BUFFET_INCLUDED_PAT.search(label):
            value = 1
        if value == 1:
            return 1, label
        if value == 0 and flag is None:
            flag, evidence = 0, label
    return flag, evidence


def breakfast_flag_from_card(card: dict) -> int | None:
    """Read explicit breakfast inclusion text, not property amenity icon IDs."""
    return breakfast_evidence_from_card(card)[0]


def stars_expedia_class_from_card(card: dict) -> int | None:
    """1 if the card's star category is Expedia's own classification, 0 if it
    is an official rating, None when the card shows no star category."""
    if _get(card, "headingSection", "productRating", "rating") is None:
        return None
    raw = _tnl_fields(card).get(STAR_DISCLAIMER_KEY)
    if not isinstance(raw, str):
        return None
    try:
        description = json.loads(raw).get("description") or ""
    except (json.JSONDecodeError, AttributeError):
        description = raw
    return 1 if EXPEDIA_CLASS_RE.search(description) else 0


def analytics_products_by_id(payload: Any) -> dict[str, list[dict]]:
    """Collect cancellation booleans from analytics product records."""
    products: dict[str, list[dict]] = {}
    for _, node in walk(payload):
        if not isinstance(node, dict):
            continue
        pid = node.get("productId")
        cancellation = node.get("freeCancellationBool")
        if pid is None or not isinstance(cancellation, bool):
            continue
        products.setdefault(str(pid), []).append(node)
    return products


def matching_free_cancellation(
    card: dict, products: dict[str, list[dict]]
) -> int | None:
    """Use a product's cancellation flag only when its price matches the card."""
    pid = str(card.get("id") or "")
    card_price = extract_price(card)
    amount = card_price.get("price_raw")
    currency = card_price.get("currency_raw")
    if amount is None or currency is None:
        return None

    flags = set()
    for product in products.get(pid, []):
        pricing = product.get("pricing") or {}
        product_amount = pricing.get("priceDisplayed")
        product_currency = pricing.get("currencyDisplayed")
        cancellation = product.get("freeCancellationBool")
        if not isinstance(product_amount, (int, float)) or isinstance(product_amount, bool):
            continue
        if str(product_currency).upper() != str(currency).upper():
            continue
        if abs(float(product_amount) - float(amount)) > 0.51:
            continue
        flags.add(int(cancellation))

    return flags.pop() if len(flags) == 1 else None


def iter_property_search_blocks(payload: Any) -> Iterator[dict]:
    """Yield every dict that carries a `propertySearchListings` list."""
    for _, node in walk(payload):
        if isinstance(node, dict) and isinstance(node.get("propertySearchListings"), list):
            yield node


def lodging_cards(block: dict) -> list[dict]:
    """Only real property cards. Sponsored placements and banners are dropped."""
    return [
        x for x in block.get("propertySearchListings") or []
        if isinstance(x, dict) and x.get("__typename") == "LodgingCard"
    ]


def markers_by_id(block: dict) -> dict[str, tuple[float, float]]:
    """property_id -> (lat, lon) from the result map's own markers."""
    out: dict[str, tuple[float, float]] = {}
    markers = _get(block, "dynamicMap", "map", "markers", default=[]) or []
    for m in markers:
        if not isinstance(m, dict) or m.get("type") not in (None, "PROPERTY"):
            continue
        mid = m.get("id")
        pos = m.get("markerPosition") or m.get("markerLocation") or {}
        lat, lon = pos.get("latitude"), pos.get("longitude")
        if mid is None or lat is None or lon is None:
            continue
        try:
            lat, lon = float(lat), float(lon)
        except (TypeError, ValueError):
            continue
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            out[str(mid)] = (lat, lon)
    return out


# ---------------------------------------------------------------------------
# Field extraction from one LodgingCard
# ---------------------------------------------------------------------------
def _first_int(text: str | None, lo: int = 1, hi: int = 60) -> int | None:
    """Largest in-range integer in a localized phrase.

    Deliberately `max`, not `first`: the nights breakout is ordered
    differently per locale ("per 7 notti, 1 camera" vs
    "fuer 1 Zimmer, 7 Naechte"), and nights always exceeds rooms.
    """
    if not isinstance(text, str):
        return None
    vals = [int(x) for x in re.findall(r"\d+", text)]
    vals = [v for v in vals if lo <= v <= hi]
    return max(vals) if vals else None


def extract_review_summary(card: dict) -> tuple[float | None, int | None]:
    """(guest rating out of 10, number of reviews) - locale-safe."""
    for sec in card.get("summarySections") or []:
        rs = _get(sec, "reviewSummary")
        if not isinstance(rs, dict):
            continue
        rating = localized_number(_get(rs, "graphic", "text"))
        if rating is None:
            rating = localized_number(_get(rs, "graphic", "accessibility"))
        if rating is not None and not (0 < rating <= 10):
            rating = None

        n_reviews = None
        for st in rs.get("subtexts") or []:
            txt = _get(st, "shoppingProductTitle", "text") or ""
            digits = re.sub(r"[^\d]", "", txt)
            if digits:
                n_reviews = int(digits)
                break
        if rating is not None or n_reviews is not None:
            return rating, n_reviews
    return None, None


def extract_price(card: dict) -> dict:
    """The lead (current) total-for-stay price, with an explicit basis.

    Expedia marks the current price `role: LEAD` and the struck-through
    was-price `role: STRIKEOUT`. Both enums are locale-independent, so we never
    have to guess which of two numbers on the card is the live one.
    """
    pso = _get(card, "priceSection", "priceSummary", default={}) or {}
    product_summary = _get(card, "priceSection", "productPriceSummary", default={}) or {}

    lead_txt = strike_txt = nightly_txt = None
    product_lead_txt = product_strike_txt = product_nightly_txt = None
    product_texts: list[str] = []
    nights_txt = None
    tax_inclusive = False

    for line in product_summary.get("lines") or []:
        if not isinstance(line, dict):
            continue
        for item in line.get("contents") or []:
            if not isinstance(item, dict):
                continue
            text = _get(item, "text", "text")
            accessibility = _get(item, "text", "accessibility") or ""
            if isinstance(text, str):
                product_texts.append(text)
            is_current = (
                item.get("elementType") == "COACHMARK_ANCHOR"
                or bool(PRICE_CURRENT_RE.search(accessibility))
            )
            if is_current and isinstance(text, str):
                product_lead_txt = product_lead_txt or text
            elif PRICE_PREVIOUS_RE.search(accessibility) and isinstance(text, str):
                product_strike_txt = product_strike_txt or text
            if isinstance(text, str):
                if PRICE_NIGHTLY_RE.search(text):
                    product_nightly_txt = product_nightly_txt or text
                if PRICE_TAX_INCLUSIVE_RE.search(text):
                    tax_inclusive = True

    for msg in pso.get("displayMessages") or []:
        for li in msg.get("lineItems") or []:
            if not isinstance(li, dict):
                continue
            role, state = li.get("role"), li.get("state")
            formatted = _get(li, "price", "formatted")
            value = li.get("value")
            if role == ROLE_LEAD and formatted:
                lead_txt = lead_txt or formatted
            elif role == ROLE_STRIKEOUT and formatted:
                strike_txt = strike_txt or formatted
            elif state == STATE_NIGHTS:
                nights_txt = nights_txt or value
            elif state in (STATE_NIGHTLY, STATE_NIGHTLY_ALT):
                nightly_txt = nightly_txt or (formatted or value)
            elif state == STATE_TAX:
                tax_inclusive = True

    # `options[0]` carries the same lead price without a trailing "total" word.
    opt = _get(pso, "options", 0, default={}) or {}
    opt_lead = _get(opt, "displayPrice", "formatted")
    opt_strike = _get(opt, "strikeOut", "formatted")
    lead_txt = opt_lead or lead_txt or product_lead_txt
    strike_txt = opt_strike or strike_txt or product_strike_txt
    nightly_txt = nightly_txt or product_nightly_txt

    # Nights: prefer the locale-independent BREAKOUT_TYPE_NUMBER_OF_NIGHTS_UNITS
    # message; the en_US storefront omits it, so fall back to `priceMessaging`,
    # which also carries the stay dates ("25 gen - 1 feb") -- a date range must
    # never be read as a night count.
    nights = _first_int(nights_txt, 1, 60)
    if nights is None:
        for pm in pso.get("priceMessaging") or []:
            value = _get(pm, "value")
            if not isinstance(value, str) or DATE_RANGE_RE.search(value):
                continue
            nights = _first_int(value, 1, 60)
            if nights:
                break
    if nights is None:
        for text in product_texts:
            if PRICE_NIGHTS_RE.search(text):
                nights = _first_int(text, 1, 60)
                if nights:
                    break

    amount, currency = parse_money(lead_txt)
    nightly_amount, _ = parse_money(nightly_txt)
    strike_amount, _ = parse_money(strike_txt)

    if amount is None:
        basis = "missing"
    elif nights == config.NIGHTS:
        basis = "labelled_total"
    elif nights is not None:
        basis = f"total_for_{nights}_nights"
    elif nightly_amount and amount >= nightly_amount * config.NIGHTS * 0.6:
        basis = "inferred_total"
    else:
        basis = "unverified_possibly_per_night"

    return {
        "price_raw": amount,
        "currency_raw": currency,
        "price_basis": basis,
        "price_nights_label": nights,
        "price_nightly_raw": nightly_amount,
        "price_strikeout_raw": strike_amount,
        "price_tax_inclusive": bool(tax_inclusive),
    }


def amenity_tokens(card: dict) -> set[str]:
    """Language-neutral amenity slugs Expedia ships in its analytics blobs."""
    tokens: set[str] = set()
    for _, node in walk(card):
        if isinstance(node, str) and "amenities_shown" in node:
            for m in AMENITY_TOKEN_RE.finditer(node):
                for raw in m.group(1).split(","):
                    slug = raw.strip().strip('"').strip()
                    if slug:
                        tokens.add(slug.lower())
    return tokens


def row_from_lodging_card(
    card: dict, analytics_products: dict[str, list[dict]] | None = None
) -> dict | None:
    pid = card.get("id")
    pid = str(pid).strip() if pid is not None else None
    if not pid or not re.fullmatch(r"\d{3,}", pid):
        # Fall back to the card's own deep link rather than to any nested id.
        href = _get(card, "cardLink", "resource", "value") or ""
        m = PROPERTY_ID_RE.search(str(href))
        pid = m.group(1) if m else None
    if not pid:
        return None

    name = _get(card, "headingSection", "heading")
    if not is_valid_hotel_name(name):
        return None

    stars = _get(card, "headingSection", "productRating", "rating")
    try:
        stars = float(stars) if stars is not None else None
    except (TypeError, ValueError):
        stars = None
    if stars is not None and not (0 < stars <= 5):
        stars = None

    rating, n_reviews = extract_review_summary(card)
    tokens = amenity_tokens(card)
    breakfast, breakfast_text = breakfast_evidence_from_card(card)

    row = {
        "property_id": pid,
        "hotel_name": str(name).strip(),
        "stars": stars,
        "stars_expedia_class": stars_expedia_class_from_card(card) if stars is not None else None,
        "rating": rating,
        "n_reviews": n_reviews,
        "latitude": None,
        "longitude": None,
        "breakfast": breakfast,
        "breakfast_text": breakfast_text,
        "free_cancel": matching_free_cancellation(card, analytics_products or {}),
        "amenity_breakfast_available": 1 if "breakfast" in tokens else 0,
        "source": "json",
        **extract_price(card),
    }
    return row


def parse_json_payloads(rundir: Path) -> tuple[list[dict], dict[str, tuple[float, float]]]:
    """Rows from the richest propertySearch block, plus map coordinates."""
    api_dir = rundir / "api"
    if not api_dir.exists():
        return [], {}

    best_rows: dict[str, dict] = {}
    coords: dict[str, tuple[float, float]] = {}
    best_card_count = 0

    for f in sorted(api_dir.glob("*.json")):
        try:
            payload = json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        products = analytics_products_by_id(payload)
        for block in iter_property_search_blocks(payload):
            cards = lodging_cards(block)
            if not cards:
                continue
            coords.update(markers_by_id(block))
            # Expedia re-sends the full result set on each "show more"; keep the
            # union, preferring rows from the largest block seen.
            prefer = len(cards) >= best_card_count
            best_card_count = max(best_card_count, len(cards))
            for card in cards:
                row = row_from_lodging_card(card, products)
                if not row:
                    continue
                row["_file"] = f.name
                pid = row["property_id"]
                current = best_rows.get(pid)
                if current is None or (prefer and row.get("price_raw") is not None):
                    if current is not None:
                        if row.get("breakfast") is None:
                            row["breakfast"] = current.get("breakfast")
                            row["breakfast_text"] = current.get("breakfast_text")
                        if row.get("free_cancel") is None:
                            row["free_cancel"] = current.get("free_cancel")
                    best_rows[pid] = row
                else:
                    if current.get("breakfast") is None and row.get("breakfast") is not None:
                        current["breakfast"] = row["breakfast"]
                        current["breakfast_text"] = row.get("breakfast_text")
                    if current.get("free_cancel") is None and row.get("free_cancel") is not None:
                        current["free_cancel"] = row["free_cancel"]

    return list(best_rows.values()), coords


# ---------------------------------------------------------------------------
# DOM path - explicit offer badges, and a fallback when no payload was captured
# ---------------------------------------------------------------------------
GALLERY_PREFIX_RE = re.compile(
    r"^(?:photo\s+gallery\s+for"
    r"|galleria\s+fotografica\s+per"
    r"|galerie\s+de\s+photos\s+(?:pour|de)"
    r"|fotogalerie\s+(?:f[üu]r|von)"
    r"|more\s+information\s+about"
    r"|maggiori\s+informazioni\s+su"
    r"|plus\s+d.informations\s+sur"
    r"|weitere\s+informationen\s+(?:zu|über))\s*",
    re.I,
)
TRAILING_LINK_RE = re.compile(r",?\s*(?:opens\s+in\s+new\s+tab|si\s+apre\s+in\s+una\s+nuova\s+finestra)$", re.I)


def clean_card_name(text: str | None) -> str | None:
    if not isinstance(text, str):
        return None
    out = GALLERY_PREFIX_RE.sub("", text.strip())
    out = TRAILING_LINK_RE.sub("", out).strip()
    return out or None


def parse_dom(rundir: Path, plat: platforms.Platform | None = None) -> list[dict]:
    html_path = rundir / "page.html"
    if not html_path.exists():
        return []
    from bs4 import BeautifulSoup

    plat = plat or platforms.get(None)
    soup = BeautifulSoup(html_path.read_text(encoding="utf-8", errors="replace"), "lxml")
    pid_re = re.compile(plat.property_id_re, re.I)

    cards: list = []
    for sel in tuple(plat.card_selectors) + ('div[role="listitem"]',):
        try:
            found = soup.select(sel)
        except Exception:  # noqa: BLE001
            continue
        if len(found) > len(cards):
            cards = found

    rows = []
    for card in cards:
        text = " | ".join(s.strip() for s in card.stripped_strings)
        aria = " | ".join(a for a in (el.get("aria-label", "") for el in card.select("[aria-label]")) if a)
        full_text = f"{text} | {aria}"
        if len(text) < 20:
            continue

        pid = None
        for a in card.select("a[href]"):
            if (m := pid_re.search(a.get("href", ""))):
                pid = m.group(1)
                break

        name = None
        for sel in ('[data-stid="content-hotel-title"]', "h3", "h2", "h4"):
            el = card.select_one(sel)
            cand = clean_card_name(el.get_text(strip=True)) if el else None
            if is_valid_hotel_name(cand):
                name = cand
                break
        if not name:
            for a in card.select('a[data-stid="open-product-information"], '
                                 'a[data-stid="open-hotel-information"], a[href*=".h"]'):
                cand = clean_card_name(a.get("aria-label") or a.get_text(strip=True))
                if is_valid_hotel_name(cand):
                    name = cand
                    break
        if not is_valid_hotel_name(name):
            continue

        stars = None
        m = STAR_LABEL_RE.search(full_text) or STAR_SUFFIX_RE.search(full_text)
        if m:
            try:
                val = float(m.group(1).replace(",", "."))
                stars = val if 0 < val <= 5 else None
            except ValueError:
                stars = None

        breakfast, free_cancel = extract_offer_flags(full_text)
        breakfast_text = None
        if breakfast is not None:
            m = (BREAKFAST_INCLUDED_PAT.search(full_text) if breakfast == 1 else
                 BREAKFAST_PAID_PAT.search(full_text) or BREAKFAST_NOT_INCLUDED_PAT.search(full_text))
            breakfast_text = "dom: " + m.group(0) if m else "dom"

        rows.append({
            "property_id": pid,
            "hotel_name": name,
            "stars": stars,
            "rating": None,
            "n_reviews": None,
            "latitude": None,
            "longitude": None,
            "breakfast": breakfast,
            "breakfast_text": breakfast_text,
            "free_cancel": free_cancel,
            "amenity_breakfast_available": None,
            "price_raw": None,
            "currency_raw": None,
            "price_basis": "missing",
            "source": "dom",
            "_card_text": text[:600],
        })
    return rows


# ---------------------------------------------------------------------------
# Merge
# ---------------------------------------------------------------------------
def _key(row: dict) -> str:
    pid = row.get("property_id")
    if pid:
        return str(pid)
    return "name:" + re.sub(r"\W+", "", str(row.get("hotel_name", "")).lower())[:40]


def merge_rows(json_rows: list[dict], dom_rows: list[dict]) -> list[dict]:
    """Prefer payload fields, but let explicit result-card offers take priority."""
    merged: dict[str, dict] = {}
    for row in json_rows:
        merged[_key(row)] = dict(row)

    dom_by_name = {
        re.sub(r"\W+", "", str(r["hotel_name"]).lower())[:40]: r
        for r in dom_rows if r.get("hotel_name")
    }

    for row in dom_rows:
        k = _key(row)
        if k not in merged:
            merged[k] = dict(row)
            continue
        cur = merged[k]
        for field in ("free_cancel", "stars"):
            if cur.get(field) is None and row.get(field) is not None:
                cur[field] = row[field]
        if row.get("breakfast") is not None:
            cur["breakfast"] = row["breakfast"]
            cur["breakfast_text"] = row.get("breakfast_text")
        cur["source"] = "json+dom"

    # A DOM card whose href id differs from the payload id still matches by name.
    for cur in merged.values():
        nk = re.sub(r"\W+", "", str(cur.get("hotel_name", "")).lower())[:40]
        d = dom_by_name.get(nk)
        if not d:
            continue
        for field in ("free_cancel", "stars"):
            if cur.get(field) is None and d.get(field) is not None:
                cur[field] = d[field]
        if d.get("breakfast") is not None:
            cur["breakfast"] = d["breakfast"]
            cur["breakfast_text"] = d.get("breakfast_text")
        if cur.get("source") == "json":
            cur["source"] = "json+dom"

    # A card present only in the DOM is a sponsored placement: Expedia keeps
    # those out of propertySearchListings. Flag them so the hotel sample can
    # exclude paid placements, which are not part of the organic result set.
    for cur in merged.values():
        cur["dom_only_sponsored"] = 1 if cur.get("source") == "dom" else 0

    return list(merged.values())


def parse_run(rundir: Path) -> dict:
    meta_path = rundir / "metadata.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"missing metadata.json in {rundir}")
    meta = read_json(meta_path)
    plat = platforms.get(meta.get("platform_key")) if meta.get("platform_key") \
        else platforms.by_name(meta.get("platform"))

    json_rows, coords = parse_json_payloads(rundir)
    dom_rows = parse_dom(rundir, plat)
    rows = merge_rows(json_rows, dom_rows)

    for r in rows:
        for field in ("breakfast", "free_cancel"):
            value = r.get(field)
            if value is None:
                r[field] = 0
            elif value not in (0, 1):
                raise ValueError(f"{field} for property {r.get('property_id')} is not binary: {value!r}")
        if r.get("latitude") is None:
            pos = coords.get(str(r.get("property_id")))
            if pos:
                r["latitude"], r["longitude"] = pos
        dc, ds = distance_to_landmarks(r.get("latitude"), r.get("longitude"))
        r["distance_center"] = dc
        r["distance_station"] = ds
        r["country_code"] = meta["country_code"]
        r["country_id"] = meta["country_id"]
        r["richer_country"] = meta["richer_country"]
        r["platform"] = meta["platform"]
        r["extraction_time"] = meta["extraction_time"]
        r["final_url"] = meta.get("final_url")
        r["storefront_locale"] = meta.get("locale")

    counts = {
        "json": len(json_rows),
        "dom": len(dom_rows),
        "merged": len(rows),
        "with_price": sum(1 for r in rows if r.get("price_raw") is not None),
        "with_stars": sum(1 for r in rows if r.get("stars") is not None),
        "with_rating": sum(1 for r in rows if r.get("rating") is not None),
        "with_reviews": sum(1 for r in rows if r.get("n_reviews") is not None),
        "with_coords": sum(1 for r in rows if r.get("latitude") is not None),
        "currencies": sorted({r.get("currency_raw") for r in rows if r.get("currency_raw")}),
    }
    log.info("%s: %d json, %d dom -> %d properties | price %d, stars %d, rating %d, "
             "reviews %d, coords %d | currency %s",
             rundir.name, counts["json"], counts["dom"], counts["merged"],
             counts["with_price"], counts["with_stars"], counts["with_rating"],
             counts["with_reviews"], counts["with_coords"], ",".join(counts["currencies"]) or "-")

    out = {"metadata": meta, "rows": rows, "counts": counts}
    write_json(config.INTERIM / f"parsed_{rundir.name}.json", out)
    return out


def inspect(rundir: Path) -> None:
    """Show what the payload actually contains, for the first saved page."""
    for f in sorted((rundir / "api").glob("*.json")):
        try:
            payload = json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        for block in iter_property_search_blocks(payload):
            cards = lodging_cards(block)
            if not cards:
                continue
            print(f"\n=== {f.name}: {len(cards)} LodgingCard(s), "
                  f"{len(markers_by_id(block))} map marker(s) ===")
            card = cards[0]
            print(json.dumps({
                "id": card.get("id"),
                "heading": _get(card, "headingSection", "heading"),
                "productRating": _get(card, "headingSection", "productRating", "rating"),
                "review": extract_review_summary(card),
                "price": extract_price(card),
                "amenities": sorted(amenity_tokens(card))[:10],
            }, ensure_ascii=False, indent=2))
            return
    print("no propertySearch payload found in", rundir)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Parse raw Expedia capture folders.")
    ap.add_argument("--run", type=Path, help="a folder under data/raw/")
    ap.add_argument("--all", action="store_true", help="parse every complete folder under data/raw/")
    ap.add_argument("--inspect", action="store_true", help="dump payload shapes instead of parsing")
    a = ap.parse_args(argv)

    if a.inspect:
        if not a.run:
            ap.error("--inspect needs --run")
        inspect(a.run)
        return 0
    if a.all:
        targets = [p for p in sorted(config.RAW.iterdir())
                   if p.is_dir() and (p / "metadata.json").exists()]
        skipped = [p.name for p in sorted(config.RAW.iterdir())
                   if p.is_dir() and not (p / "metadata.json").exists()]
        if skipped:
            log.warning("skipping %d folder(s) without metadata.json: %s",
                        len(skipped), ", ".join(skipped))
    else:
        targets = [a.run] if a.run else []

    if not targets:
        ap.error("give --run DIR or --all")
    for t in targets:
        parse_run(t)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
