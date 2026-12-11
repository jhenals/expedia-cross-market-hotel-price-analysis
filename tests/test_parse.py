import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from expedia_scraper.parse import (
    analytics_products_by_id,
    breakfast_flag_from_card,
    extract_offer_flags,
    extract_price,
    matching_free_cancellation,
    parse_dom,
    parse_run,
)


class ExtractPriceTests(unittest.TestCase):
    def test_extracts_current_stay_total_from_english_product_summary(self):
        card = {
            "priceSection": {
                "productPriceSummary": {
                    "lines": [
                        {"contents": [{"text": {"text": "$181 nightly"}}]},
                        {
                            "contents": [
                                {
                                    "text": {
                                        "text": "$1,870",
                                        "accessibility": "The previous price was $1,870",
                                    }
                                },
                                {
                                    "elementType": "COACHMARK_ANCHOR",
                                    "text": {
                                        "text": "$1,544 total",
                                        "accessibility": "The current price is $1,544 total",
                                    },
                                },
                            ]
                        },
                        {
                            "contents": [
                                {"text": {"text": "Total with taxes and fees"}}
                            ]
                        },
                    ]
                },
                "priceSummary": {
                    "priceMessaging": [{"value": "for 7 nights"}],
                },
            }
        }

        result = extract_price(card)

        self.assertEqual(result["price_raw"], 1544)
        self.assertEqual(result["currency_raw"], "USD")
        self.assertEqual(result["price_basis"], "labelled_total")
        self.assertEqual(result["price_nights_label"], 7)
        self.assertEqual(result["price_nightly_raw"], 181)
        self.assertEqual(result["price_strikeout_raw"], 1870)
        self.assertTrue(result["price_tax_inclusive"])

    def test_extracts_localized_european_product_summary(self):
        card = {
            "priceSection": {
                "productPriceSummary": {
                    "lines": [
                        {
                            "contents": [
                                {
                                    "elementType": "COACHMARK_ANCHOR",
                                    "text": {
                                        "text": "1.559\u00a0\u20ac",
                                        "accessibility": "Il prezzo attuale \u00e8 1.559\u00a0\u20ac",
                                    },
                                }
                            ]
                        },
                        {"contents": [{"text": {"text": "per 7 notti, 1 camera"}}]},
                        {"contents": [{"text": {"text": "223\u00a0\u20ac a notte"}}]},
                        {"contents": [{"text": {"text": "tasse e oneri inclusi"}}]},
                    ]
                },
                "priceSummary": {},
            }
        }

        result = extract_price(card)

        self.assertEqual(result["price_raw"], 1559)
        self.assertEqual(result["currency_raw"], "EUR")
        self.assertEqual(result["price_basis"], "labelled_total")
        self.assertEqual(result["price_nights_label"], 7)
        self.assertEqual(result["price_nightly_raw"], 223)
        self.assertTrue(result["price_tax_inclusive"])


class ExtractOfferFlagsTests(unittest.TestCase):
    def test_explicit_offer_and_restriction_become_dummies(self):
        self.assertEqual(
            extract_offer_flags("Breakfast included. Fully refundable."),
            (1, 1),
        )
        self.assertEqual(
            extract_offer_flags("Breakfast for a fee. Non-refundable."),
            (0, 0),
        )
        self.assertEqual(
            extract_offer_flags("Breakfast not included. No free cancellation."),
            (0, 0),
        )
        self.assertEqual(
            extract_offer_flags("Breakfast included. Refundable rate."),
            (1, None),
        )
        self.assertEqual(
            extract_offer_flags("Enti\u00e8rement remboursable."),
            (None, 1),
        )
        self.assertEqual(
            extract_offer_flags("Voll erstattungsf\u00e4hig."),
            (None, 1),
        )

    def test_unstated_offers_remain_missing(self):
        self.assertEqual(
            extract_offer_flags("Hotel restaurant and fitness center."),
            (None, None),
        )

    def test_free_breakfast_api_amenity_is_positive(self):
        card = {
            "headingSection": {
                "amenities": [
                    {"icon": {"id": "free_breakfast"}, "text": "Breakfast included"}
                ]
            }
        }

        self.assertEqual(breakfast_flag_from_card(card), 1)

    def test_api_cancellation_flag_is_used_only_for_matching_displayed_price(self):
        card = {
            "id": "12345",
            "priceSection": {
                "productPriceSummary": {
                    "lines": [
                        {
                            "contents": [
                                {
                                    "elementType": "COACHMARK_ANCHOR",
                                    "text": {
                                        "text": "516 €",
                                        "accessibility": "Le prix actuel est de 516 €",
                                    },
                                }
                            ]
                        },
                        {"contents": [{"text": {"text": "pour 7 nuits, 1 chambre"}}]},
                    ]
                }
            },
        }
        payload = {
            "extensions": {
                "contexts": [
                    {
                        "data": {
                            "products": [
                                {
                                    "productId": "12345",
                                    "freeCancellationBool": True,
                                    "pricing": {
                                        "currencyDisplayed": "EUR",
                                        "priceDisplayed": 515.9,
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        }

        self.assertEqual(
            matching_free_cancellation(card, analytics_products_by_id(payload)),
            1,
        )

        payload["extensions"]["contexts"][0]["data"]["products"][0]["pricing"][
            "priceDisplayed"
        ] = 600
        self.assertIsNone(
            matching_free_cancellation(card, analytics_products_by_id(payload))
        )

    def test_dom_reads_explicit_offer_badges_on_the_property_card(self):
        html = """
        <div data-stid="lodging-card-responsive">
          <a href="https://www.expedia.com/Hotel-Information?hotelId=12345">Hotel</a>
          <h3 data-stid="content-hotel-title">Hotel Example</h3>
          <span>Breakfast included</span>
          <span>Fully refundable</span>
          <div data-stid="product-price-summary"><span>$500 total</span></div>
        </div>
        """
        with TemporaryDirectory() as temp_dir:
            page = Path(temp_dir) / "page.html"
            page.write_text(html, encoding="utf-8")

            rows = parse_dom(Path(temp_dir))

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["breakfast"], 1)
        self.assertEqual(rows[0]["free_cancel"], 1)

    def test_parse_run_encodes_unstated_offers_as_zero(self):
        html = """
        <div data-stid="lodging-card-responsive">
          <a href="https://www.expedia.com/Hotel-Information?hotelId=12345">Hotel page</a>
          <h3 data-stid="content-hotel-title">Hotel Example</h3>
          <span>$500 total for 7 nights</span>
        </div>
        """
        with TemporaryDirectory() as temp_dir:
            run_dir = Path(temp_dir) / "run"
            run_dir.mkdir()
            interim_dir = Path(temp_dir) / "interim"
            interim_dir.mkdir()
            (run_dir / "page.html").write_text(html, encoding="utf-8")
            (run_dir / "metadata.json").write_text(
                json.dumps(
                    {
                        "platform": "Expedia.com",
                        "country_code": "IT",
                        "country_id": 1,
                        "richer_country": 1,
                        "extraction_time": "2026-12-10T19:24:41+00:00",
                        "locale": "en-US",
                    }
                ),
                encoding="utf-8",
            )

            with patch("expedia_scraper.parse.config.INTERIM", interim_dir):
                result = parse_run(run_dir)

        self.assertEqual(result["rows"][0]["breakfast"], 0)
        self.assertEqual(result["rows"][0]["free_cancel"], 0)


if __name__ == "__main__":
    unittest.main()
