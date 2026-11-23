"""A stand-in for hackrf_transfer (and, with --info, for hackrf_info), run as a program.

It takes hackrf_transfer's receive options and writes signed 8-bit I/Q to standard output:
noise, plus one FM station carrying a steady tone at FAKE_HACKRF_STATION Hz. Environment:
  FAKE_HACKRF_STATION  where the station is, Hz (default 145800000)
  FAKE_HACKRF_LOG      a file to append each start's arguments to
  FAKE_HACKRF_FAIL     if set: behave as when no HackRF is plugged in
  FAKE_HACKRF_PACE     1 = real time (default), 0 = as fast as it is taken
"""
import os
import sys
import time

import numpy as np


def sweep(args) -> int:
    """hackrf_sweep: lines of `date, time, hz_low, hz_high, hz_bin_width, num_samples, dB, ...` in 5 MHz
    slices. FAKE_HACKRF_STATIONS lists carriers as Hz or Hz/width; every slice also has the receiver's
    own spike a megahertz in."""
    opt = {args[i]: args[i + 1] for i in range(0, len(args) - 1) if args[i].startswith("-") and args[i] != "-n"}
    lo, hi = (int(v) for v in opt["-f"].split(":"))
    width = 5e6 / round(5e6 / float(opt["-w"]))      # the real program fits a whole number of bins in a slice
    stations = []
    for item in os.environ.get("FAKE_HACKRF_STATIONS", "").split(","):
        if item.strip():
            f, _, w = item.partition("/")
            stations.append((float(f), float(w or 12_000)))
    rng = np.random.default_rng(5)
    n_slice = int(round(5e6 / width))
    count = 0
    while True:
        stamp = f"2026-11-22, 19:00:{count % 60:02d}.{count:06d}"
        start = lo * 1e6
        while start < hi * 1e6:
            f = start + (np.arange(n_slice) + 0.5) * width
            power = rng.exponential(1.0, n_slice) * 10 ** (-6.8)            # noise, one FFT's worth of scatter
            for hz, w in stations:
                power += 10 ** (-3.5) * (np.abs(f - hz) <= max(w, width) / 2)
            power[int(1e6 / width)] += 10 ** (-4.6)                         # the receiver's own spike
            line = f"{stamp}, {start:.0f}, {start + 5e6:.0f}, {width:.2f}, 20, " + ", ".join(
                f"{v:.2f}" for v in 10 * np.log10(power))
            try:
                sys.stdout.write(line + "\n")
                sys.stdout.flush()
            except OSError:
                return 0
            start += 5e6
        count += 1
        time.sleep(0.05)


def main() -> int:
    args = sys.argv[1:]
    log = os.environ.get("FAKE_HACKRF_LOG")
    if log:
        with open(log, "a", encoding="ascii") as f:
            f.write(" ".join(args) + "\n")
    if os.environ.get("FAKE_HACKRF_FAIL"):
        sys.stderr.write("hackrf_open() failed: HackRF not found (-5)\n")
        return 1
    if "--info" in args:
        print("hackrf_info version: 2026.01.3\nlibhackrf version: 2026.01.3 (0.9)\nFound HackRF\nIndex: 0\n"
              "Board ID Number: 2 (HackRF One)\nFirmware Version: 2026.01.3 (API:1.08)\n"
              "Part ID Number: 0xa000cb3c 0x00614764")
        return 0
    if "--sweep" in args:
        return sweep([a for a in args if a != "--sweep"])
    if "-t" in args or "-c" in args or "-x" in args:
        sys.stderr.write("the stand-in was asked to TRANSMIT\n")
        return 2
    opt = {args[i]: args[i + 1] for i in range(0, len(args) - 1, 2)}
    if opt.get("-r") != "-":
        sys.stderr.write("the stand-in only writes to standard output\n")
        return 2
    freq, rate = int(opt["-f"]), int(opt["-s"])
    station = int(os.environ.get("FAKE_HACKRF_STATION", "145800000"))
    pace = float(os.environ.get("FAKE_HACKRF_PACE", "1"))
    sys.stderr.write(f"call hackrf_set_sample_rate({rate} Hz/{rate / 1e6:.3f} MHz)\n"
                     f"call hackrf_set_freq({freq} Hz/{freq / 1e6:.3f} MHz)\nStop with Ctrl-C\n")
    sys.stderr.flush()
    rng = np.random.default_rng(3)
    out = sys.stdout.buffer
    n, done, t0 = rate // 20, 0, time.monotonic()
    off = station - freq
    while True:
        t = (done + np.arange(n)) / rate
        iq = 0.03 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
        if abs(off) < rate / 2 - 20_000:
            iq = iq + 0.5 * np.exp(1j * (2 * np.pi * off * t + 3.0 * np.sin(2 * np.pi * 1000.0 * t)))
        raw = np.empty(2 * n, dtype=np.int8)
        raw[0::2] = np.clip(np.round(iq.real * 127), -127, 127)
        raw[1::2] = np.clip(np.round(iq.imag * 127), -127, 127)
        try:
            out.write(raw.tobytes())
            out.flush()
        except OSError:
            return 0
        done += n
        if pace:
            ahead = done / rate / pace - (time.monotonic() - t0)
            if ahead > 0:
                time.sleep(ahead)


if __name__ == "__main__":
    sys.exit(main())
