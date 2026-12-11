import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from expedia_scraper import build_dataset


class CompletePriceFilterTests(unittest.TestCase):
    def test_keeps_missing_static_values_but_drops_incomplete_price_coverage(self):
        rows = []
        for hotel_id in (1, 2, 3):
            country_ids = range(1, 6) if hotel_id == 3 else range(1, 7)
            for country_id in country_ids:
                price = None if hotel_id == 2 and country_id == 6 else 100.0
                rows.append(
                    {
                        "hotel_id": hotel_id,
                        "country_id": country_id,
                        "price": price,
                        "stars": None if hotel_id == 1 else 4,
                        "rating": None if hotel_id == 1 else 8.5,
                        "n_reviews": None if hotel_id == 1 else 100,
                        "distance_center": None if hotel_id == 1 else 1.0,
                    }
                )

        result = build_dataset._filter_to_complete_price_hotels(pd.DataFrame(rows))

        self.assertEqual(result["hotel_id"].unique().tolist(), [1])
        self.assertTrue(result[["stars", "rating", "n_reviews", "distance_center"]].isna().all().all())


class ExpediaClassFlagTests(unittest.TestCase):
    def test_flag_is_zero_one_and_zero_when_stars_blank(self):
        df = pd.DataFrame({
            "stars": [3.0, 4.0, None, None],
            "stars_expedia_class": [1, 0, None, 1],
        })
        flag = build_dataset.expedia_class_flag(df)
        self.assertEqual(flag.tolist(), [1, 0, 0, 0])

    def test_missing_flag_column_defaults_to_zero(self):
        flag = build_dataset.expedia_class_flag(pd.DataFrame({"stars": [3.0, None]}))
        self.assertEqual(flag.tolist(), [0, 0])


class AnalysisCopyTests(unittest.TestCase):
    def test_copies_deliverable_into_analysis_directory(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "data" / "final" / "dataset_expedia.csv"
            source.parent.mkdir(parents=True)
            source.write_text("hotel_id\n1\n", encoding="utf-8")

            with patch.object(build_dataset.config, "ROOT", root):
                destination = build_dataset._copy_to_analysis(source)

            self.assertEqual(destination, root / "analysis" / source.name)
            self.assertEqual(destination.read_text(encoding="utf-8"), "hotel_id\n1\n")


if __name__ == "__main__":
    unittest.main()
