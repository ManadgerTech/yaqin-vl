"""Smoke tests for the Yaqin Verification Layer."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from yaqin_vl import Store, content_fingerprint, normalize_arabic  # noqa: E402


class NormalizationTests(unittest.TestCase):
    def test_diacritics_and_alef_variants(self):
        self.assertEqual(normalize_arabic("أَخْبَار"), normalize_arabic("اخبار"))

    def test_ta_marbuta_and_ya(self):
        self.assertEqual(normalize_arabic("مدرسة"), normalize_arabic("مدرسه"))
        self.assertEqual(normalize_arabic("مصطفى"), normalize_arabic("مصطفي"))

    def test_fingerprint_is_stable(self):
        self.assertEqual(
            content_fingerprint("نصٌّ عربي"),
            content_fingerprint("نص عربي"),
        )


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.add_source("origin.ma", "Origin", owner="Origin SARL", trust="primary")

    def tearDown(self):
        self.store.close()

    def test_source_is_public(self):
        sources = self.store.list_sources()
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["trust"], "primary")

    def test_unknown_source_rejected(self):
        with self.assertRaises(KeyError):
            self.store.add_item("https://nope.ma/a", "nope.ma", "t", "body")


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.add_source("origin.ma", "Origin", trust="primary")
        self.store.add_source("copy.ma", "Copy", trust="unrated")

    def tearDown(self):
        self.store.close()

    def test_chain_points_to_earliest(self):
        first = self.store.add_item(
            "https://origin.ma/a", "origin.ma", "خبر", "نص الخبر الأصلي",
            published_at="2026-12-01T08:00:00+00:00",
        )
        second = self.store.add_item(
            "https://copy.ma/b", "copy.ma", "خبر", "نص الخبر الأصلي",
            published_at="2026-12-01T09:00:00+00:00",
        )
        record = self.store.provenance("https://copy.ma/b")
        self.assertIsNotNone(record)
        self.assertEqual(record["origin"]["url"], "https://origin.ma/a")
        self.assertEqual(len(record["chain"]), 2)
        self.assertEqual(record["chain"][0]["url"], "https://copy.ma/b")
        self.assertNotEqual(first, second)

    def test_untracked_url_returns_none(self):
        self.assertIsNone(self.store.provenance("https://unknown.ma/x"))


class ClaimAndCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.add_source("origin.ma", "Origin", trust="primary")
        self.store.add_item("https://origin.ma/a", "origin.ma", "خبر", "نص")
        self.claim_id = self.store.add_claim("ادعاء قابل للتحقق")

    def tearDown(self):
        self.store.close()

    def test_claim_link_roundtrip(self):
        self.store.link_claim(self.claim_id, "https://origin.ma/a", note="first check")
        record = self.store.claim_record(self.claim_id)
        self.assertEqual(len(record["sources"]), 1)
        self.assertEqual(record["sources"][0]["domain"], "origin.ma")

    def test_corrections_feed(self):
        self.store.add_correction("https://origin.ma/a", "correction", "title fixed")
        feed = self.store.corrections_feed()
        self.assertEqual(len(feed), 1)
        self.assertEqual(feed[0]["kind"], "correction")
        self.assertIn("correction", json.dumps(feed))

    def test_bad_correction_kind_rejected(self):
        with self.assertRaises(ValueError):
            self.store.add_correction("https://origin.ma/a", "opinion")


if __name__ == "__main__":
    unittest.main()
