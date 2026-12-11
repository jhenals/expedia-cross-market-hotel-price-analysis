import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from expedia_scraper import build_dataset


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
