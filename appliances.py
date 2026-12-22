"""Works out which appliance was running from steps in the home's total power.

A load turning on raises the total by its own wattage, and turning off lowers
it by about the same amount. Anything that doesn't fit a limit below is
reported as "Unknown" instead of being guessed.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

# ---------- EDIT THESE LIMITS TO MATCH YOUR HOME ----------
# watts: the size of the step. minutes: how long one run normally lasts.
APPLIANCES = {
    "Kettle": {"watts": (1200, 3000), "minutes": (0.5, 12)},
    "Fridge": {"watts": (70, 250), "minutes": (4, 90)},
}
# ----------------------------------------------------------

UNKNOWN = "Unknown"
MIN_STEP_WATTS = 50        # smaller changes are ignored
STEADY_WATTS = 20          # readings this close count as the same level...
STEADY_SHARE = 0.03        # ...or this share of the level, if that is larger
STEADY_READINGS = 3        # a level must last this many readings
MAX_GAP = timedelta(seconds=60)  # after a longer gap, nothing is assumed


@dataclass
class Run:
    name: str
    start: datetime
    end: datetime
    watts: float
    running: bool = False  # still on at the last reading

    @property
    def kwh(self):
        return self.watts * (self.end - self.start).total_seconds() / 3_600_000


@dataclass
class Level:
    start: datetime
    end: datetime
    watts: float


def steady_levels(readings):
    """Group readings into steady levels, dropping the changes in between."""
    groups = []
    for ts, watts in readings:
        if groups:
            recent = median(w for _, w in groups[-1][-15:])
            if abs(watts - recent) <= max(STEADY_WATTS, recent * STEADY_SHARE):
                groups[-1].append((ts, watts))
                continue
        groups.append([(ts, watts)])

    levels = []
    for group in groups:
        values = [w for _, w in group]
        # With no new disc turn the ESP32 can only lower its estimate, step by
        # step, so a short group that only falls is not a real level.
        falling = len(values) < 15 and all(b < a for a, b in zip(values, values[1:]))
        # Between turns the ESP32 repeats one value, and the first value after a
        # change mixes old and new power. A real level has at least two values.
        if len(values) < STEADY_READINGS or falling or len(set(values)) < 2:
            continue
        level = Level(group[0][0], group[-1][0], median(values))
        if levels and abs(level.watts - levels[-1].watts) <= max(
                STEADY_WATTS, levels[-1].watts * STEADY_SHARE):
            levels[-1].end = level.end
        else:
            levels.append(level)
    return levels


def classify(watts, minutes, running=False):
    for name, limit in APPLIANCES.items():
        low, high = limit["watts"]
        shortest, longest = limit["minutes"]
        if low <= watts <= high and minutes <= longest and (running or minutes >= shortest):
            return name
    return UNKNOWN


def _find_runs(readings):
    """Runs within one unbroken stretch of readings."""
    levels = steady_levels(readings)
    on, done = [], []

    def close(load, when):
        on.remove(load)
        load.end = max(when, load.start)
        done.append(load)

    def step(change, when):
        if change >= MIN_STEP_WATTS:
            on.append(Run(UNKNOWN, when, when, change))
        elif change <= -MIN_STEP_WATTS and on:
            drop = -change
            load = min(on, key=lambda r: abs(r.watts - drop))
            left_over = load.watts - drop
            if abs(left_over) > max(40, load.watts * 0.25):
                return  # something else turned off, such as a load on from the start
            close(load, when)
            # The drop differs from the rise when a smaller load switched
            # on or off, unnoticed, while the bigger one was running.
            step(left_over, when)

    for before, after in zip(levels, levels[1:]):
        # The change began just after the last reading at the old level.
        when = before.end
        step(after.watts - before.watts, when)
        # The running loads cannot add up to more than the home's total, so if
        # they do, a switch-off was missed. Close the load that fits best.
        while on:
            excess = sum(r.watts for r in on) - after.watts
            if excess <= max(STEADY_WATTS, after.watts * 0.05):
                break
            close(min(on, key=lambda r: abs(r.watts - excess)), when)

    for load in on:
        load.end = readings[-1][0]
        load.running = True
        done.append(load)
    return done


def find_runs(readings, now=None):
    """All runs found in [(time, watts), ...], which must be in time order."""
    stretches = []
    for reading in readings:
        if stretches and reading[0] - stretches[-1][-1][0] <= MAX_GAP:
            stretches[-1].append(reading)
        else:
            stretches.append([reading])
    runs = []
    for stretch in stretches:
        for run in _find_runs(stretch):
            run.running = run.running and now is not None and now - run.end <= MAX_GAP
            minutes = (run.end - run.start).total_seconds() / 60
            run.name = classify(run.watts, minutes, run.running)
            runs.append(run)
    return sorted(runs, key=lambda r: r.start)
