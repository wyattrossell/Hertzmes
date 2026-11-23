"""Measuring a receiver's frequency error from a time station's carrier."""

import numpy as np
import pytest

from hertzmes import calib, sdr


def _heard(true_offset_hz, seconds=4.0, snr_amp=0.3, seed=1, am=True):
    """What a receiver tuned OFFSET below 10 MHz delivers when its crystal makes the carrier appear
    `true_offset_hz` away from where it should be. The carrier carries AM tones, as WWV's does."""
    n = int(seconds * sdr.RATE)
    t = np.arange(n) / sdr.RATE
    rng = np.random.default_rng(seed)
    env = 1.0 + (0.5 * np.sin(2 * np.pi * 1000 * t) if am else 0.0)
    carrier = snr_amp * env * np.exp(2j * np.pi * (sdr.OFFSET + true_offset_hz) * t)
    noise = 0.05 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    return (carrier + noise).astype(np.complex64)


@pytest.mark.parametrize("off", [0.0, 3.7, -41.25, 250.0, -1499.0])
def test_offset_found_to_a_fraction_of_a_hertz(off):
    got, snr, = calib.carrier_offset(_heard(off), sdr.OFFSET)
    assert abs(got - off) < 0.3 and snr > 30


def test_ppm_and_its_sign():
    # a carrier heard 25 Hz high on 10 MHz: the receiver is tuned 25 Hz low, its crystal 2.5 ppm slow
    assert calib.ppm_error(25.0, 10_000_000) == pytest.approx(-2.5)
    assert calib.ppm_error(-150.0, 15_000_000) == pytest.approx(10.0)


def test_calibration_collects_skips_the_start_and_answers():
    c = calib.Calibration(10_000_000, seconds=3.0)
    x = _heard(-12.5, seconds=4.0)
    for i in range(0, len(x), sdr.CHUNK):
        c.feed(x[i:i + sdr.CHUNK])
    assert c.done and c.progress == 1.0
    off, snr, ppm = c.result()
    assert abs(off + 12.5) < 0.3 and snr > 30 and ppm == pytest.approx(1.25, abs=0.03)


def test_noise_alone_is_not_trusted():
    rng = np.random.default_rng(3)
    x = (0.05 * (rng.standard_normal(480_000) + 1j * rng.standard_normal(480_000))).astype(np.complex64)
    _off, snr = calib.carrier_offset(x, sdr.OFFSET)
    assert snr < calib.MIN_SNR_DB


def test_a_weak_carrier_is_still_measured():
    got, snr = calib.carrier_offset(_heard(77.0, snr_amp=0.01, seconds=6.0), sdr.OFFSET)
    assert abs(got - 77.0) < 0.5 and snr > calib.MIN_SNR_DB
