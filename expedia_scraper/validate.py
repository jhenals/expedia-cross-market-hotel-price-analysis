"""
Phase II integrity checks, run on the audit dataset before any Stata work.

Implements the checklist in the brief, plus three guards of our own:
  - the timing rule (all six extractions on the same day)
  - price plausibility (catches a per-night figure recorded as a stay total)
  - country_id / richer_country coding

Usage:
    python -m expedia_scraper.validate
Exit code is 1 if any FAIL is reported.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from . import config, fx, platforms

# The brief does not cap hotel prices; allow valid luxury stay totals up to EUR 10,000.
PLAUSIBLE_EUR = (150.0, 10000.0)
STATIC = ["stars", "rating", "distance_center", "distance_station"]

REQUIRED_COLUMNS = [
    "hotel_id", "hotel_name", "country_id", "richer_country", "price",
    "stars", "rating", "n_reviews", "distance_center", "distance_station",
    "breakfast", "free_cancel", "platform", "extraction_time",
]


class Report:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.failed = False

    def add(self, ok: bool, label: str, detail: str = "", hard: bool = True) -> None:
        tag = "PASS" if ok else ("FAIL" if hard else "WARN")
        if not ok and hard:
            self.failed = True
        self.lines.append(f"[{tag}] {label}" + (f"\n        {detail}" if detail else ""))

    def __str__(self) -> str:
        return "\n".join(self.lines)


def validate(main_csv: Path, audit_csv: Path) -> Report:
    r = Report()
    df = pd.read_csv(main_csv)
    audit = pd.read_csv(audit_csv) if audit_csv.exists() else df.copy()

    # --- column contract -------------------------------------------------
    r.add(list(df.columns) == REQUIRED_COLUMNS,
          "column names and order match the brief exactly",
          f"got: {list(df.columns)}")

    for column in ("hotel_name", "platform"):
        missing = df[column].isna() | df[column].astype(str).str.strip().eq("")
        r.add(not missing.any(), f"'{column}' is present for every row",
              f"{int(missing.sum())} blank values")

    for column in ("breakfast", "free_cancel"):
        values = pd.to_numeric(df[column], errors="coerce")
        invalid = values.isna() | ~values.isin((0, 1))
        r.add(not invalid.any(), f"'{column}' contains only 0 or 1 (no blanks)",
              f"{int(invalid.sum())} blank or invalid values")

    stars = pd.to_numeric(df["stars"], errors="coerce")
    invalid_stars = stars.notna() & ~stars.between(1, 5)
    r.add(not invalid_stars.any(), "stars are between 1 and 5 or blank",
          f"{int(invalid_stars.sum())} invalid values")

    rating = pd.to_numeric(df["rating"], errors="coerce")
    invalid_ratings = rating.notna() & ~rating.between(0, 10)
    r.add(not invalid_ratings.any(), "ratings are between 0 and 10 or blank",
          f"{int(invalid_ratings.sum())} invalid values")

    reviews = pd.to_numeric(df["n_reviews"], errors="coerce")
    invalid_reviews = reviews.notna() & (reviews < 0)
    r.add(not invalid_reviews.any(), "review counts are non-negative or blank",
          f"{int(invalid_reviews.sum())} invalid values")

    # --- 6 rows per hotel ------------------------------------------------
    counts = df.groupby("hotel_id").size()
    bad = counts[counts != 6]
    r.add(bad.empty, "every hotel has exactly 6 rows",
          f"{len(bad)} hotels with wrong row count, e.g. {bad.head(5).to_dict()}")
    n_hotels = int(df["hotel_id"].nunique())
    r.add(100 <= n_hotels <= 150, "hotel sample contains 100-150 hotels",
          f"found {n_hotels} distinct hotels")

    # --- static characteristics constant within hotel --------------------
    for col in STATIC:
        if col not in df.columns:
            continue
        nun = df.groupby("hotel_id")[col].nunique(dropna=False)
        bad = nun[nun > 1]
        r.add(bad.empty, f"'{col}' identical across a hotel's 6 rows",
              f"{len(bad)} hotels vary, e.g. ids {list(bad.index[:5])}")

    # --- duplicates ------------------------------------------------------
    dup_rows = df.duplicated().sum()
    r.add(dup_rows == 0, "no fully duplicated rows", f"{dup_rows} duplicates")
    dup_keys = df.duplicated(subset=["hotel_id", "country_id"]).sum()
    r.add(dup_keys == 0, "hotel_id x country_id is unique", f"{dup_keys} duplicate keys")

    # --- country coding --------------------------------------------------
    expected = {c.country_id: c.richer for c in config.COUNTRIES.values()}
    mism = df[df["country_id"].map(expected) != df["richer_country"]]
    r.add(mism.empty, "richer_country matches country_id", f"{len(mism)} rows mismatched")
    got_ids = sorted(df["country_id"].dropna().unique().tolist())
    r.add(got_ids == [1, 2, 3, 4, 5, 6], "all six country_id values present", f"got {got_ids}")

    # --- prices ----------------------------------------------------------
    price = pd.to_numeric(df["price"], errors="coerce")
    n_missing = int(price.isna().sum())
    r.add(n_missing == 0, "every included hotel has a price in all 6 countries",
          f"{n_missing} rows have a missing price")

    implausible = df[price.notna() & ((price < PLAUSIBLE_EUR[0]) | (price > PLAUSIBLE_EUR[1]))]
    r.add(implausible.empty,
          f"all prices within a plausible EUR range for 7 nights {PLAUSIBLE_EUR}",
          f"{len(implausible)} rows outside; a value near 1/7 of its neighbours is a "
          f"per-night figure. e.g. hotel_ids {implausible['hotel_id'].head(5).tolist()}",
          hard=False)

    price_column = "price_raw" if "price_raw" in audit.columns else "price"
    recorded_price = pd.to_numeric(audit[price_column], errors="coerce").notna()

    if "price_basis" in audit.columns:
        basis = audit["price_basis"].value_counts(dropna=False).to_dict()
        basis_labels = audit["price_basis"].astype(str)
        explicit_total = basis_labels.eq("labelled_total") | basis_labels.str.fullmatch(
            r"total_for_\d+_nights"
        )
        unverified = int((recorded_price & ~explicit_total).sum())
        r.add(unverified == 0,
              "every price was explicitly labelled a stay total by the platform",
              f"{unverified} recorded prices lack explicit stay-total evidence; "
              f"basis breakdown: {basis}", hard=False)

    if "price_tax_inclusive" in audit.columns:
        tax_inclusive = audit["price_tax_inclusive"].astype(str).str.strip().str.lower().isin(
            ("true", "1")
        )
        recorded_tax_flags = tax_inclusive[recorded_price]
        r.add(recorded_price.any() and recorded_tax_flags.all(),
              "all recorded prices include taxes and fees",
              f"{int((~recorded_tax_flags).sum())} of {int(recorded_price.sum())} "
              "recorded prices are false or unverified")
    if {"price_nights_label", "price_basis"}.issubset(audit.columns):
        nights = pd.to_numeric(audit["price_nights_label"], errors="coerce")
        stay_total = audit["price_basis"].eq("labelled_total")
        valid_stay = stay_total & nights.eq(config.NIGHTS)
        recorded_stay = valid_stay[recorded_price]
        r.add(recorded_price.any() and recorded_stay.all(),
              f"all prices are labelled totals for {config.NIGHTS} nights",
              f"{int((~recorded_stay).sum())} of {int(recorded_price.sum())} "
              "recorded prices do not verify the full stay")

    if "currency_raw" in audit.columns:
        curs = audit["currency_raw"].dropna().unique().tolist()
        r.add(True, f"native currencies seen: {curs} (all converted via the FX snapshot)",
              hard=False)
        snapshot = fx.load()
        ts = pd.to_datetime(df["extraction_time"], errors="coerce", utc=True)
        extraction_days = sorted({d.isoformat() for d in ts.dt.date.dropna()})
        snapshot_day = str(snapshot.get("date", ""))
        r.add(extraction_days == [snapshot_day],
              "FX snapshot date matches the extraction date",
              f"snapshot {snapshot_day}; extraction dates {extraction_days}")

        if {"price_raw", "currency_raw", "price"}.issubset(audit.columns):
            expected_eur = pd.Series(
                [
                    fx.to_eur(amount, currency, snapshot)
                    for amount, currency in zip(audit["price_raw"], audit["currency_raw"])
                ],
                index=audit.index,
                dtype="float64",
            )
            actual_eur = pd.to_numeric(audit["price"], errors="coerce")
            mismatched = (
                expected_eur.isna().ne(actual_eur.isna())
                | (expected_eur.notna() & actual_eur.notna()
                   & ((expected_eur - actual_eur).abs() > 0.01))
            )
            r.add(not mismatched.any(),
                  "EUR prices match native prices converted with the dated FX snapshot",
                  f"{int(mismatched.sum())} rows differ")

    # --- paired-test usability -------------------------------------------
    if "hotel_unusable_in_paired_test" in audit.columns:
        per_hotel = audit.groupby("hotel_id")["hotel_unusable_in_paired_test"].first()
        usable = int((per_hotel == 0).sum())
        r.add(usable >= 100,
              f"{usable} hotels have a price in all 6 countries (usable in the paired t-test)",
              "the brief asks for 100-150 hotels; below 100 the paired test gets thin",
              hard=False)

    # --- timing rule -----------------------------------------------------
    ts = pd.to_datetime(df["extraction_time"], errors="coerce", utc=True)
    days = ts.dt.date.dropna().unique().tolist()
    r.add(len(days) <= 1,
          "all six extractions carried out on the same day (timing rule)",
          f"found {len(days)} distinct dates: {days}. Prices move over time, so a "
          f"cross-day run confounds country with date.")
    if len(ts.dropna()):
        span_h = (ts.max() - ts.min()).total_seconds() / 3600
        r.add(span_h <= 8, f"extraction window spans {span_h:.1f} h",
              "keep all six runs inside one morning or afternoon", hard=False)

    # --- distances sanity ------------------------------------------------
    dc = pd.to_numeric(df["distance_center"], errors="coerce")
    missing_distances = int(dc.isna().sum())
    r.add(True, "missing Duomo distances are retained as blank",
          f"{missing_distances} blank values", hard=False)
    far = df[dc.notna() & (dc > config.MAX_CENTER_DISTANCE_KM)]
    r.add(far.empty, f"reported Duomo distances are within {config.MAX_CENTER_DISTANCE_KM:g} km",
          f"{len(far)} known distances are outside the radius", hard=False)

    return r


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate the Phase II dataset.")
    ap.add_argument("--platform", default=platforms.DEFAULT,
                    help=f"one of {sorted(platforms.PLATFORMS)} (default: {platforms.DEFAULT})")
    ap.add_argument("--dataset", type=Path, default=None)
    ap.add_argument("--audit", type=Path, default=None)
    a = ap.parse_args(argv)
    stem = f"dataset_{platforms.get(a.platform).key}"
    dataset = a.dataset or config.FINAL / f"{stem}.csv"
    audit = a.audit or config.FINAL / f"{stem}_audit.csv"
    r = validate(dataset, audit)
    text = f"Validation report for {dataset}\n{'=' * 70}\n{r}\n"
    print(text)
    (config.FINAL / "validation_report.txt").write_text(text, encoding="utf-8")
    return 1 if r.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
