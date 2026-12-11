import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from expedia_scraper import config
from expedia_scraper.validate import REQUIRED_COLUMNS, validate


class PriceEvidenceValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.dataset_path = Path(self.temp_dir.name) / "dataset.csv"
        self.audit_path = Path(self.temp_dir.name) / "audit.csv"
        self.rows = []

        for country_code, country in config.COUNTRIES.items():
            self.rows.append(
                {
                    "hotel_id": 1,
                    "hotel_name": "Hotel Example",
                    "country_id": country.country_id,
                    "richer_country": country.richer,
                    "price": 1200.0,
                    "stars": 4.0,
                    "rating": 8.5,
                    "n_reviews": 100,
                    "distance_center": 1.0,
                    "distance_station": 1.0,
                    "breakfast": 0,
                    "free_cancel": 0,
                    "platform": "Expedia.com",
                    "extraction_time": "2026-12-11T12:00:00+00:00",
                    "country_code": country_code,
                    "price_raw": 1200.0,
                    "currency_raw": "EUR",
                    "price_basis": "labelled_total",
                    "price_nights_label": 7,
                    "price_tax_inclusive": True,
                    "hotel_unusable_in_paired_test": 0,
                }
            )

    def _validate_rows(self):
        data = pd.DataFrame(self.rows)
        data[REQUIRED_COLUMNS].to_csv(self.dataset_path, index=False)
        data.to_csv(self.audit_path, index=False)
        snapshot = {"date": "2026-12-11", "units_per_eur": {"EUR": 1.0}}
        with (
            patch("expedia_scraper.validate.fx.load", return_value=snapshot),
            patch(
                "expedia_scraper.validate.fx.to_eur",
                side_effect=lambda amount, currency, snap: (
                    None if pd.isna(amount) else float(amount)
                ),
            ),
        ):
            return validate(self.dataset_path, self.audit_path)

    def test_recorded_prices_pass_price_evidence_checks(self):
        report = str(self._validate_rows())

        self.assertIn("[PASS] every included hotel has a price in all 6 countries", report)
        self.assertIn("[PASS] all recorded prices include taxes and fees", report)
        self.assertIn("[PASS] all prices are labelled totals for 7 nights", report)

    def test_missing_prices_fail_but_missing_static_values_are_allowed(self):
        for row in self.rows:
            row["stars"] = None
            row["rating"] = None
            row["n_reviews"] = None
            row["distance_center"] = None
            row["distance_station"] = None
        self.rows[-1]["price"] = None
        self.rows[-1]["price_raw"] = None
        self.rows[-1]["currency_raw"] = None
        self.rows[-1]["price_basis"] = "missing"
        self.rows[-1]["price_nights_label"] = None
        self.rows[-1]["price_tax_inclusive"] = None
        self.rows[-1]["hotel_unusable_in_paired_test"] = 1

        report = str(self._validate_rows())

        self.assertIn("[FAIL] every included hotel has a price in all 6 countries", report)
        self.assertIn("[PASS] missing Duomo distances are retained as blank", report)

    def test_recorded_price_without_seven_night_label_still_fails(self):
        self.rows[0]["price_basis"] = "total_for_5_nights"
        self.rows[0]["price_nights_label"] = 5

        report = str(self._validate_rows())

        self.assertIn("[FAIL] all prices are labelled totals for 7 nights", report)
if __name__ == "__main__":
    unittest.main()
