"""Setting the transmit audio level for digital modes by itself, for a radio that reports its
ALC meter over CAT (the Yaesu FT-891 and its relatives).

A sound-card signal is clean only while the radio's ALC is not working on it: once the ALC
starts cutting the audio back, the signal spreads. The usual way of setting up is to raise
the audio until the ALC meter just begins to move, then back off. That is what this does,
one transmission at a time: the level used for the NEXT transmission is lowered when the
ALC worked during this one, and raised a step while it never moved at all. No Qt here."""

from __future__ import annotations

LEVELS = (5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100)     # the steps the DIGI page offers, percent
ALC_WORKING = 26        # of 255 on the radio's own scale: above this the ALC is cutting the audio back
ALC_HARD = 90           # well into it: come down two steps at once
SWR_HIGH = 77           # of 255: about 3:1 on Yaesu's usual scale (NOT checked against an FT-891's own meter)


class AutoLevel:
    def __init__(self):
        self.ceiling: int | None = None     # the level at which the ALC was seen to work: stay under it
        self.peak = None                    # the highest ALC reading of the transmission in hand
        self.swr = None

    def reset(self) -> None:
        """Another band or mode: what was learned no longer holds."""
        self.ceiling = None
        self.start()

    def start(self) -> None:
        self.peak = self.swr = None

    def reading(self, alc: int | None, swr: int | None = None) -> None:
        if alc is not None:
            self.peak = alc if self.peak is None else max(self.peak, alc)
        if swr is not None:
            self.swr = swr if self.swr is None else max(self.swr, swr)

    def finish(self, level: int) -> tuple[int, str] | None:
        """At the end of a transmission: (the level for the next one, why), or None to leave
        it alone (nothing was read, or it is right)."""
        peak, self.peak = self.peak, None
        if peak is None:
            return None
        i = min(range(len(LEVELS)), key=lambda k: abs(LEVELS[k] - level))
        if peak > ALC_WORKING:
            self.ceiling = LEVELS[i]
            j = max(0, i - (2 if peak >= ALC_HARD else 1))
            if j == i:
                return None
            return LEVELS[j], (f"The radio's ALC was working (it read {peak} of 255): transmit audio lowered from "
                               f"{LEVELS[i]}% to {LEVELS[j]}% so that the signal stays clean.")
        if peak == 0 and i + 1 < len(LEVELS) and (self.ceiling is None or LEVELS[i + 1] < self.ceiling):
            return LEVELS[i + 1], (f"The radio's ALC did not move at all: transmit audio raised from {LEVELS[i]}% to "
                                   f"{LEVELS[i + 1]}% (it is raised until the ALC just begins to work, then held "
                                   "under that).")
        return None
