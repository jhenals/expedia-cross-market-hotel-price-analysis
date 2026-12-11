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
    merge_rows,
    parse_dom,
    parse_run,
    stars_expedia_class_from_card,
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

    def test_included_and_paid_breakfast_labels_cover_all_storefront_languages(self):
        included_labels = (
            "Breakfast included",
            "Petit déjeuner inclus",
            "Frühstück inklusive",
            "Colazione inclusa",
            "Reggeli az árban",
            "Micul dejun este inclus",
            "Закуска е включена",
        )
        paid_labels = (
            "Breakfast for a fee",
            "Petit déjeuner payant",
            "Frühstück gegen Gebühr",
            "Colazione a pagamento",
            "Reggeli felár ellenében",
            "Mic dejun contra cost",
            "Закуска срещу заплащане",
        )

        for label in included_labels:
            with self.subTest(label=label):
                self.assertEqual(extract_offer_flags(label)[0], 1)
        for label in paid_labels:
            with self.subTest(label=label):
                self.assertEqual(extract_offer_flags(label)[0], 0)

    def test_free_breakfast_api_amenity_is_positive(self):
        card = {
            "headingSection": {
                "amenities": [
                    {"icon": {"id": "free_breakfast"}, "text": "Breakfast included"}
                ]
            }
        }

        self.assertEqual(breakfast_flag_from_card(card), 1)

    def test_paid_breakfast_text_overrides_generic_free_breakfast_icon(self):
        card = {
            "headingSection": {
                "amenities": [
                    {
                        "icon": {
                            "id": "free_breakfast",
                            "description": "Petit déjeuner payant",
                        },
                        "text": "Petit déjeuner payant",
                    }
                ]
            }
        }

        self.assertEqual(breakfast_flag_from_card(card), 0)

    def test_breakfast_icon_without_inclusion_text_is_not_positive(self):
        card = {
            "headingSection": {
                "amenities": [{"icon": {"id": "free_breakfast"}, "text": ""}]
            }
        }

        self.assertIsNone(breakfast_flag_from_card(card))

    def test_explicit_dom_breakfast_label_overrides_property_amenity(self):
        merged = merge_rows(
            [
                {
                    "property_id": "12345",
                    "hotel_name": "Hotel Example",
                    "breakfast": 0,
                    "source": "json",
                }
            ],
            [
                {
                    "property_id": "12345",
                    "hotel_name": "Hotel Example",
                    "breakfast": 1,
                    "source": "dom",
                }
            ],
        )

        self.assertEqual(merged[0]["breakfast"], 1)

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

    def test_dom_reads_french_included_breakfast_badge(self):
        html = """
        <div data-stid="lodging-card-responsive">
          <a href="https://www.expedia.fr/Hotel-Information?hotelId=12345">Hotel</a>
          <h3 data-stid="content-hotel-title">Hotel Example</h3>
          <span>Petit déjeuner inclus</span>
          <span>1 200 € total</span>
        </div>
        """
        with TemporaryDirectory() as temp_dir:
            page = Path(temp_dir) / "page.html"
            page.write_text(html, encoding="utf-8")

            rows = parse_dom(Path(temp_dir))

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["breakfast"], 1)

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


def _ranked_card(*amenities, rating=None, disclaimer=None):
    tnl = [{"key": "AMENITIES_ML_RANKING_V1", "value": json.dumps([
        {"icon": {"id": icon, "description": text}, "stylizedText": {"text": text}}
        for icon, text in amenities
    ])}]
    if disclaimer:
        tnl.append({"key": "DUAL_STAR_RATING_MORE_INFO_DISCLAIMER_DATA",
                    "value": json.dumps({"description": disclaimer})})
    heading = {"amenities": [], "tnlFields": tnl}
    if rating is not None:
        heading["productRating"] = {"rating": rating}
    return {"headingSection": heading}


class StorefrontBreakfastWordingTests(unittest.TestCase):
    def test_ranked_amenity_wording_from_every_storefront(self):
        cases = {
            "Colazione buffet incl.": 1, "Colazione incl.": 1,
            "Colazione a buffet gratuita": 1, "Colazione a pagamento": 0,
            "Fr\u00fchst\u00fcck inkl.": 1, "Buffet inkl.": 1,
            "Kostenloses Fr\u00fchst\u00fcck": 1, "Fr\u00fchst\u00fcck gegen Geb\u00fchr": 0,
            "Breakfast incl": 1, "Buffet incl": 1, "Free buffet breakfast": 1,
            "Breakfast for a fee": 0,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                card = _ranked_card(("free_breakfast", text))
                self.assertEqual(breakfast_flag_from_card(card), expected)

    def test_available_only_wording_is_not_included(self):
        for text in ("Veggie options", "Colazione disponibile", "Breakfast available",
                     "Petit d\u00e9jeuner disponible"):
            with self.subTest(text=text):
                self.assertIsNone(breakfast_flag_from_card(_ranked_card(("free_breakfast", text))))

    def test_buffet_incl_needs_breakfast_icon(self):
        self.assertIsNone(breakfast_flag_from_card(_ranked_card(("spa", "Buffet incl"))))


class StarClassificationTests(unittest.TestCase):
    def test_expedia_own_classification_is_flagged(self):
        card = _ranked_card(rating=3.0, disclaimer=(
            "La classificazione della struttura, fornita dal nostro sistema di "
            "classificazione, si basa sulla tipologia, sulle dotazioni e sui servizi della stessa."))
        self.assertEqual(stars_expedia_class_from_card(card), 1)

    def test_official_rating_is_not_flagged(self):
        card = _ranked_card(rating=4.0, disclaimer=(
            "La classificazione in stelle ufficiale di questa struttura \u00e8 stata "
            "fornita da the local rating authority."))
        self.assertEqual(stars_expedia_class_from_card(card), 0)

    def test_no_star_category_gives_none(self):
        self.assertIsNone(stars_expedia_class_from_card(_ranked_card()))


if __name__ == "__main__":
    unittest.main()
