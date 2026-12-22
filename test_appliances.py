"""Checks appliance detection on made-up homes, never on real readings."""
import unittest
from datetime import datetime, timedelta, timezone

from appliances import find_runs
from sample_data import meter_readings, sample_home

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def detect(truth, days=1, seed=5):
    return find_runs(meter_readings(START, days, truth, seed))


def minutes(run):
    return (run.end - run.start).total_seconds() / 60


class ApplianceTest(unittest.TestCase):
    def test_kettle_inside_fridge_run(self):
        found = detect([("Fridge", 3600, 4800, 120), ("Kettle", 4000, 4240, 2000)])
        self.assertEqual([r.name for r in found], ["Fridge", "Kettle"])
        self.assertAlmostEqual(minutes(found[0]), 20, delta=2.5)
        self.assertAlmostEqual(minutes(found[1]), 4, delta=0.5)

    def test_fridge_starts_while_kettle_is_on(self):
        found = detect([("Kettle", 3600, 3840, 2000), ("Fridge", 3720, 4920, 120)])
        self.assertEqual(sorted(r.name for r in found), ["Fridge", "Kettle"])

    def test_other_loads_are_unknown(self):
        found = detect([("Rice cooker", 3600, 5100, 650), ("Heater", 9000, 14400, 1500)])
        self.assertEqual([r.name for r in found], ["Unknown", "Unknown"])

    def test_steady_home_has_no_runs(self):
        self.assertEqual(detect([]), [])

    def test_run_ends_at_a_gap(self):
        readings = meter_readings(START, 1, [("Kettle", 3600, 3900, 2000)], 5)
        gap = START + timedelta(seconds=3700)
        found = find_runs([r for r in readings if not gap < r[0] < gap + timedelta(hours=1)])
        self.assertEqual(len(found), 1)
        self.assertLessEqual(found[0].end, gap)

    def test_sample_weeks(self):
        for seed in (21, 22):
            truth = sample_home(START, 7, seed)
            found = detect(truth, 7, seed)
            for name, low, high in (("Kettle", .97, 1.1), ("Fridge", .95, 1.2)):
                true_kwh = sum(w * (e - s) for n, s, e, w in truth if n == name) / 3.6e6
                share = sum(r.kwh for r in found if r.name == name) / true_kwh
                self.assertTrue(low <= share <= high, f"{name} {share:.2f}")


if __name__ == "__main__":
    unittest.main()
