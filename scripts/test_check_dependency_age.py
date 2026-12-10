import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from check_dependency_age import REGISTRY, verify


class DependencyAgeTests(unittest.TestCase):
    def setUp(self):
        self.cutoff = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
        self.package = {
            "name": "example", "version": "1.0.0", "source": REGISTRY, "checksum": "hash"
        }
        self.record = {"cksum": "hash", "yanked": False, "pubtime": "2026-12-03T12:00:00Z"}

    def test_accepts_release_at_cutoff(self):
        with patch("check_dependency_age.registry_record", return_value=self.record):
            verify(self.package, self.cutoff)

    def test_rejects_recent_yanked_and_checksum_mismatch(self):
        for changes, message in [
            ({"pubtime": "2026-12-03T12:00:01Z"}, "less than seven days"),
            ({"yanked": True}, "yanked"),
            ({"cksum": "another hash"}, "checksum differs"),
        ]:
            with self.subTest(changes=changes), patch(
                "check_dependency_age.registry_record", return_value=self.record | changes
            ):
                with self.assertRaisesRegex(ValueError, message):
                    verify(self.package, self.cutoff)

    def test_uses_registry_api_if_index_has_no_publication_timestamp(self):
        self.record.pop("pubtime")
        with patch("check_dependency_age.registry_record", return_value=self.record), patch(
            "check_dependency_age.fetch",
            return_value=b'{"version":{"created_at":"2026-12-03T11:00:00Z"}}',
        ) as fetch:
            verify(self.package, self.cutoff)
        fetch.assert_called_once_with("https://crates.io/api/v1/crates/example/1.0.0")
