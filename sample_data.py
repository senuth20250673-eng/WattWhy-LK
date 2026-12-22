"""Made-up readings for testing and demos. They are not real meter readings.

    python sample_data.py add      put 7 sample days in the database
    python sample_data.py remove   delete them again

Sample readings use their own topic, so they never mix with real totals.
See them at http://localhost:8050/?sample=1
"""
import random
import sys
from datetime import datetime, timedelta

SAMPLE_TOPIC = "wattwhy/sample"
TURNS_PER_KWH = 480
SEND_EVERY_S = 10


def sample_home(start, days, seed=1):
    """Returns the true runs as [(name, start_s, end_s, watts), ...]."""
    rng = random.Random(seed)
    runs = []
    t = rng.uniform(0, 1800)
    while t < days * 86400:
        length = rng.uniform(12, 25) * 60
        runs.append(("Fridge", t, t + length, rng.uniform(110, 130)))
        t += length + rng.uniform(20, 40) * 60
    for day in range(days):
        for hour in (6.5, 10, 16, 20):
            t = day * 86400 + (hour + rng.uniform(-.5, .5)) * 3600
            runs.append(("Kettle", t, t + rng.uniform(2, 5) * 60, rng.uniform(1900, 2050)))
        t = day * 86400 + rng.uniform(18, 19) * 3600
        runs.append(("TV", t, t + rng.uniform(2, 3.5) * 3600, 95))
        t = day * 86400 + rng.uniform(12, 14) * 3600
        runs.append(("Rice cooker", t, t + rng.uniform(20, 30) * 60, 650))
    return [r for r in runs if r[2] < days * 86400]


def meter_readings(start, days, runs, seed=1, always_on=70):
    """Passes the home's power through a model of the disc and the ESP32 code."""
    rng = random.Random(seed + 1000)
    seconds = days * 86400
    power = [always_on] * seconds
    for _, begin, end, watts in runs:
        for s in range(int(begin), int(end)):
            power[s] += watts
    joules_per_turn = 3_600_000 / TURNS_PER_KWH
    energy = joules_per_turn * rng.random()
    count = ref_count = 0
    last_turn = ref_time = 0.0
    watts = None
    voltage = 1.0
    readings = []
    for s in range(seconds):
        if s % 20 == 0:  # the mains voltage wanders a little
            voltage += (1 - voltage) * 0.1 + rng.gauss(0, 0.003)
        rate = power[s] * voltage ** 2
        energy += rate
        while energy >= joules_per_turn:
            energy -= joules_per_turn
            count += 1
            last_turn = s + 1 - energy / rate
        if (s + 1) % SEND_EVERY_S == 0:
            if count > ref_count:
                if ref_count:
                    watts = joules_per_turn * (count - ref_count) / (last_turn - ref_time)
                ref_count, ref_time = count, last_turn
            elif watts is not None:
                watts = min(watts, joules_per_turn / (s + 1 - ref_time))
            if watts is not None:
                readings.append((start + timedelta(seconds=s + 1), round(watts, 1)))
    return readings


def main():
    import psycopg
    from Receiver import database_url
    action = sys.argv[1] if len(sys.argv) == 2 else ""
    if action not in ("add", "remove"):
        raise SystemExit(__doc__)
    with psycopg.connect(database_url()) as db:
        removed = db.execute("DELETE FROM readings WHERE topic = %s", (SAMPLE_TOPIC,)).rowcount
        if action == "remove":
            print("Sample readings removed:", removed)
            return
        midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        start = midnight - timedelta(days=7)
        readings = meter_readings(start, 7, sample_home(start, 7))
        with db.cursor() as cur, cur.copy("COPY readings (uid, ts, topic, power_w) FROM STDIN") as copy:
            import uuid
            for ts, watts in readings:
                copy.write_row((uuid.uuid4(), ts, SAMPLE_TOPIC, watts))
        print("Sample readings added:", len(readings))


if __name__ == "__main__":
    main()
