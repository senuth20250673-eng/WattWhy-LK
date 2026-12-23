import unittest
from datetime import datetime, timedelta

from dashboard import find_openings


def at(seconds):
    return datetime(2026, 12, 23, 9) + timedelta(seconds=seconds)


class FridgeDoorTest(unittest.TestCase):
    def test_opening_and_closing(self):
        changes = [(at(0), False, None), (at(30), True, at(20)), (at(45), False, at(40))]
        self.assertEqual(find_openings(changes, at(100)), [(at(30), at(45))])

    def test_still_open(self):
        self.assertEqual(find_openings([(at(0), True, None)], at(50)), [(at(0), at(50))])

    def test_missing_readings_end_an_opening_at_the_last_one_seen(self):
        changes = [(at(0), True, None), (at(900), False, at(10))]
        self.assertEqual(find_openings(changes, at(950)), [(at(0), at(10))])


if __name__ == "__main__":
    unittest.main()
