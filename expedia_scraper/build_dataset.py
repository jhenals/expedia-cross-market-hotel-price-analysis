"""
Build the Phase II deliverable: one row per hotel x country, 6 rows per hotel.

Writes:
  data/final/dataset_expedia.csv        <- exact 14 columns mandated by the brief
  data/final/dataset_expedia.xlsx       <- Excel version of the deliverable
  data/final/dataset_expedia_audit.csv  <- deliverable + diagnostic & paired-test flags
  data/final/dataset_expedia_audit.xlsx <- Excel version of the audit dataset
  analysis/dataset_expedia.csv          <- copy for the Stata analysis
  analysis/dataset_expedia.xlsx         <- copy for reference

Usage:
    python -m expedia_scraper.build_dataset
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import pandas as pd

from . import config, fx, platforms
from .build_hotel_list import expedia_class_flag, load_hotels
from .utils import get_logger

log = get_logger("build_dataset")

REQUIRED_COLUMNS = [
    "hotel_id", "hotel_name", "country_id", "richer_country", "price",
    "stars", "rating", "n_reviews", "distance_center", "distance_station",
    "breakfast", "free_cancel", "platform", "extraction_time",
]

AUDIT_EXTRA = [
    "country_code", "property_id", "stars_expedia_class", "price_raw", "currency_raw", "price_basis",
    "price_nights_label", "price_nightly_raw", "price_strikeout_raw",
    "price_tax_inclusive", "storefront_locale", "amenity_breakfast_available",
    "offers_observed", "price_missing", "hotel_unusable_in_paired_test",
    "final_url", "source_run",
]


def _copy_to_analysis(source: Path) -> Path:
    destination = config.ROOT / "analysis" / source.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return destination


def load_parsed(platform_name: str | None = None) -> dict[str, dict]:
    by_country: dict[str, tuple[str, dict]] = {}
    for f in sorted(config.INTERIM.glob("parsed_*.json")):
        payload = json.loads(f.read_text(encoding="utf-8"))
        if platform_name and payload["metadata"].get("platform") != platform_name:
            continue
        cc = payload["metadata"]["country_code"]
        if cc not in by_country or f.name > by_country[cc][0]:
            by_country[cc] = (f.name, payload)
    return {cc: p for cc, (_, p) in by_country.items()}


def _run_phase2_checks(data: pd.DataFrame) -> None:
    """Verify every Phase II requirement from Project Instruction.pdf."""
    n_hotels = data["hotel_id"].nunique()
    rows_per_hotel = data.groupby("hotel_id").size()
    bad_row_counts = int((rows_per_hotel != 6).sum())
    dup_pairs = int(data.duplicated(subset=["hotel_id", "country_id"]).sum())

    static_ok = True
    for col in ("hotel_name", "stars", "rating", "distance_center", "distance_station"):
        nunique = data.groupby("hotel_id")[col].nunique(dropna=False)
        if (nunique > 1).any():
            static_ok = False
            log.error("Phase II FAIL: static column %r varies within a hotel!", col)

    usable = int((data.groupby("hotel_id")["hotel_unusable_in_paired_test"].first() == 0).sum())
    per_night_flags = int((data["price_basis"] == "unverified_possibly_per_night").sum())

    log.info("=== PHASE II COMPLIANCE REPORT ===")
    log.info("Hotels: %d | Total rows: %d | Hotels != 6 rows: %d | Duplicate (hotel, country): %d",
             n_hotels, len(data), bad_row_counts, dup_pairs)
    log.info("Static characteristics invariant across 6 rows: %s", "PASS" if static_ok else "FAIL")
    log.info("Usable in Phase III paired t-test (all 6 prices present): %d / %d hotels", usable, n_hotels)
    if per_night_flags:
        log.warning("Prices flagged 'unverified_possibly_per_night': %d rows (check audit file)", per_night_flags)

    if "currency_raw" in data.columns:
        mix = (data.dropna(subset=["currency_raw"])
                   .groupby(["country_code", "currency_raw"]).size().to_dict())
        log.info("Display currency by country: %s", mix)
        if len({c for _, c in mix}) > 1:
            log.warning("storefronts quoted DIFFERENT currencies; every price is "
                        "converted with the single FX snapshot in %s", fx.SNAPSHOT.name)

    completeness = {c: int(data[c].notna().sum()) for c in REQUIRED_COLUMNS}
    log.info("Non-null counts across %d rows: %s", len(data), completeness)


def _filter_to_complete_price_hotels(data: pd.DataFrame) -> pd.DataFrame:
    if data.empty:
        raise SystemExit("no hotel rows were available to build the dataset")

    coverage = data.groupby("hotel_id").agg(
        country_count=("country_id", "nunique"),
        all_prices_present=("price", lambda prices: prices.notna().all()),
    )
    keep_ids = coverage.index[
        coverage["country_count"].eq(len(config.COUNTRIES))
        & coverage["all_prices_present"]
    ]
    excluded = int(data["hotel_id"].nunique() - len(keep_ids))
    if excluded:
        log.info(
            "excluded %d hotels missing a country observation or price",
            excluded,
        )
    if len(keep_ids) == 0:
        raise SystemExit("no hotels have a price in all six countries")
    return data[data["hotel_id"].isin(keep_ids)].copy()


def build(strict: bool, platform_key: str | None = None) -> pd.DataFrame:
    plat = platforms.get(platform_key)
    hotels = load_hotels()
    snap = fx.load()
    parsed = load_parsed(plat.name)

    missing_countries = [c for c in config.COUNTRIES if c not in parsed]
    if missing_countries:
        msg = f"no parsed capture for: {', '.join(missing_countries)}"
        if strict:
            raise SystemExit(msg + " - parse all six runs first, or pass --allow-incomplete")
        log.warning(msg)

    frames = []
    for cc, country in config.COUNTRIES.items():
        payload = parsed.get(cc)
        if payload is None:
            obs = pd.DataFrame(columns=["property_id"])
            meta = {"extraction_time": None, "final_url": None}
        else:
            obs = pd.DataFrame(payload["rows"])
            meta = payload["metadata"]
            if not obs.empty:
                obs["property_id"] = obs["property_id"].astype(str)
                obs = obs.drop_duplicates(subset=["property_id"], keep="first")

        keep = [c for c in ("property_id", "price_raw", "currency_raw", "price_basis",
                            "price_nights_label", "price_nightly_raw",
                            "price_strikeout_raw", "price_tax_inclusive",
                            "storefront_locale", "amenity_breakfast_available",
                            "breakfast", "free_cancel", "extraction_time", "final_url")
                if c in obs.columns]
        df = hotels.merge(obs[keep] if keep else obs, on="property_id", how="left")

        df["country_code"] = cc
        df["country_id"] = country.country_id
        df["richer_country"] = country.richer
        df["platform"] = plat.name

        for col, default in (("extraction_time", meta.get("extraction_time")),
                             ("final_url", meta.get("final_url"))):
            if col not in df.columns:
                df[col] = default
            else:
                df[col] = df[col].fillna(default)

        for col in ("breakfast", "free_cancel"):
            if col not in df.columns:
                df[col] = pd.NA

        # Record whether an offer-bearing property card was present before
        # encoding missing country observations as the required binary zero.
        if "breakfast" in df.columns or "free_cancel" in df.columns:
            seen = pd.Series(False, index=df.index)
            for col in ("breakfast", "free_cancel"):
                if col in df.columns:
                    seen |= df[col].notna()
            df["offers_observed"] = seen.astype(int)
        else:
            df["offers_observed"] = 0

        for col in ("breakfast", "free_cancel"):
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype("Int64")

        df["price"] = [
            fx.to_eur(a, c, snap)
            for a, c in zip(
                df.get("price_raw", pd.Series([None] * len(df))),
                df.get("currency_raw", pd.Series([None] * len(df))),
            )
        ]
        df["price_missing"] = df["price"].isna().astype(int)
        frames.append(df)

    data = pd.concat(frames, ignore_index=True)

    data = _filter_to_complete_price_hotels(data)

    # Every retained hotel is price-complete across all six countries.
    data["hotel_unusable_in_paired_test"] = data.groupby("hotel_id")["price_missing"].transform("max")
    data = data.sort_values(["hotel_id", "country_id"]).reset_index(drop=True)

    # Audit-only 0/1 flag; also normalises a hotels.csv written before the flag was 0/1.
    data["stars_expedia_class"] = expedia_class_flag(data)

    # Enforce clean dtypes so CSV/Excel have clean integers (no 1.0/0.0 floats)
    for int_col in ("hotel_id", "country_id", "richer_country"):
        data[int_col] = data[int_col].astype(int)
    for nullable_int in ("n_reviews", "breakfast", "free_cancel", "stars_expedia_class",
                         "amenity_breakfast_available", "offers_observed",
                         "price_nights_label"):
        if nullable_int in data.columns:
            data[nullable_int] = pd.to_numeric(data[nullable_int], errors="coerce").round().astype("Int64")

    for col in REQUIRED_COLUMNS:
        if col not in data.columns:
            data[col] = pd.NA

    config.FINAL.mkdir(parents=True, exist_ok=True)
    stem = f"dataset_{plat.key}"
    main_csv = config.FINAL / f"{stem}.csv"
    audit_csv = config.FINAL / f"{stem}_audit.csv"
    main_df = data[REQUIRED_COLUMNS]
    audit_df = data[REQUIRED_COLUMNS + [c for c in AUDIT_EXTRA if c in data.columns]]

    main_df.to_csv(main_csv, index=False)
    audit_df.to_csv(audit_csv, index=False)
    log.info("wrote CSVs -> %s and %s", main_csv, audit_csv)
    analysis_csv = _copy_to_analysis(main_csv)
    log.info("copied Stata input -> %s", analysis_csv)

    try:
        main_xlsx = config.FINAL / f"{stem}.xlsx"
        audit_xlsx = config.FINAL / f"{stem}_audit.xlsx"
        main_df.to_excel(main_xlsx, index=False)
        analysis_xlsx = _copy_to_analysis(main_xlsx)
        audit_df.to_excel(audit_xlsx, index=False)
        log.info("wrote Excel files -> %s and %s", main_xlsx, audit_xlsx)
        log.info("copied Excel deliverable -> %s", analysis_xlsx)
    except ImportError:
        log.warning("openpyxl not installed; skipped .xlsx export (`pip install openpyxl`)")

    _run_phase2_checks(data)
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Merge the six country runs into the final dataset.")
    ap.add_argument("--allow-incomplete", dest="strict", action="store_false", default=True,
                    help="build even if some countries have not been captured yet")
    ap.add_argument("--platform", default=platforms.DEFAULT,
                    help=f"one of {sorted(platforms.PLATFORMS)} (default: {platforms.DEFAULT})")
    a = ap.parse_args(argv)
    build(a.strict, a.platform)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())