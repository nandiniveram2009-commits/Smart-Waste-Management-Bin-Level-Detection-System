`python
"""
Unit tests for ultrasonic level %, status classification, median filtering,
and alert hysteresis logic (matching the ESP32 firmware behavior).
Run with: pytest -v
"""

import pytest


BIN_DEPTH_CM = 30.0
THRESHOLD_HALF = 50.0
THRESHOLD_FULL = 80.0
HYSTERESIS = 5.0
US_MIN_VALID_CM = 2.0
US_MAX_VALID_CM = 400.0


def clamp(val: float, min_val: float, max_val: float) -> float:
    return max(min_val, min(max_val, val))


def filter_median_distance(samples: list[float]) -> float | None:
    valid = [s for s in samples if US_MIN_VALID_CM <= s <= US_MAX_VALID_CM]
    if not valid:
        return None
    valid.sort()
    return valid[len(valid) // 2]


def calculate_level_percent(distance_cm: float, bin_depth_cm: float = BIN_DEPTH_CM) -> float:
    if distance_cm < 0:
        return 0.0
    raw = 100.0 - ((distance_cm / bin_depth_cm) * 100.0)
    return round(clamp(raw, 0.0, 100.0), 2)


def classify_status(level_pct: float) -> str:
    if level_pct > THRESHOLD_FULL:
        return "FULL"
    if level_pct >= THRESHOLD_HALF:
        return "HALF"
    return "EMPTY"


class AlertStateMachine:
    def __init__(self, full_threshold: float = THRESHOLD_FULL, hysteresis: float = HYSTERESIS):
        self.full_threshold = full_threshold
        self.hysteresis = hysteresis
        self.alert_active = False

    def update(self, level_pct: float) -> bool:
        """Returns True only when transitioning into FULL alert state."""
        if not self.alert_active and level_pct > self.full_threshold:
            self.alert_active = True
            return True
        if self.alert_active and level_pct < (self.full_threshold - self.hysteresis):
            self.alert_active = False
        return False


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_level_calculation_distance_rules():
    # Empty ~30 cm -> 0%
    assert calculate_level_percent(30.0) == 0.0
    # Half 15 cm -> 50%
    assert calculate_level_percent(15.0) == 50.0
    # Full <= 5 cm -> >= 83.33%
    assert calculate_level_percent(5.0) == pytest.approx(83.33, abs=0.01)
    assert calculate_level_percent(0.0) == 100.0


def test_level_clamping():
    # Beyond bin depth (lid open / >30cm) clamps to 0%
    assert calculate_level_percent(45.0) == 0.0
    assert calculate_level_percent(120.0) == 0.0
    # Negative distance guard
    assert calculate_level_percent(-5.0) == 0.0


def test_status_classification_boundaries():
    assert classify_status(0.0) == "EMPTY"
    assert classify_status(49.9) == "EMPTY"
    assert classify_status(50.0) == "HALF"
    assert classify_status(80.0) == "HALF"
    assert classify_status(80.1) == "FULL"
    assert classify_status(100.0) == "FULL"


def test_median_filter_rejects_outliers():
    # Two out-of-range readings (0.0 timeout and 450.0 noise) rejected; median of [14.8, 15.0, 15.2] is 15.0
    assert filter_median_distance([0.0, 15.2, 450.0, 14.8, 15.0]) == 15.0
    assert filter_median_distance([-1.0, 0.5, 500.0]) is None


def test_alert_hysteresis_prevents_spam():
    sm = AlertStateMachine(full_threshold=80.0, hysteresis=5.0)

    # Below threshold -> no alert
    assert sm.update(79.0) is False
    assert sm.update(80.0) is False

    # Cross > 80 -> fires once
    assert sm.update(81.5) is True
    assert sm.alert_active is True

    # Oscillating near 80 (78%, 82%, 76%) -> must NOT re-fire
    assert sm.update(78.0) is False
    assert sm.update(82.0) is False
    assert sm.update(76.0) is False
    assert sm.alert_active is True

    # Drops below hysteresis floor (< 75%) -> resets state
    assert sm.update(74.0) is False
    assert sm.alert_active is False

    # Crosses > 80% again (after pickup and refill) -> fires again
    assert sm.update(85.0) is True
