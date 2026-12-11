"""
Verify and record a VPN endpoint.

Run this once per country while testing your VPN, and again on collection day
before each save. It appends to data/interim/vpn_checks.csv so you have a
written record of which endpoint was used for which country - the methodology
section of the report needs this, and so does anyone replicating you.

It checks what the IP geolocation databases think. It CANNOT tell you what
Expedia thinks, so the script also prompts you to record that by hand: the
currency and storefront Expedia shows is the ground truth for this experiment.

Usage:
    python -m expedia_scraper.check_vpn --country RO
    python -m expedia_scraper.check_vpn --country RO --note "Proton RO#3 Bucharest"
    python -m expedia_scraper.check_vpn --all-so-far        # show the record
"""
from __future__ import annotations

import argparse
import csv

from . import config
from .utils import detect_egress, get_logger, utc_now_iso

log = get_logger("check_vpn")
LEDGER = config.INTERIM / "vpn_checks.csv"
FIELDS = ["checked_at", "country_wanted", "country_detected", "match", "ip",
          "geo_source", "expedia_loaded", "expedia_currency", "expedia_domain", "note"]


def show() -> int:
    if not LEDGER.exists():
        print(f"no checks recorded yet ({LEDGER})")
        return 0
    rows = list(csv.DictReader(LEDGER.open(encoding="utf-8")))
    print(f"{'when':<22}{'want':<6}{'got':<6}{'ok':<4}{'expedia':<10}{'cur':<6}note")
    for r in rows:
        print(f"{r['checked_at'][:19]:<22}{r['country_wanted']:<6}"
              f"{r['country_detected']:<6}{r['match']:<4}"
              f"{r['expedia_loaded']:<10}{r['expedia_currency']:<6}{r['note']}")
    done = {r["country_wanted"] for r in rows
            if r["match"] == "yes" and r["expedia_loaded"] == "yes"}
    missing = [c for c in config.COUNTRIES if c not in done]
    print(f"\nverified and reachable: {sorted(done) or 'none'}")
    if missing:
        print(f"still to confirm      : {missing}")
    else:
        print("all six countries confirmed - you are clear to collect")
    return 0


def check(country: str, note: str, interactive: bool) -> int:
    country = country.upper()
    if country not in config.COUNTRIES:
        raise SystemExit(f"--country must be one of {sorted(config.COUNTRIES)}")

    info = detect_egress()
    match = info["country"] == country
    log.info("wanted %s, detected %s (ip %s via %s) -> %s",
             country, info["country"], info["ip"], info["source"],
             "MATCH" if match else "MISMATCH")

    loaded = currency = domain = ""
    if interactive:
        print("\nNow open expedia.com in your browser on this connection and")
        print("search Milan, 25 Jan -> 1 Feb 2027, 2 adults, 1 room.\n")
        loaded = (input("  Did the results load? [y/n/blocked] ").strip() or "?")
        if loaded.lower().startswith("y"):
            currency = input("  Which currency is shown? (EUR/HUF/RON/BGN/...) ").strip()
            domain = input("  Which domain ended up in the address bar? ").strip()

    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    new = not LEDGER.exists()
    with LEDGER.open("a", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=FIELDS)
        if new:
            wr.writeheader()
        wr.writerow({
            "checked_at": utc_now_iso(),
            "country_wanted": country,
            "country_detected": info["country"],
            "match": "yes" if match else "NO",
            "ip": info["ip"],
            "geo_source": info["source"],
            "expedia_loaded": "yes" if loaded.lower().startswith("y")
                              else ("blocked" if loaded.lower().startswith("b") else loaded),
            "expedia_currency": currency,
            "expedia_domain": domain,
            "note": note or "",
        })
    log.info("recorded -> %s", LEDGER)
    if not match:
        log.error("ENDPOINT DOES NOT GEOLOCATE TO %s. Do not collect from it.", country)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify and log a VPN endpoint.")
    ap.add_argument("--country", help="IT FR DE HU RO BG")
    ap.add_argument("--note", default="", help="e.g. 'Proton RO#3 Bucharest'")
    ap.add_argument("--all-so-far", action="store_true", help="print the ledger")
    ap.add_argument("--quick", action="store_true", help="skip the Expedia questions")
    a = ap.parse_args(argv)
    if a.all_so_far:
        return show()
    if not a.country:
        ap.error("give --country XX, or --all-so-far")
    return check(a.country, a.note, interactive=not a.quick)


if __name__ == "__main__":
    raise SystemExit(main())
