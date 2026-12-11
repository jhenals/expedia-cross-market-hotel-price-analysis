import unittest

import pandas as pd

from expedia_scraper.build_hotel_list import _filter_to_center_radius


class CenterRadiusTests(unittest.TestCase):
    def test_only_known_distances_within_radius_are_kept(self):
        hotels = pd.DataFrame(
            {
                "property_id": ["inside", "on_limit", "outside", "unknown"],
                "distance_center": [29.9, 30.0, 30.001, None],
            }
        )

        result = _filter_to_center_radius(hotels)

        self.assertEqual(result["property_id"].tolist(), ["inside", "on_limit"])


if __name__ == "__main__":
    unittest.main()
