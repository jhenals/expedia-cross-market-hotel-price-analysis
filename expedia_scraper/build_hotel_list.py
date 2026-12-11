"""
Freeze the 100-150 hotel sample with static characteristics and distances.

Modes:
  1. --from-all (recommended after scraping all 6 countries): ranks hotels by
     how many of the 6 countries they appear in (maximizing paired t-test sample),
     consolidates static metadata across runs, and optionally geocodes missing
     coordinates. Hotels are selected by complete prices in all six countries;
     missing static fields and distances are preserved.
  2. --run <dir>: starts from one capture folder and applies the same
     all-country price requirement.

Usage:
    python -m expedia_scraper.build_hotel_list --from-all --geocode --force
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

from . import config, platforms
from .parse import is_valid_hotel_name, parse_run
from .utils import distance_to_landmarks, get_logger

log = get_logger("hotel_list")

HOTELS_CSV = config.FINAL / "hotels.csv"
GEOCODE_CACHE = config.INTERIM / "geocode_cache.json"

# Milan metro bounding box to prevent wrong-city geocoding matches
MILAN_LAT_RANGE = (45.30, 45.65)
MILAN_LON_RANGE = (8.95, 9.45)

STATIC_COLS = [
    "hotel_id", "property_id", "hotel_name", "stars", "stars_expedia_class", "rating",
    "n_reviews", "latitude", "longitude", "distance_center",
    "distance_station", "source_run",
]


def _load_latest_parsed(platform_name: str) -> dict[str, dict]:
    by_cc: dict[str, tuple[str, dict]] = {}
    for f in sorted(config.INTERIM.glob("parsed_*.json")):
        payload = json.loads(f.read_text(encoding="utf-8"))
        if payload["metadata"].get("platform") != platform_name:
            continue
        cc = payload["metadata"]["country_code"]
        if cc not in by_cc or f.name > by_cc[cc][0]:
            by_cc[cc] = (f.name, payload)
    return {cc: p for cc, (_, p) in by_cc.items()}


def _complete_price_property_ids(parsed_by_cc: dict[str, dict]) -> set[str]:
    missing = sorted(set(config.COUNTRIES) - set(parsed_by_cc))
    if missing:
        raise SystemExit(
            "complete-price sampling requires parsed captures for all six countries; "
            f"missing: {', '.join(missing)}"
        )

    observations = []
    for cc in config.COUNTRIES:
        rows = pd.DataFrame(parsed_by_cc[cc].get("rows", []))
        if not {"property_id", "price_raw", "currency_raw"}.issubset(rows.columns):
            continue
        prices = pd.to_numeric(rows["price_raw"], errors="coerce")
        currencies = rows["currency_raw"].astype("string").str.strip()
        has_price = (
            rows["property_id"].notna()
            & prices.gt(0)
            & currencies.notna()
            & currencies.ne("")
        )
        if has_price.any():
            observations.append(
                pd.DataFrame(
                    {
                        "property_id": rows.loc[has_price, "property_id"].astype(str),
                        "country_code": cc,
                    }
                )
            )

    if not observations:
        return set()
    price_counts = pd.concat(observations).groupby("property_id")["country_code"].nunique()
    return set(price_counts[price_counts == len(config.COUNTRIES)].index)


def _recompute_distances(df: pd.DataFrame) -> pd.DataFrame:
    """Haversine distances from the consolidated coordinates."""
    for col in ("distance_center", "distance_station"):
        if col not in df.columns:
            df[col] = None
    for idx, row in df.iterrows():
        lat, lon = row.get("latitude"), row.get("longitude")
        if pd.notna(lat) and pd.notna(lon):
            dc, ds = distance_to_landmarks(float(lat), float(lon))
            df.at[idx, "distance_center"] = dc
            df.at[idx, "distance_station"] = ds
    return df


def _geocode_missing(df: pd.DataFrame) -> pd.DataFrame:
    cache: dict[str, list[float] | None] = {}
    if GEOCODE_CACHE.exists():
        try:
            cache = json.loads(GEOCODE_CACHE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            cache = {}

    filled = 0
    for idx, row in df.iterrows():
        lat, lon = row.get("latitude"), row.get("longitude")
        if pd.notna(lat) and pd.notna(lon):
            dc, ds = distance_to_landmarks(float(lat), float(lon))
            df.at[idx, "distance_center"] = dc
            df.at[idx, "distance_station"] = ds
            continue

        name = str(row["hotel_name"]).strip()
        if name in cache:
            coords = cache[name]
        else:
            coords = None
            q = urllib.parse.quote(f"{name}, Milan, Italy")
            url = f"https://nominatim.openstreetmap.org/search?q={q}&format=json&limit=1"
            req = urllib.request.Request(url, headers={"User-Agent": "unical-digital-markets-project/1.0"})
            try:
                res = json.loads(urllib.request.urlopen(req, timeout=10).read().decode("utf-8"))
                if res:
                    c_lat, c_lon = float(res[0]["lat"]), float(res[0]["lon"])
                    if (MILAN_LAT_RANGE[0] <= c_lat <= MILAN_LAT_RANGE[1] and
                            MILAN_LON_RANGE[0] <= c_lon <= MILAN_LON_RANGE[1]):
                        coords = [c_lat, c_lon]
            except Exception as exc:  # noqa: BLE001
                log.warning("geocode failed for %r: %s", name, exc)
            cache[name] = coords
            time.sleep(1.05)  # Nominatim 1 req/sec policy

        if coords:
            dc, ds = distance_to_landmarks(coords[0], coords[1])
            df.at[idx, "latitude"] = coords[0]
            df.at[idx, "longitude"] = coords[1]
            df.at[idx, "distance_center"] = dc
            df.at[idx, "distance_station"] = ds
            filled += 1

    GEOCODE_CACHE.parent.mkdir(parents=True, exist_ok=True)
    GEOCODE_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("geocoded %d hotels; total with distances: %d of %d",
             filled, int(df["distance_center"].notna().sum()), len(df))
    return df


def build_from_all(target: int, require_price: bool, geocode: bool, force: bool,
                   platform_key: str | None = None) -> pd.DataFrame:
    if HOTELS_CSV.exists() and not force:
        raise SystemExit(f"{HOTELS_CSV} already exists. Pass --force to rebuild.")

    plat = platforms.get(platform_key)
    parsed_by_cc = _load_latest_parsed(plat.name)
    if not parsed_by_cc:
        raise SystemExit("no parsed files in data/interim/ - run `parse --all` first")
    complete_price_ids = _complete_price_property_ids(parsed_by_cc)

    all_rows = []
    for cc, payload in parsed_by_cc.items():
        for order_idx, r in enumerate(payload["rows"]):
            row = dict(r)
            row["_cc"] = cc
            row["_order"] = order_idx
            all_rows.append(row)

    raw_df = pd.DataFrame(all_rows)
    raw_df = raw_df[
        raw_df["property_id"].notna() & raw_df["hotel_name"].apply(is_valid_hotel_name)
    ].copy()
    raw_df["property_id"] = raw_df["property_id"].astype(str)

    # Paid placements are not part of the organic result set and are not
    # comparable across countries, so they never enter the frozen sample.
    if "dom_only_sponsored" in raw_df.columns:
        sponsored = raw_df.groupby("property_id")["dom_only_sponsored"].transform("min").fillna(0)
        n_sponsored = int((sponsored == 1).groupby(raw_df["property_id"]).first().sum())
        raw_df = raw_df[sponsored != 1]
        if n_sponsored:
            log.info("excluded %d sponsored-only placement(s) from the sample", n_sponsored)

    if require_price:
        raw_df = raw_df[raw_df["price_raw"].notna()]

    # Count in how many distinct countries each property_id appears
    cc_counts = raw_df.groupby("property_id")["_cc"].nunique().rename("_n_countries")

    # Consolidate static features across all runs. Rows are ordered by how much
    # they actually carry, so `first_valid` below takes the richest observation
    # of each hotel. `stars` only exists on the it_IT / fr_FR storefronts and
    # coordinates only come from the result map, so consolidating ACROSS runs is
    # what makes these columns complete for every hotel.
    raw_df["_is_dom"] = raw_df["source"].astype(str).str.contains("dom").astype(int)
    _static = [c for c in ("stars", "rating", "n_reviews", "latitude", "longitude") if c in raw_df.columns]
    raw_df["_rich"] = raw_df[_static].notna().sum(axis=1)
    raw_df = raw_df.sort_values(by=["_rich", "_order"], ascending=[False, True])

    def first_valid(s: pd.Series):
        valid = s.dropna()
        return valid.iloc[0] if not valid.empty else None

    # 1 when the star category shown is Expedia's own classification ("fornita
    # dal nostro sistema di classificazione") rather than an official rating.
    if "stars_expedia_class" not in raw_df.columns:
        raw_df["stars_expedia_class"] = None
    raw_df["stars_expedia_class"] = pd.to_numeric(
        raw_df["stars_expedia_class"].where(raw_df["stars"].notna()), errors="coerce"
    )

    grouped = raw_df.groupby("property_id", sort=False).agg({
        "hotel_name": first_valid,
        "stars": first_valid,
        "stars_expedia_class": "max",
        "rating": first_valid,
        "n_reviews": first_valid,
        "latitude": first_valid,
        "longitude": first_valid,
        "distance_center": first_valid,
        "distance_station": first_valid,
        "_is_dom": "max",
        "_order": "min",
    }).reset_index()

    grouped = grouped.merge(cc_counts, on="property_id", how="left")
    grouped = _recompute_distances(grouped)
    opt_cols = ["latitude", "longitude", "rating", "stars", "n_reviews"]
    grouped["_completeness"] = grouped[opt_cols].notna().sum(axis=1)

    # Prioritize hotels present in all 6 countries, verified on DOM, richest metadata
    grouped = grouped.sort_values(
        by=["_n_countries", "_is_dom", "_completeness", "_order"],
        ascending=[False, False, False, True],
    )

    log.info(
        "across %d countries (%s): %d unique properties; %d present in all %d countries",
        len(parsed_by_cc), ",".join(sorted(parsed_by_cc)),
        len(grouped), int((grouped["_n_countries"] == len(parsed_by_cc)).sum()), len(parsed_by_cc),
    )

    before_complete_filter = len(grouped)
    grouped = grouped[
        grouped["property_id"].astype(str).isin(complete_price_ids)
    ].reset_index(drop=True)
    log.info(
        "%d of %d eligible properties have prices in all six countries",
        len(grouped),
        before_complete_filter,
    )
    df = grouped.head(target).reset_index(drop=True)
    df["hotel_id"] = range(1, len(df) + 1)
    df["source_run"] = "multi_country_" + "_".join(sorted(parsed_by_cc))

    if geocode:
        df = _geocode_missing(df)

    df["stars_expedia_class"] = expedia_class_flag(df)
    out = df[[c for c in STATIC_COLS if c in df.columns]].copy()
    HOTELS_CSV.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(HOTELS_CSV, index=False)
    log.info("froze %d hotels -> %s (stars %d, rating %d, reviews %d, distances %d)",
             len(out), HOTELS_CSV,
             int(out["stars"].notna().sum()) if "stars" in out else 0,
             int(out["rating"].notna().sum()) if "rating" in out else 0,
             int(out["n_reviews"].notna().sum()) if "n_reviews" in out else 0,
             int(out["distance_center"].notna().sum()) if "distance_center" in out else 0)
    return out


def build(rundir: Path, target: int, require_price: bool, geocode: bool, force: bool) -> pd.DataFrame:
    if HOTELS_CSV.exists() and not force:
        raise SystemExit(f"{HOTELS_CSV} already exists. Pass --force to rebuild.")
    parsed = parse_run(rundir)
    parsed_by_cc = _load_latest_parsed(parsed["metadata"]["platform"])
    complete_price_ids = _complete_price_property_ids(parsed_by_cc)
    df = pd.DataFrame(parsed["rows"])
    if df.empty:
        raise SystemExit("parser found no properties")

    before = len(df)
    df = df[df["property_id"].notna() & df["hotel_name"].apply(is_valid_hotel_name)].copy()
    if require_price:
        df = df[df["price_raw"].notna()]
    df = df.drop_duplicates(subset=["property_id"], keep="first")

    df = _recompute_distances(df)
    if geocode:
        df = _geocode_missing(df)
        df = _recompute_distances(df)

    optional_cols = [c for c in ("latitude", "longitude", "rating", "stars") if c in df.columns]
    df["_has_dom"] = df["source"].astype(str).str.contains("dom").astype(int)
    df["_completeness"] = df[optional_cols].notna().sum(axis=1)
    df["_orig_order"] = range(len(df))
    df = df.sort_values(by=["_has_dom", "_completeness", "_orig_order"], ascending=[False, False, True])

    log.info("%d properties parsed -> %d unique usable properties", before, len(df))
    before_complete_filter = len(df)
    df = df[df["property_id"].astype(str).isin(complete_price_ids)].reset_index(drop=True)
    log.info(
        "%d of %d eligible properties have prices in all six countries",
        len(df),
        before_complete_filter,
    )
    df = df.head(target).reset_index(drop=True)
    df["hotel_id"] = range(1, len(df) + 1)
    df["source_run"] = rundir.name

    df["stars_expedia_class"] = expedia_class_flag(df)
    out = df[[c for c in STATIC_COLS if c in df.columns]].copy()
    HOTELS_CSV.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(HOTELS_CSV, index=False)
    log.info("froze %d hotels -> %s", len(out), HOTELS_CSV)
    return out


def expedia_class_flag(df: pd.DataFrame) -> pd.Series:
    """0/1 flag: 1 when `stars` is Expedia's own classification ("fornita dal
    nostro sistema di classificazione") instead of an official rating, 0 when
    the rating is official or the hotel shows no star category at all (then
    `stars` stays blank)."""
    flag = df["stars_expedia_class"] if "stars_expedia_class" in df else pd.Series(index=df.index, dtype=float)
    stars = df["stars"] if "stars" in df else pd.Series(index=df.index, dtype=float)
    return pd.to_numeric(flag, errors="coerce").where(stars.notna()).fillna(0).astype(int)


def load_hotels() -> pd.DataFrame:
    if not HOTELS_CSV.exists():
        raise SystemExit(f"{HOTELS_CSV} not found - run build_hotel_list first")
    return pd.read_csv(HOTELS_CSV, dtype={"property_id": str})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Freeze the 100-150 hotel sample.")
    ap.add_argument("--run", type=Path, help="single pilot capture folder under data/raw/")
    ap.add_argument("--from-all", action="store_true",
                    help="select top hotels maximizing overlap across all parsed countries")
    ap.add_argument("--target", type=int, default=config.TARGET_HOTELS)
    ap.add_argument("--require-price", action="store_true", default=True)
    ap.add_argument("--no-require-price", dest="require_price", action="store_false")
    ap.add_argument("--geocode", action="store_true",
                    help="fill missing lat/lon via OpenStreetMap and compute Duomo/Centrale distances")
    ap.add_argument("--platform", default=platforms.DEFAULT)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)

    if a.from_all:
        df = build_from_all(a.target, a.require_price, a.geocode, a.force, a.platform)
    elif a.run:
        df = build(a.run, a.target, a.require_price, a.geocode, a.force)
    else:
        ap.error("specify --from-all or --run DIR")

    print(df.head(10).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())