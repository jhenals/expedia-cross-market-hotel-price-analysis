import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from expedia_scraper import build_hotel_list


class SingleRunBuildTests(unittest.TestCase):
    def test_incomplete_price_candidate_is_replaced_before_target_limit(self):
        rows = [
            {
                "property_id": "incomplete",
                "hotel_name": "Incomplete Hotel",
                "stars": 5,
                "rating": 9,
                "n_reviews": 500,
                "latitude": 45.4642,
                "longitude": 9.1919,
                "source": "dom",
                "price_raw": 100,
                "currency_raw": "EUR",
            },
            {
                "property_id": "replacement",
                "hotel_name": "Replacement Hotel",
                "stars": 3,
                "rating": 8,
                "n_reviews": 50,
                "latitude": 45.4642,
                "longitude": 9.1919,
                "source": "json",
                "price_raw": 100,
                "currency_raw": "EUR",
            },
        ]
        parsed_by_cc = {}
        for country_code in ("IT", "FR", "DE", "HU", "RO", "BG"):
            country_rows = [dict(row) for row in rows if
                            not (row["property_id"] == "incomplete" and country_code == "BG")]
            parsed_by_cc[country_code] = {"rows": country_rows}

        with TemporaryDirectory() as temp_dir:
            hotels_csv = Path(temp_dir) / "hotels.csv"
            with (
                patch.object(build_hotel_list, "HOTELS_CSV", hotels_csv),
                patch.object(
                    build_hotel_list,
                    "parse_run",
                    return_value={"rows": rows, "metadata": {"platform": "Expedia.com"}},
                ),
                patch.object(
                    build_hotel_list,
                    "_load_latest_parsed",
                    return_value=parsed_by_cc,
                ),
            ):
                result = build_hotel_list.build(
                    Path("pilot"), target=1, require_price=True, geocode=False, force=False
                )

        self.assertEqual(result["property_id"].tolist(), ["replacement"])

    def test_missing_hotel_details_are_kept(self):
        rows = [
            {
                "property_id": "incomplete",
                "hotel_name": "Incomplete Hotel",
                "stars": 5,
                "rating": 9,
                "n_reviews": None,
                "latitude": 45.4642,
                "longitude": 9.1919,
                "source": "json",
                "price_raw": 100,
                "currency_raw": "EUR",
            },
            {
                "property_id": "replacement",
                "hotel_name": "Replacement Hotel",
                "stars": 3,
                "rating": 8,
                "n_reviews": 50,
                "latitude": 45.4642,
                "longitude": 9.1919,
                "source": "json",
                "price_raw": 100,
                "currency_raw": "EUR",
            },
        ]
        parsed_by_cc = {
            country_code: {"rows": [dict(row) for row in rows]}
            for country_code in ("IT", "FR", "DE", "HU", "RO", "BG")
        }

        with TemporaryDirectory() as temp_dir:
            hotels_csv = Path(temp_dir) / "hotels.csv"
            with (
                patch.object(build_hotel_list, "HOTELS_CSV", hotels_csv),
                patch.object(
                    build_hotel_list,
                    "parse_run",
                    return_value={"rows": rows, "metadata": {"platform": "Expedia.com"}},
                ),
                patch.object(
                    build_hotel_list,
                    "_load_latest_parsed",
                    return_value=parsed_by_cc,
                ),
            ):
                result = build_hotel_list.build(
                    Path("pilot"), target=2, require_price=True, geocode=False, force=False
                )

        self.assertEqual(set(result["property_id"]), {"incomplete", "replacement"})
        self.assertTrue(pd.isna(result.loc[result["property_id"] == "incomplete", "n_reviews"]).all())

    def test_build_keeps_complete_price_hotels_without_coordinates_or_inside_radius(self):
        rows = [
            {
                "property_id": "inside",
                "hotel_name": "Central Hotel",
                "stars": 4,
                "rating": 8,
                "n_reviews": 100,
                "latitude": 45.4642,
                "longitude": 9.1919,
                "source": "json",
                "price_raw": 100,
                "currency_raw": "EUR",
            },
            {
                "property_id": "outside",
                "hotel_name": "Airport Hotel",
                "stars": 4,
                "rating": 8,
                "n_reviews": 100,
                "latitude": 45.583544,
                "longitude": 8.722679,
                "source": "json",
                "price_raw": 100,
                "currency_raw": "EUR",
            },
            {
                "property_id": "no_distance",
                "hotel_name": "No Distance Hotel",
                "stars": 3,
                "rating": 7,
                "n_reviews": 20,
                "latitude": None,
                "longitude": None,
                "source": "json",
                "price_raw": 100,
                "currency_raw": "EUR",
            },
            {
                "property_id": "incomplete",
                "hotel_name": "Incomplete Hotel",
                "stars": 3,
                "rating": 8,
                "n_reviews": 50,
                "latitude": 45.4642,
                "longitude": 9.1919,
                "source": "json",
                "price_raw": 100,
                "currency_raw": "EUR",
            },
        ]
        parsed_by_cc = {}
        for country_code in ("IT", "FR", "DE", "HU", "RO", "BG"):
            country_rows = [dict(row) for row in rows if
                            not (row["property_id"] == "incomplete" and country_code == "BG")]
            parsed_by_cc[country_code] = {"rows": country_rows}

        with TemporaryDirectory() as temp_dir:
            hotels_csv = Path(temp_dir) / "hotels.csv"
            with (
                patch.object(build_hotel_list, "HOTELS_CSV", hotels_csv),
                patch.object(
                    build_hotel_list,
                    "parse_run",
                    return_value={"rows": rows, "metadata": {"platform": "Expedia.com"}},
                ),
                patch.object(
                    build_hotel_list,
                    "_load_latest_parsed",
                    return_value=parsed_by_cc,
                ),
            ):
                result = build_hotel_list.build(
                    Path("pilot"), target=4, require_price=True, geocode=False, force=False
                )

        self.assertEqual(set(result["property_id"]), {"inside", "outside", "no_distance"})
        self.assertTrue(pd.isna(result.loc[result["property_id"] == "no_distance", "distance_center"]).all())


if __name__ == "__main__":
    unittest.main()
