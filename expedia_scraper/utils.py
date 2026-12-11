"""Shared helpers: geodesy, politeness, block detection, VPN verification."""
from __future__ import annotations

import json
import logging
import math
import random
import re
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import config


def get_logger(name: str, logfile: Path | None = None) -> logging.Logger:
    log = logging.getLogger(name)
    if log.handlers:
        return log
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    log.addHandler(sh)
    if logfile is not None:
        logfile.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(logfile, encoding="utf-8")
        fh.setFormatter(fmt)
        log.addHandler(fh)
    return log


def utc_now_iso() -> str:
    """Extraction timestamp. UTC with offset, so the 6 runs are comparable."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def polite_sleep(lo: float = config.DELAY_MIN_S, hi: float = config.DELAY_MAX_S) -> None:
    time.sleep(random.uniform(lo, hi))


EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km between two WGS84 points."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def distance_to_landmarks(lat: float | None, lon: float | None) -> tuple[float | None, float | None]:
    """(km to Duomo, km to Milano Centrale). None if coordinates are missing."""
    if lat is None or lon is None:
        return None, None
    return (
        round(haversine_km(lat, lon, *config.DUOMO), 3),
        round(haversine_km(lat, lon, *config.MILANO_CENTRALE), 3),
    )


class BlockedError(RuntimeError):
    """Raised when the platform signals it does not want to be scraped."""


def looks_blocked(page_text: str) -> str | None:
    """Return the matched block signal, or None."""
    low = page_text.lower()
    for sig in config.BLOCK_SIGNALS:
        if sig in low:
            return sig
    return None


IP_ENDPOINTS = (
    ("https://ipinfo.io/json", "country"),
    ("https://ipapi.co/json/", "country_code"),
    ("https://api.country.is/", "country"),
)


def detect_egress(timeout: float = 15.0) -> dict:
    """Ask public endpoints which country our IP appears to be in."""
    errors = []
    for url, key in IP_ENDPOINTS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                payload = json.loads(r.read().decode("utf-8", "replace"))
            cc = str(payload.get(key, "")).upper()[:2]
            if len(cc) == 2:
                return {"country": cc, "ip": payload.get("ip"), "source": url}
            errors.append(f"{url}: no '{key}' in response")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url}: {exc}")
    raise RuntimeError("could not determine egress country: " + "; ".join(errors))


def assert_egress_country(expected: str, *, allow_override: bool = False) -> dict:
    """Abort unless the VPN really is in `expected`."""
    info = detect_egress()
    if info["country"] != expected.upper():
        msg = (
            f"VPN MISMATCH: you asked for {expected.upper()} but this machine "
            f"appears to be in {info['country']} (ip {info['ip']}, via {info['source']}). "
            "Reconnect the VPN and try again."
        )
        if not allow_override:
            raise RuntimeError(msg)
        print("WARNING: " + msg)
    return info


# Order matters: the first symbol found in the string wins, so the
# multi-character codes are checked before the bare symbols they contain.
CURRENCY_SYMBOLS = (
    ("EUR", "EUR"), ("USD", "USD"), ("GBP", "GBP"),
    ("HUF", "HUF"), ("RON", "RON"), ("BGN", "BGN"), ("CHF", "CHF"),
    ("\u20ac", "EUR"), ("US$", "USD"), ("$", "USD"), ("\u00a3", "GBP"),
    ("Ft", "HUF"), ("lei", "RON"), ("\u043b\u0432", "BGN"),
)

# Every space-like character Expedia uses as a thousands separator:
# ordinary space, NO-BREAK SPACE, NARROW NO-BREAK SPACE, THIN SPACE.
_SEPS = " \u00a0\u202f\u2009"
_AMOUNT_RE = re.compile(
    r"(?<![\d.,])"
    r"(\d{1,3}(?:[.,%s]\d{3})+|\d+)"
    r"(?:[.,](\d{1,2}))?"
    r"(?![\d])" % re.escape(_SEPS)
)


def detect_currency(text: str | None) -> str | None:
    """ISO code for the currency symbol or code shown in `text`."""
    if not isinstance(text, str) or not text:
        return None
    best: tuple[int, str] | None = None
    for sym, code in CURRENCY_SYMBOLS:
        i = text.find(sym)
        if i >= 0 and (best is None or i < best[0]):
            best = (i, code)
    return best[1] if best else None


def localized_number(text: str | None) -> float | None:
    """Read a single number written in any European convention.

    "8,2" -> 8.2 | "8.2" -> 8.2 | "1.826" -> 1826 | "1 826" -> 1826
    | "2,758" -> 2758 | "8,2 su 10" -> 8.2
    Disambiguation is by group length: a trailing group of exactly three
    digits is a thousands separator, one or two digits is a decimal.
    """
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    m = _AMOUNT_RE.search(s.replace("\u00a0", " "))
    if not m:
        return None
    whole = re.sub(r"[.,%s]" % re.escape(_SEPS), "", m.group(1))
    frac = m.group(2)
    try:
        value = float(whole)
    except ValueError:
        return None
    if frac:
        value += float(frac) / (10 ** len(frac))
    return value


def parse_money(text: str | None) -> tuple[float | None, str | None]:
    """(amount, ISO currency) from a displayed price such as "1 135 \u20ac" or "$1,061 total"."""
    if not text:
        return None, None
    return localized_number(text), detect_currency(str(text))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))