import random
import statistics

import pytest

from virtual_surgeon.domain.elbow.smoothing import OneEuroFilter

FPS = 30.0


def feed(f: OneEuroFilter, values: list[float]) -> list[float]:
    return [f(v, i / FPS) for i, v in enumerate(values)]


def test_first_value_passes_through():
    assert OneEuroFilter()(155.0, 0.0) == 155.0


def test_constant_signal_stays_constant():
    out = feed(OneEuroFilter(), [160.0] * 30)
    assert out[-1] == pytest.approx(160.0)


def test_jitter_is_reduced_on_a_held_pose():
    rng = random.Random(0)
    noisy = [160.0 + rng.uniform(-3.0, 3.0) for _ in range(120)]
    out = feed(OneEuroFilter(), noisy)
    assert statistics.pstdev(out[30:]) < 0.5 * statistics.pstdev(noisy[30:])


def test_follows_a_real_change_within_half_a_second():
    out = feed(OneEuroFilter(), [150.0] * 30 + [165.0] * 15)
    assert out[-1] == pytest.approx(165.0, abs=1.0)


def test_reset_forgets_history():
    f = OneEuroFilter()
    feed(f, [150.0] * 10)
    f.reset()
    assert f(170.0, 1.0) == 170.0
