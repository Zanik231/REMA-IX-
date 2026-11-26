import unittest
from unittest.mock import MagicMock

from rema_parser.database import ListingReferences
from rema_parser.export import db_export_row
from rema_parser.records import STATUS_FOUND


class AddressCoordinatesTests(unittest.TestCase):
    def references(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = (42,)
        references = ListingReferences(cursor, {})
        references._lookup = MagicMock(return_value=1)
        return references, cursor

    def test_coordinates_added_after_address_was_cached(self):
        references, cursor = self.references()
        record = {'street': 'Мира', 'house_number': '1'}
        self.assertEqual(references._address(record), 42)
        cursor.reset_mock()
        self.assertEqual(references._address(dict(record, latitude=56.5, longitude=84.9)), 42)
        cursor.execute.assert_called_once()
        self.assertEqual(cursor.execute.call_args.args[1], (56.5, 84.9, 42, 56.5, 84.9))

    def test_missing_partial_or_invalid_pair_does_not_replace_saved_point(self):
        for latitude, longitude in [(None, None), (56.5, None), (None, 84.9),
                                    (91, 84.9), (56.5, 181), ('nan', 84.9)]:
            with self.subTest(latitude=latitude, longitude=longitude):
                references, cursor = self.references()
                references._address({})
                cursor.reset_mock()
                references._address({'latitude': latitude, 'longitude': longitude})
                cursor.execute.assert_not_called()

    def test_zero_is_a_valid_coordinate(self):
        references, cursor = self.references()
        references._address({'latitude': 0, 'longitude': 0})
        self.assertEqual(cursor.execute.call_args.args[1], (0, 0, 42, 0, 0))

    def test_listing_export_contains_coordinates(self):
        row = db_export_row({'check_status': STATUS_FOUND, 'latitude': 56.5, 'longitude': 84.9})
        self.assertEqual(row['address.latitude'], 56.5)
        self.assertEqual(row['address.longitude'], 84.9)
