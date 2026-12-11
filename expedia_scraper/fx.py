"""
Exchange-rate snapshot.

Takes ONE snapshot on scraping day and converts all currencies to EUR.
Includes the official BGN/EUR peg (1.95583) as a fallback.

Usage:
    python -m expedia_scraper.fx
    python -m expedia_scraper.fx --manual HUF=392.5 RON=5.08
"""
from __future__ import annotations

import argparse
import json
import urllib.request
from datetime import date

from . import config
from .utils import get_logger, write_json

log = get_logger("fx")

NEEDED = ("HUF", "RON", "BGN", "USD", "GBP", "CHF", "PLN", "CZK")
FIXED_FALLBACKS = {"EUR": 1.0, "BGN": 1.95583}
SNAPSHOT = config.INTERIM / "fx_snapshot.json"
ENDPOINT = "https://api.frankfurter.app/latest?from=EUR&to=" + ",".join(NEEDED)


def fetch() -> dict:
    req = urllib.request.Request(ENDPOINT, headers={"User-Agent": "curl/8"})
    with urllib.request.urlopen(req, timeout=20) as r:
        payload = json.loads(r.read().decode("utf-8"))
    rates = {**FIXED_FALLBACKS, **{k: float(v) for k, v in payload["rates"].items()}}
    return {
        "base": "EUR",
        "date": payload.get("date", date.today().isoformat()),
        "source": ENDPOINT,
        "units_per_eur": rates,
    }


def load() -> dict:
    if not SNAPSHOT.exists():
        raise SystemExit(
            f"No FX snapshot at {SNAPSHOT}. Run `python -m expedia_scraper.fx` first."
        )
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    for k, v in FIXED_FALLBACKS.items():
        snap.setdefault("units_per_eur", {}).setdefault(k, v)
    return snap


def to_eur(amount, currency, snap: dict, *, default_currency: str | None = None) -> float | None:
    """Convert to EUR with the day's snapshot.

    An unknown currency returns None rather than silently assuming EUR. The
    Eastern storefronts quote USD while the Western ones quote EUR, so a
    missing-currency fallback of "EUR" would understate the conversion and
    manufacture an apparent East/West price gap of roughly the USD/EUR rate.
    Pass `default_currency` explicitly if a run is known to have one.
    """
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return None
    if amount != amount or amount <= 0:
        return None

    cur = currency if isinstance(currency, str) and currency.strip() else default_currency
    if not isinstance(cur, str) or not cur.strip():
        log.warning("no currency for amount %s - not converted", amount)
        return None
    cur = cur.strip().upper()
    rate = snap.get("units_per_eur", {}).get(cur)
    if rate is None or rate == 0:
        log.warning("no FX rate for %s - not converted", cur)
        return None
    return round(amount / rate, 2)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Save an EUR exchange-rate snapshot.")
    ap.add_argument("--manual", nargs="*", default=None,
                    help="CODE=units_per_eur pairs, used if the API is unreachable")
    a = ap.parse_args(argv)
    if a.manual:
        rates = dict(FIXED_FALLBACKS)
        for pair in a.manual:
            code, _, val = pair.partition("=")
            rates[code.upper()] = float(val)
        snap = {"base": "EUR", "date": date.today().isoformat(),
                "source": "manual", "units_per_eur": rates}
    else:
        snap = fetch()
    write_json(SNAPSHOT, snap)
    log.info("saved FX snapshot for %s: %s", snap["date"], snap["units_per_eur"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())